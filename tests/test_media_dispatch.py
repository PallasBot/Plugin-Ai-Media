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
        (None, httpx.ConnectError("offline"), "submit_failed"),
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
