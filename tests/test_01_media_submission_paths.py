"""Verify direct and aux submission bindings without contacting QQ or an AI server."""

from __future__ import annotations

from hashlib import sha256
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import nonebot
import pytest

nonebot.init()

from pallas.core.platform.ai_callback import http as callback_http  # noqa: E402

from pallas_plugin_sing import submission as sing_submission  # noqa: E402
from pallas_plugin_tts import service as tts_service  # noqa: E402


@pytest.mark.parametrize("capability", ["sing", "play", "request", "tts"])
@pytest.mark.parametrize(
    "scenario",
    [
        "accepted",
        "definite_rejection",
        "legacy_503",
        "reservation_unavailable",
        "dispatch_unknown",
        "conflict",
        "local_conflict",
        "read_timeout",
    ],
)
@pytest.mark.asyncio
async def test_four_submit_paths_preserve_binding(monkeypatch, capability, scenario):
    # Stable local callback ID, deliberately distinct from the AI task ID.
    local_id = "request-1"
    base = "http://media.example:9101"
    registrations: dict[str, dict] = {}
    removed: list[tuple[str, str]] = []
    calls: list[tuple[str, dict]] = []
    original = {"bot_id": 99, "group_id": 88, "user_id": 77, "task_type": capability}
    if scenario == "local_conflict":
        registrations[local_id] = original.copy()

    async def add_task(request_id, payload):
        assert request_id == local_id
        if request_id in registrations:
            return "conflict"
        registrations[request_id] = dict(payload)
        return "ok"

    async def remove_task(request_id, *, failure_class):
        removed.append((request_id, failure_class))
        registrations.pop(request_id)

    async def post(url, *, json, **_kwargs):
        assert local_id in registrations  # registration must precede HTTP
        calls.append((url, json))
        if scenario == "read_timeout":
            raise httpx.ReadTimeout("collector")
        if scenario == "accepted":
            return httpx.Response(200, json={"task_id": "ai-task-1"})
        if scenario in {"reservation_unavailable", "dispatch_unknown"}:
            return httpx.Response(503, json={"detail": {"code": scenario, "message": "controlled"}})
        return httpx.Response({"definite_rejection": 401, "legacy_503": 503, "conflict": 409}[scenario])

    tasks = SimpleNamespace(add_task=add_task, remove_task=remove_task)
    config = SimpleNamespace(
        sing_endpoint="/v1/sing", play_endpoint="/v1/play", request_endpoint="/v1/request", sing_length=120
    )
    group_progress = AsyncMock()
    monkeypatch.setattr(sing_submission, "TaskManager", tasks)
    monkeypatch.setattr(sing_submission, "get_sing_config", lambda: config)
    monkeypatch.setattr(sing_submission, "sing_server_url", lambda _cfg: base)
    monkeypatch.setattr(sing_submission, "tts_auth_headers", dict)
    monkeypatch.setattr(sing_submission, "get_song_id", AsyncMock(return_value="123"))
    monkeypatch.setattr(sing_submission, "get_song_title_with_artist", AsyncMock(return_value=None))
    monkeypatch.setattr(
        sing_submission, "GroupConfig", lambda _group_id: SimpleNamespace(update_sing_progress=group_progress)
    )
    monkeypatch.setattr(sing_submission, "remember_message_task", lambda *_args: None)
    monkeypatch.setattr(sing_submission, "ULID", lambda: local_id)
    monkeypatch.setattr(sing_submission, "post_once", post)
    monkeypatch.setattr(tts_service, "TaskManager", tasks)
    monkeypatch.setattr(
        tts_service, "get_tts_config", lambda: SimpleNamespace(tts_endpoint="/v1/tts", tts_timeout_sec=10)
    )
    monkeypatch.setattr(tts_service, "tts_server_url", lambda _cfg: base)
    monkeypatch.setattr(tts_service, "tts_auth_headers", lambda _cfg: {})
    monkeypatch.setattr(tts_service, "post_once", post)

    common = {"bot_id": 1, "group_id": 2, "user_id": 3}
    if capability == "sing":
        reply = await sing_submission.submit_sing(
            sing_submission.SingSubmission(**common, speaker="pallas", song_query="test", request_id=local_id)
        )
    elif capability == "play":
        reply = await sing_submission.submit_play(sing_submission.PlaySubmission(**common, speaker="pallas"))
    elif capability == "request":
        reply = await sing_submission.submit_request_song(
            sing_submission.RequestSongSubmission(**common, song_name="test", request_id=local_id)
        )
    else:
        reply = await tts_service.submit_tts_request({
            **common,
            "request_id": local_id,
            "text": "private-body-not-persisted",
        })

    if scenario == "local_conflict":
        assert calls == []
        assert removed == []
        assert registrations[local_id] == original
        return

    assert len(calls) == 1
    assert calls[0][0] == f"{base}/v1/{capability}/{local_id}"
    assert "ai-task-1" not in registrations
    if scenario == "definite_rejection":
        assert registrations == {}
        assert removed == [(local_id, "auth_failed")]
        assert reply in {sing_submission.FAILED_REPLY, tts_service.TTS_SUBMIT_FAILED_REPLY}
        return

    binding = registrations[local_id]
    assert int(binding["bot_id"]) == 1
    assert binding["group_id"] == 2
    assert binding["user_id"] == 3
    assert binding["task_type"] == capability
    assert binding["media_submit_origin"] == sha256(base.encode()).hexdigest()
    assert base not in str(binding)
    assert "private-body-not-persisted" not in str(binding)
    assert removed == []
    if scenario == "accepted":
        assert reply == (None if capability == "tts" else sing_submission.ACCEPTED_REPLY)
    else:
        assert "不要重复提交" in reply
        group_progress.assert_not_awaited()


@pytest.fixture
def bot_ledger(tmp_path, monkeypatch):
    if find_spec("pallas.core.platform.ai_callback.media_task_ledger") is None:
        return None  # Bot 4.5.0 has the callback registry but no observation ledger.
    from pallas.core.platform.ai_callback import media_task_ledger

    monkeypatch.setattr(media_task_ledger, "media_task_store_path", lambda: tmp_path / "media_tasks.json")
    return media_task_ledger


@pytest.mark.asyncio
async def test_unknown_delivery_binding_against_real_bot_registry(bot_ledger, monkeypatch):
    """Run against the imported Pallas-Bot dependency, isolated from real storage/Redis."""
    import asyncio
    import time

    from pallas.core.foundation.config import TaskManager
    from pallas.core.platform.coord import redis_settings

    from pallas_plugin_ai_media_runtime.conn import media_submit_origin
    from pallas_plugin_ai_media_runtime.submit import dispatch_media_task

    monkeypatch.setattr(redis_settings, "coord_redis_task_required", lambda: False)
    monkeypatch.setattr(redis_settings, "coord_redis_enabled", lambda: False)
    monkeypatch.setattr(TaskManager, "_tasks", {})
    monkeypatch.setattr(TaskManager, "_terminal", {})
    monkeypatch.setattr(TaskManager, "_lock", asyncio.Lock())
    monkeypatch.delenv("PALLAS_BOT_ROLE", raising=False)

    request_id = "binding-id"
    payload = {
        "bot_id": "1",
        "group_id": 2,
        "user_id": 3,
        "task_type": "tts",
        "start_time": time.time(),
        "text_chars": 5,
        "media_submit_origin": media_submit_origin("http://media.example:9101"),
    }
    post = AsyncMock(return_value=httpx.Response(503, json={"detail": {"code": "dispatch_unknown"}}))
    result = await dispatch_media_task(
        TaskManager,
        post,
        request_id=request_id,
        payload=payload,
        url="http://media.example:9101/v1/tts/binding-id",
        body={"text": "hello"},
    )
    assert result.state == "unknown"
    post.assert_awaited_once()
    # Repeat with different group cannot register or post and must not remove original.
    duplicate = await dispatch_media_task(
        TaskManager,
        post,
        request_id=request_id,
        payload={**payload, "group_id": 99},
        url="http://media.example:9101/v1/tts/binding-id",
        body={"text": "hello"},
    )
    assert duplicate.state == "failed"
    post.assert_awaited_once()
    record = await TaskManager.get_task(request_id)
    assert record is not None
    assert record["group_id"] == 2
    assert record["media_submit_origin"] == payload["media_submit_origin"]
    # Callback still has one legitimate claim. No AI ledger or POST result changes that.
    claimed = await TaskManager.claim_task(request_id)
    assert claimed is not None
    assert claimed["user_id"] == 3
    assert await TaskManager.claim_task(request_id) is None


@pytest.mark.parametrize(("status", "expected"), [(503, "unknown"), (401, "failed"), (422, "failed"), (None, "failed")])
@pytest.mark.asyncio
async def test_work_aux_registration_contract_against_real_bot_router(bot_ledger, monkeypatch, status, expected):
    """Exercise the real work→Bot HTTP registration route via isolated ASGI transport."""
    import asyncio
    import os
    import time

    from fastapi import FastAPI
    from pallas.core.foundation.config import TaskManager
    from pallas.core.platform.ai_callback import internal_auth, task_registration
    from pallas.core.platform.coord import redis_settings

    from pallas_plugin_ai_media_runtime.conn import media_submit_origin
    from pallas_plugin_ai_media_runtime.submit import dispatch_media_task

    # Two independent in-process registry objects represent main and aux.
    class MainTaskManager(TaskManager):
        _tasks = {}
        _terminal = {}
        _lock = asyncio.Lock()

    monkeypatch.setattr(redis_settings, "coord_redis_task_required", lambda: False)
    monkeypatch.setattr(redis_settings, "coord_redis_enabled", lambda: False)
    monkeypatch.setattr(TaskManager, "_tasks", {})
    monkeypatch.setattr(TaskManager, "_terminal", {})
    monkeypatch.setattr(TaskManager, "_lock", asyncio.Lock())
    monkeypatch.setattr(task_registration, "TaskManager", MainTaskManager)
    monkeypatch.setattr(internal_auth, "load_root_secret", lambda: b"fixture-secret" * 4)
    monkeypatch.setenv("PALLAS_BOT_ROLE", "work")

    app = FastAPI()
    monkeypatch.setattr(callback_http, "_http_registered", False)
    monkeypatch.setattr(callback_http, "get_app", lambda: app)
    if hasattr(callback_http, "get_driver"):
        monkeypatch.setattr(
            callback_http, "get_driver", lambda: SimpleNamespace(on_startup=lambda fn: fn, on_shutdown=lambda fn: fn)
        )
    callback_http.register_ai_callback_http()

    # Server scope has a main-process role while the outer request represents the work aux.
    async def bot_asgi(scope, receive, send):
        with monkeypatch.context() as main_scope:
            main_scope.setenv("PALLAS_BOT_ROLE", "bot")
            await app(scope, receive, send)
        assert os.environ["PALLAS_BOT_ROLE"] == "work"

    monkeypatch.setattr(
        task_registration,
        "_internal_client",
        lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=bot_asgi), trust_env=False, follow_redirects=False),
    )
    request_id = "aux-request"
    payload = {
        "bot_id": "1",
        "group_id": 2,
        "user_id": 3,
        "task_type": "tts",
        "start_time": time.time(),
        "text_chars": 5,
        "media_submit_origin": media_submit_origin("http://media.example:9101"),
    }

    async def post(*_args, **_kwargs):
        assert (await MainTaskManager.get_task(request_id))["group_id"] == 2
        if status is None:
            raise httpx.ConnectError("not connected")
        return httpx.Response(status)

    post_once = AsyncMock(side_effect=post)
    result = await dispatch_media_task(
        TaskManager,
        post_once,
        request_id=request_id,
        payload=payload,
        url="http://media.example:9101/v1/tts/aux-request",
        body={"text": "hello"},
    )
    assert result.state == expected
    post_once.assert_awaited_once()
    monkeypatch.setenv("PALLAS_BOT_ROLE", "bot")
    if expected == "unknown":
        pending = await MainTaskManager.get_task(request_id)
        assert pending["media_submit_origin"] == payload["media_submit_origin"]
        assert pending["user_id"] == 3
        assert await MainTaskManager.claim_task(request_id) is not None
    else:
        assert await MainTaskManager.get_task(request_id) is None
        if bot_ledger is not None:
            from pallas.core.platform.ai_callback.task_types import MEDIA_SUBMIT_FAILURES

            expected_failure = {None: "connect_failed", 401: "auth_failed", 422: "submit_rejected"}[status]
            if expected_failure not in MEDIA_SUBMIT_FAILURES:
                expected_failure = "submit_failed"
            assert bot_ledger.get_media_task(request_id)["failure_class"] == expected_failure
    assert await MainTaskManager.claim_task(request_id) is None
