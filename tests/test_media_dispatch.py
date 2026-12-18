import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from pallas_plugin_ai_media_runtime.submit import dispatch_media_task


@pytest.mark.parametrize(
    ("response", "error", "reason"),
    [
        (httpx.Response(401), None, "auth_failed"),
        (httpx.Response(429), None, "queue_failed"),
        (None, httpx.ConnectError("offline"), "connect_failed"),
        (None, httpx.ConnectTimeout("connect timeout"), "connect_failed"),
        (None, httpx.PoolTimeout("pool timeout"), "connect_failed"),
        (httpx.Response(422), None, "submit_rejected"),
        (httpx.Response(400), None, "submit_rejected"),
        (httpx.Response(409, json={"detail": "media request ID conflict"}), None, None),
        (httpx.Response(503, json={"detail": {"code": "reservation_unavailable"}}), None, None),
        (httpx.Response(503, json={"detail": {"code": "dispatch_unknown"}}), None, None),
        (httpx.Response(503, json={"detail": {"code": "task_terminal"}}), None, None),
        (httpx.Response(503), None, None),
        (httpx.Response(408), None, None),
        (httpx.Response(425), None, None),
        (httpx.Response(499), None, None),
        (httpx.Response(407), None, None),
        (httpx.Response(301), None, None),
        (None, httpx.ProxyError("proxy"), None),
        (None, httpx.WriteError("transport"), None),
        (None, httpx.ReadError("transport"), None),
        (None, httpx.ReadTimeout("unknown"), None),
        (httpx.Response(502), None, None),
        (httpx.Response(200, text="not JSON"), None, None),
    ],
)
@pytest.mark.asyncio
async def test_dispatch_cleans_up_only_definite_failure(response, error, reason):
    tasks = SimpleNamespace(add_task=AsyncMock(return_value="ok"), remove_task=AsyncMock())
    post = AsyncMock(return_value=response, side_effect=error)
    result = await dispatch_media_task(tasks, post, request_id="r", payload={}, url="http://ai.test/tts/r", body={})
    post.assert_awaited_once()
    if reason:
        assert result.state == "failed"
        tasks.remove_task.assert_awaited_once_with("r", failure_class=reason)
    else:
        assert result.state == "unknown"
        tasks.remove_task.assert_not_awaited()


@pytest.mark.parametrize("registration", ["conflict", "invalid", RuntimeError("registration failure")])
@pytest.mark.asyncio
async def test_dispatch_never_posts_or_removes_on_failed_registration(registration):
    add = (
        AsyncMock(side_effect=registration)
        if isinstance(registration, Exception)
        else AsyncMock(return_value=registration)
    )
    tasks = SimpleNamespace(add_task=add, remove_task=AsyncMock())
    post = AsyncMock()
    result = await dispatch_media_task(tasks, post, request_id="r", payload={}, url="http://ai.test/tts/r", body={})
    assert result.state == "failed"
    post.assert_not_awaited()
    tasks.remove_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelled_dispatch_retains_binding_without_replaying():
    tasks = SimpleNamespace(add_task=AsyncMock(return_value="ok"), remove_task=AsyncMock())
    post = AsyncMock(side_effect=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await dispatch_media_task(tasks, post, request_id="r", payload={}, url="http://ai.test/tts/r", body={})
    post.assert_awaited_once()
    tasks.remove_task.assert_not_awaited()


@pytest.mark.parametrize(
    "failure",
    [ValueError("invalid media submission failure"), ValueError("unrelated failure"), httpx.ReadTimeout("unknown")],
)
@pytest.mark.asyncio
async def test_rejection_category_fallback_only_when_old_bot_proves_validation_failure(failure):
    tasks = SimpleNamespace(
        add_task=AsyncMock(return_value="ok"),
        remove_task=AsyncMock(side_effect=[failure, None]),
    )
    post = AsyncMock(side_effect=httpx.ConnectError("offline"))
    result = await dispatch_media_task(tasks, post, request_id="r", payload={}, url="http://ai.test/tts/r", body={})
    assert result.state == "failed"
    post.assert_awaited_once()
    assert tasks.remove_task.await_args_list[0].kwargs == {"failure_class": "connect_failed"}
    if isinstance(failure, ValueError) and str(failure) == "invalid media submission failure":
        assert tasks.remove_task.await_count == 2
        assert tasks.remove_task.await_args_list[1].kwargs == {"failure_class": "submit_failed"}
    else:
        assert tasks.remove_task.await_count == 1
