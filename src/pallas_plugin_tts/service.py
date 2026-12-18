from __future__ import annotations

import time

from nonebot import logger
from pallas.api.config import TaskManager
from pallas.api.logging import format_plugin_event

from pallas_plugin_ai_media_runtime.conn import media_submit_origin
from pallas_plugin_ai_media_runtime.submit import dispatch_media_task, post_once
from pallas_plugin_ai_media_runtime.submit import response_task_id as response_task_id

from .config import get_tts_config, tts_auth_headers, tts_server_url

TTS_TASK_TYPE = "tts"
TTS_SUBMIT_FAILED_REPLY = "语音合成提交失败，请稍后再试。"


async def submit_tts_request(payload: dict) -> str | None:
    request_id = str(payload.get("request_id") or "").strip()
    bot_id = int(payload["bot_id"])
    group_id = int(payload["group_id"])
    user_id = int(payload["user_id"])
    text = str(payload.get("text") or "").strip()
    if not request_id or not text:
        raise ValueError("tts request_id and text are required")

    if group_id <= 0:
        return "牛牛说目前只支持群聊。"
    cfg = get_tts_config()
    task_payload = {
        "bot_id": str(bot_id),
        "group_id": group_id,
        "user_id": user_id,
        "task_type": TTS_TASK_TYPE,
        "start_time": time.time(),
        "voice_only": True,
        "text_chars": len(text),
    }
    if isinstance(message_id := payload.get("message_id"), int) and message_id > 0:
        task_payload["message_id"] = message_id

    endpoint = (cfg.tts_endpoint or "/v1/tts").strip() or "/v1/tts"
    if not endpoint.startswith("/"):
        endpoint = f"/{endpoint}"
    base = tts_server_url(cfg)
    if (origin := media_submit_origin(base)) is not None:
        task_payload["media_submit_origin"] = origin
    url = f"{base}{endpoint.rstrip('/')}/{request_id}"
    headers = tts_auth_headers(cfg)
    logger.info(
        format_plugin_event(
            "tts",
            f"Bot [{bot_id}] received a tts request in group [{group_id}] from user [{user_id}], {len(text)} chars",
        )
    )
    logger.info(
        format_plugin_event(
            "tts",
            f"Bot [{bot_id}] dispatched a tts request [{request_id}] in group [{group_id}] "
            f"from user [{user_id}], {len(text)} chars",
        )
    )
    result = await dispatch_media_task(
        TaskManager,
        post_once,
        request_id=request_id,
        payload=task_payload,
        url=url,
        body={"text": text},
        headers=headers or None,
        timeout_sec=float(cfg.tts_timeout_sec),
    )
    if result.state == "failed":
        return TTS_SUBMIT_FAILED_REPLY
    if result.state == "unknown":
        return "语音任务暂未确认，请先等待结果，不要重复提交。"
    remote_task_id = result.remote_task_id
    task_part = f", task [{remote_task_id}]" if remote_task_id != request_id else ""
    logger.info(
        format_plugin_event(
            "tts",
            f"Bot [{bot_id}] tts request [{request_id}] accepted{task_part}, status [{result.status or '-'}]",
        )
    )
    logger.info(
        format_plugin_event(
            "tts",
            f"Bot [{bot_id}] queued speech synthesis [{len(text)} chars] for user [{user_id}] in group [{group_id}]",
        )
    )
    return None
