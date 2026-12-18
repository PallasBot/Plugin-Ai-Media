from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from nonebot import logger
from pallas.api.config import GroupConfig, SingProgress, TaskManager
from pallas.api.logging import format_plugin_event
from ulid import ULID

from pallas_plugin_ai_media_runtime.conn import media_submit_origin
from pallas_plugin_ai_media_runtime.submit import dispatch_media_task, post_once
from pallas_plugin_ai_media_runtime.submit import response_status_code as response_status_code
from pallas_plugin_ai_media_runtime.submit import response_task_id as response_task_id
from pallas_plugin_tts.config import tts_auth_headers

from .config import get_sing_config, sing_server_url
from .ncm_login import get_song_id, get_song_title_with_artist

ACCEPTED_REPLY = "欢呼吧！"
UNKNOWN_REPLY = "媒体任务暂未确认，请先等待结果，不要重复提交。"
GROUP_ONLY_REPLY = "这个媒体命令目前只支持群聊。"
FAILED_REPLY = "我习惯了站着不动思考。有时候啊，也会被大家突然戳一戳，看看睡着了没有。"

# 记录消息 → 已提交任务，供撤回时取消未开始的投递（仅在任务尚未被 AI 回调消费时有效）
# 键为 (group_id, message_id)，避免跨群消息号复用导致误取消
_message_task_index: dict[tuple[int, int], tuple[str, float]] = {}
_message_task_ttl_sec = 3600.0


def remember_message_task(group_id: int, message_id: int, request_id: str) -> None:
    if not message_id:
        return
    _prune_message_task_index()
    _message_task_index[(group_id, message_id)] = (request_id, time.time())


def forget_message_task(group_id: int, message_id: int) -> None:
    if message_id:
        _message_task_index.pop((group_id, message_id), None)


def pending_task_for_message(group_id: int, message_id: int) -> str | None:
    if not message_id:
        return None
    entry = _message_task_index.get((group_id, message_id))
    if entry is None:
        return None
    request_id, submitted_at = entry
    if time.time() - submitted_at > _message_task_ttl_sec:
        _message_task_index.pop((group_id, message_id), None)
        return None
    return request_id


def _prune_message_task_index() -> None:
    now = time.time()
    stale = [key for key, (_rid, ts) in _message_task_index.items() if now - ts > _message_task_ttl_sec]
    for key in stale:
        _message_task_index.pop(key, None)


async def cancel_pending_task_for_message(group_id: int, message_id: int) -> bool:
    """撤回点歌/唱歌消息时调用：若对应任务尚未被 AI 回调消费则移除，避免撤回后仍投递歌曲。"""
    request_id = pending_task_for_message(group_id, message_id)
    if not request_id:
        return False
    try:
        task = await TaskManager.get_task(request_id)
    except Exception:
        logger.warning(
            f"Looking up pending sing task [{request_id}] for recalled message [{message_id}] in group [{group_id}] "
            "failed"
        )
        return False
    if task is None:
        forget_message_task(group_id, message_id)
        return False
    forget_message_task(group_id, message_id)
    try:
        await TaskManager.remove_task(request_id)
    except Exception:
        logger.warning(
            f"Cancelling pending sing task [{request_id}] for recalled message [{message_id}] "
            f"in group [{group_id}] failed"
        )
        return False
    logger.info(
        format_plugin_event(
            "sing_cancel",
            f"Cancelled pending task [{request_id}] for recalled message [{message_id}] in group [{group_id}]",
        )
    )
    return True


@dataclass(frozen=True, slots=True)
class SingSubmission:
    bot_id: int
    group_id: int
    user_id: int
    speaker: str
    song_query: str
    key: int | str = 0
    chunk_index: int = 0
    request_id: str = ""
    message_id: int = 0


@dataclass(frozen=True, slots=True)
class PlaySubmission:
    bot_id: int
    group_id: int
    user_id: int
    speaker: str
    message_id: int = 0


@dataclass(frozen=True, slots=True)
class RequestSongSubmission:
    bot_id: int
    group_id: int
    user_id: int
    song_name: str
    request_id: str = ""
    message_id: int = 0


def log_ignored_remote_task_id(local_task_id: str, remote_task_id: str, task_payload: dict) -> None:
    if not remote_task_id or remote_task_id == local_task_id:
        return
    logger.info(
        format_plugin_event(
            "task_alias",
            f"Task alias ignored, request [{local_task_id}] differs from remote task [{remote_task_id}], "
            f"task_type [{task_payload.get('task_type', '') or '-'}]",
        )
    )


def task_payload(*, bot_id: int, group_id: int, user_id: int, task_type: str) -> dict:
    return {
        "bot_id": bot_id,
        "group_id": group_id,
        "user_id": user_id,
        "task_type": task_type,
        "start_time": time.time(),
    }


async def submit_registered_task(*, request_id: str, payload: dict, url: str, body: dict):
    return await dispatch_media_task(
        TaskManager,
        post_once,
        request_id=request_id,
        payload=payload,
        url=url,
        body=body,
        headers=tts_auth_headers() or None,
    )


SONG_DETAILS_TIMEOUT = 1.0


async def enrich_song_details(payload: dict, song_id: int | str) -> None:
    """Optional display metadata from the final ID; never change the dispatch binding."""
    try:
        async with asyncio.timeout(SONG_DETAILS_TIMEOUT):
            detail = await get_song_title_with_artist(song_id, single_attempt_timeout=SONG_DETAILS_TIMEOUT)
    except Exception:
        # Cancellation inherits BaseException and must propagate before registration.
        return
    if detail is None:
        return
    title, artists = detail
    if title:
        payload["song_name"] = title
        if artists:
            payload["song_artist"] = " / ".join(artists)


async def submit_sing(request: SingSubmission) -> str:
    if request.group_id <= 0:
        return GROUP_ONLY_REPLY
    plugin_config = get_sing_config()
    logger.info(
        format_plugin_event(
            "sing",
            f"Bot [{request.bot_id}] received a sing request in group [{request.group_id}] "
            f"from user [{request.user_id}] for song [{request.song_query}] by speaker [{request.speaker}]",
        )
    )
    song_id = await get_song_id(request.song_query)
    if not song_id:
        return FAILED_REPLY
    request_id = request.request_id or str(ULID())
    payload = task_payload(
        bot_id=request.bot_id,
        group_id=request.group_id,
        user_id=request.user_id,
        task_type="sing",
    )
    payload["song_id"] = song_id
    await enrich_song_details(payload, song_id)
    payload["speaker"] = request.speaker
    payload["chunk_index"] = request.chunk_index
    payload["key"] = request.key
    base = sing_server_url(plugin_config)
    if (origin := media_submit_origin(base)) is not None:
        payload["media_submit_origin"] = origin
    url = f"{base}{plugin_config.sing_endpoint}/{request_id}"
    logger.info(
        format_plugin_event(
            "sing",
            f"Bot [{request.bot_id}] dispatched a sing request [{request_id}] "
            f"in group [{request.group_id}] from user [{request.user_id}] by speaker [{request.speaker}]",
        )
    )
    if request.message_id > 0:
        payload["message_id"] = request.message_id
    result = await submit_registered_task(
        request_id=request_id,
        payload=payload,
        url=url,
        body={
            "speaker": request.speaker,
            "song_id": song_id,
            "sing_length": plugin_config.sing_length,
            "chunk_index": request.chunk_index,
            "key": request.key,
        },
    )
    if result.state == "failed":
        return FAILED_REPLY
    remember_message_task(request.group_id, request.message_id, request_id)
    if result.state == "unknown":
        return UNKNOWN_REPLY
    remote_task_id = result.remote_task_id
    task_part = f", task [{remote_task_id}]" if remote_task_id != request_id else ""
    logger.info(
        format_plugin_event(
            "sing",
            f"Bot [{request.bot_id}] sing request [{request_id}] accepted{task_part}, status [{result.status or '-'}]",
        )
    )
    if request.chunk_index == 0:
        await GroupConfig(request.group_id).update_sing_progress(
            SingProgress(song_id=str(song_id), chunk_index=0, key=request.key)
        )
    logger.info(
        format_plugin_event(
            "sing",
            f"Bot [{request.bot_id}] queued a song [{song_id}] for user [{request.user_id}] "
            f"in group [{request.group_id}] by speaker [{request.speaker}]",
        )
    )
    return ACCEPTED_REPLY


async def submit_play(request: PlaySubmission) -> str:
    if request.group_id <= 0:
        return GROUP_ONLY_REPLY
    plugin_config = get_sing_config()
    logger.info(
        format_plugin_event(
            "play",
            f"Bot [{request.bot_id}] received a random sing request in group [{request.group_id}] "
            f"from user [{request.user_id}] by speaker [{request.speaker}]",
        )
    )
    request_id = str(ULID())
    payload = task_payload(
        bot_id=request.bot_id,
        group_id=request.group_id,
        user_id=request.user_id,
        task_type="play",
    )
    payload["speaker"] = request.speaker
    base = sing_server_url(plugin_config)
    if (origin := media_submit_origin(base)) is not None:
        payload["media_submit_origin"] = origin
    url = f"{base}{plugin_config.play_endpoint}/{request_id}"
    logger.info(
        format_plugin_event(
            "play",
            f"Bot [{request.bot_id}] dispatched a play request [{request_id}] "
            f"in group [{request.group_id}] from user [{request.user_id}] by speaker [{request.speaker}]",
        )
    )
    if request.message_id > 0:
        payload["message_id"] = request.message_id
    result = await submit_registered_task(
        request_id=request_id,
        payload=payload,
        url=url,
        body={"speaker": request.speaker},
    )
    if result.state == "failed":
        return FAILED_REPLY
    remember_message_task(request.group_id, request.message_id, request_id)
    if result.state == "unknown":
        return UNKNOWN_REPLY
    remote_task_id = result.remote_task_id
    task_part = f", task [{remote_task_id}]" if remote_task_id != request_id else ""
    logger.info(
        format_plugin_event(
            "play",
            f"Bot [{request.bot_id}] play request [{request_id}] accepted{task_part}, status [{result.status or '-'}]",
        )
    )
    logger.info(
        format_plugin_event(
            "sing",
            f"Bot [{request.bot_id}] queued a random song for user [{request.user_id}] "
            f"in group [{request.group_id}] by speaker [{request.speaker}]",
        )
    )
    return ACCEPTED_REPLY


async def submit_request_song(request: RequestSongSubmission) -> str:
    if request.group_id <= 0:
        return GROUP_ONLY_REPLY
    plugin_config = get_sing_config()
    logger.info(
        format_plugin_event(
            "request",
            f"Bot [{request.bot_id}] received a song request in group [{request.group_id}] "
            f"from user [{request.user_id}] for song [{request.song_name}]",
        )
    )
    song_id = await get_song_id(request.song_name)
    if not song_id:
        return FAILED_REPLY
    request_id = request.request_id or str(ULID())
    payload = task_payload(
        bot_id=request.bot_id,
        group_id=request.group_id,
        user_id=request.user_id,
        task_type="request",
    )
    payload["song_id"] = song_id
    await enrich_song_details(payload, song_id)
    base = sing_server_url(plugin_config)
    if (origin := media_submit_origin(base)) is not None:
        payload["media_submit_origin"] = origin
    url = f"{base}{plugin_config.request_endpoint}/{request_id}"
    logger.info(
        format_plugin_event(
            "request",
            f"Bot [{request.bot_id}] dispatched a song request [{request_id}] "
            f"in group [{request.group_id}] from user [{request.user_id}] for song [{request.song_name}] "
            f"(id [{song_id}])",
        )
    )
    if request.message_id > 0:
        payload["message_id"] = request.message_id
    result = await submit_registered_task(
        request_id=request_id,
        payload=payload,
        url=url,
        body={"song_id": song_id},
    )
    if result.state == "failed":
        return FAILED_REPLY
    remember_message_task(request.group_id, request.message_id, request_id)
    if result.state == "unknown":
        return UNKNOWN_REPLY
    remote_task_id = result.remote_task_id
    task_part = f", task [{remote_task_id}]" if remote_task_id != request_id else ""
    logger.info(
        format_plugin_event(
            "request",
            f"Bot [{request.bot_id}] song request [{request_id}] accepted{task_part}, status [{result.status or '-'}]",
        )
    )
    await GroupConfig(request.group_id).update_sing_progress(SingProgress(song_id=str(song_id), chunk_index=0, key=0))
    logger.info(
        format_plugin_event(
            "sing",
            f"Bot [{request.bot_id}] queued a song request [{song_id}] for user [{request.user_id}] "
            f"in group [{request.group_id}]",
        )
    )
    return ACCEPTED_REPLY
