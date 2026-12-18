"""Metadata enrichment is optional, bounded and local to the registered binding."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import nonebot
import pytest

nonebot.init()

from pallas_plugin_sing import ncm_login, submission  # noqa: E402


@pytest.fixture
def media(monkeypatch):
    add = AsyncMock(return_value="ok")
    post = AsyncMock(return_value=httpx.Response(200, json={"task_id": "remote"}))
    progress = AsyncMock()
    conf = SimpleNamespace(sing_endpoint="/api/sing", request_endpoint="/api/request", sing_length=120)
    monkeypatch.setattr(submission, "get_sing_config", lambda: conf)
    monkeypatch.setattr(submission, "sing_server_url", lambda _: "http://media:9099")
    monkeypatch.setattr(submission, "GroupConfig", lambda _: SimpleNamespace(update_sing_progress=progress))
    monkeypatch.setattr(submission, "TaskManager", SimpleNamespace(add_task=add))
    monkeypatch.setattr(submission, "post_once", post)
    monkeypatch.setattr(submission, "tts_auth_headers", dict)
    monkeypatch.setattr(submission, "remember_message_task", lambda *_: None)
    return add, post, progress


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability", "query", "selected_id", "chunk"),
    [("request", "青花", 123, 0), ("sing", "456", "456", 0), ("sing", "789", "789", 2)],
)
async def test_metadata_uses_final_song_id_and_leaves_remote_body_unchanged(
    monkeypatch, media, capability, query, selected_id, chunk
):
    add, post, progress = media
    search = AsyncMock(return_value=httpx.Response(200, json={"song_id": selected_id}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", search)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer fixture"})
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: "http://media:9099")
    get = AsyncMock(return_value=("真实歌名", ["甲", "乙"]))
    monkeypatch.setattr(submission, "get_song_title_with_artist", get)
    common = {"bot_id": 1, "group_id": 2, "user_id": 3, "request_id": "local", "message_id": 4}
    if capability == "request":
        result = await submission.submit_request_song(submission.RequestSongSubmission(**common, song_name=query))
        expected = {"song_id": selected_id}
    else:
        result = await submission.submit_sing(
            submission.SingSubmission(**common, speaker="pallas", song_query=query, chunk_index=chunk, key=2)
        )
        expected = {"speaker": "pallas", "song_id": selected_id, "sing_length": 120, "chunk_index": chunk, "key": 2}
    assert result == submission.ACCEPTED_REPLY
    get.assert_awaited_once_with(selected_id, single_attempt_timeout=1.0)
    add.assert_awaited_once()
    request_id, payload = add.await_args.args
    assert request_id == "local"
    assert payload["song_id"] == selected_id
    assert payload["song_name"] == "真实歌名"
    assert payload["song_artist"] == "甲 / 乙"
    assert payload["message_id"] == 4
    post.assert_awaited_once()
    assert post.await_args.kwargs["json"] == expected
    assert post.await_args.args[0] == f"http://media:9099/api/{capability}/local"
    if query.isdigit():
        search.assert_not_awaited()
    else:
        search.assert_awaited_once()
    if chunk:
        progress.assert_not_awaited()
    else:
        progress.assert_awaited_once()
        assert progress.await_args.args[0].song_id == str(selected_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [None, ("歌名", []), RuntimeError("fixture")])
async def test_metadata_missing_or_failed_still_dispatches_once(media, monkeypatch, result):
    add, post, _ = media
    lookup = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock(return_value=result)
    monkeypatch.setattr(submission, "get_song_title_with_artist", lookup)
    reply = await submission.submit_request_song(submission.RequestSongSubmission(1, 2, 3, "123", "local"))
    assert reply == submission.ACCEPTED_REPLY
    lookup.assert_awaited_once()
    add.assert_awaited_once()
    post.assert_awaited_once()
    payload = add.await_args.args[1]
    assert payload["song_id"] == "123"
    assert "song_artist" not in payload
    assert payload.get("song_name") == ("歌名" if isinstance(result, tuple) else None)


@pytest.mark.asyncio
async def test_metadata_timeout_falls_back_and_does_not_retry(media, monkeypatch):
    add, post, _ = media
    cancelled = asyncio.Event()

    async def slow(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    lookup = AsyncMock(side_effect=slow)
    monkeypatch.setattr(submission, "get_song_title_with_artist", lookup)
    monkeypatch.setattr(submission, "SONG_DETAILS_TIMEOUT", 0.03)
    async with asyncio.timeout(0.5):
        result = await submission.submit_request_song(submission.RequestSongSubmission(1, 2, 3, "123", "local"))
    assert result == submission.ACCEPTED_REPLY
    assert cancelled.is_set()
    lookup.assert_awaited_once()
    add.assert_awaited_once()
    post.assert_awaited_once()
    payload = add.await_args.args[1]
    assert "song_name" not in payload


@pytest.mark.asyncio
async def test_outer_cancellation_propagates_before_registration(media, monkeypatch):
    add, post, _ = media
    searching = asyncio.Event()

    async def slow(*args, **kwargs):
        searching.set()
        await asyncio.Event().wait()

    lookup = AsyncMock(side_effect=slow)
    monkeypatch.setattr(submission, "get_song_title_with_artist", lookup)
    task = asyncio.create_task(
        submission.submit_request_song(submission.RequestSongSubmission(1, 2, 3, "123", "local"))
    )
    await searching.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    lookup.assert_awaited_once()
    add.assert_not_awaited()
    post.assert_not_awaited()


@pytest.mark.asyncio
async def test_unresolved_song_never_looks_up_or_dispatches(media, monkeypatch):
    add, post, _ = media
    lookup = AsyncMock()
    monkeypatch.setattr(submission, "get_song_id", AsyncMock(return_value=None))
    monkeypatch.setattr(submission, "get_song_title_with_artist", lookup)
    assert (
        await submission.submit_request_song(submission.RequestSongSubmission(1, 2, 3, "not found", "local"))
        == submission.FAILED_REPLY
    )
    lookup.assert_not_awaited()
    add.assert_not_awaited()
    post.assert_not_awaited()


@pytest.mark.asyncio
async def test_original_song_title_command_keeps_display(monkeypatch):
    import pallas_plugin_sing as sing

    progress = AsyncMock(return_value=SimpleNamespace(song_id="123"))
    monkeypatch.setattr(sing, "GroupConfig", lambda _: SimpleNamespace(sing_progress=progress))
    lookup = AsyncMock(return_value=("歌名", ["甲", "乙"]))
    monkeypatch.setattr(sing, "get_song_title_with_artist", lookup)
    monkeypatch.setattr(sing, "guard_command_cooldown", AsyncMock(return_value=True))
    finish = AsyncMock()
    monkeypatch.setattr(sing, "safe_finish", finish)
    event = SimpleNamespace(group_id=2, self_id=1)
    await sing.song_title_cmd.handlers[-1].call(event)
    lookup.assert_awaited_once_with("123")
    finish.assert_awaited_once_with(sing.song_title_cmd, "歌名 - 甲 / 乙")
