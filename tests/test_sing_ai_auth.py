from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

pytest.importorskip("pallas.api.config")

import nonebot  # noqa: E402
from nonebot.adapters.onebot.v11 import PrivateMessageEvent  # noqa: E402

nonebot.init(driver="nonebot.drivers.none:Driver")  # noqa: E402

from pallas_plugin_sing import ncm_login  # noqa: E402
from pallas_plugin_sing import submission as submission_mod  # noqa: E402
from pallas_plugin_tts import service as tts_service  # noqa: E402

TOKEN = "test-ai-bearer-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
AI_ORIGIN = "http://ai.local:9099"


class JsonResponse:
    def __init__(self, payload: object, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> object:
        return self._payload


class FakeTaskManager:
    def __init__(self) -> None:
        self.added: list[tuple[str, dict]] = []
        self.removed: list[str] = []

    async def add_task(self, request_id: str, payload: dict) -> None:
        self.added.append((request_id, payload))

    async def remove_task(self, request_id: str) -> None:
        self.removed.append(request_id)


class FakeGroupConfig:
    def __init__(self, group_id: int) -> None:
        self.group_id = group_id

    async def update_sing_progress(self, progress: object) -> None:
        self.progress = progress


def make_sing_config(**overrides: object) -> SimpleNamespace:
    base: dict[str, object] = {
        "sing_endpoint": "/api/sing",
        "play_endpoint": "/api/play",
        "request_endpoint": "/api/request",
        "sing_length": 120,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.fixture
def ai_token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("TTS_API_TOKEN", TOKEN)
    monkeypatch.delenv("PALLAS_AI_API_TOKEN", raising=False)
    monkeypatch.delenv("API_BEARER_TOKEN", raising=False)
    return TOKEN


def patch_sing_env(monkeypatch: pytest.MonkeyPatch, endpoint_response: JsonResponse) -> AsyncMock:
    monkeypatch.setattr(submission_mod, "TaskManager", FakeTaskManager())
    monkeypatch.setattr(submission_mod, "GroupConfig", FakeGroupConfig)
    monkeypatch.setattr(submission_mod, "get_sing_config", lambda: make_sing_config())
    monkeypatch.setattr(submission_mod, "sing_server_url", lambda cfg=None: AI_ORIGIN)
    post = AsyncMock(return_value=endpoint_response)
    monkeypatch.setattr(submission_mod.HTTPXClient, "post", post)
    return post


@pytest.mark.asyncio
async def test_sing_submission_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    post = patch_sing_env(monkeypatch, JsonResponse({"task_id": "remote-sing"}))
    monkeypatch.setattr(submission_mod, "get_song_id", AsyncMock(return_value="123"))
    monkeypatch.setattr(submission_mod, "get_song_title_with_artist", AsyncMock(return_value=("青花瓷", ["周杰伦"])))

    reply = await submission_mod.submit_sing(
        submission_mod.SingSubmission(bot_id=1, group_id=2, user_id=3, speaker="pallas", song_query="青花瓷")
    )

    assert reply == submission_mod.ACCEPTED_REPLY
    assert submission_mod.TaskManager.added[0][1]["song_name"] == "青花瓷"
    assert submission_mod.TaskManager.added[0][1]["song_artist"] == "周杰伦"
    url = post.await_args.args[0]
    assert url.startswith(f"{AI_ORIGIN}/api/sing/")
    assert post.await_args.kwargs["headers"] == BEARER


@pytest.mark.asyncio
async def test_play_submission_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    post = patch_sing_env(monkeypatch, JsonResponse({"task_id": "remote-play"}))

    reply = await submission_mod.submit_play(
        submission_mod.PlaySubmission(bot_id=1, group_id=2, user_id=3, speaker="pallas")
    )

    assert reply == submission_mod.ACCEPTED_REPLY
    assert post.await_args.args[0].startswith(f"{AI_ORIGIN}/api/play/")
    assert post.await_args.kwargs["headers"] == BEARER


@pytest.mark.asyncio
async def test_request_song_submission_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    post = patch_sing_env(monkeypatch, JsonResponse({"task_id": "remote-request"}))
    monkeypatch.setattr(submission_mod, "get_song_id", AsyncMock(return_value="123"))
    monkeypatch.setattr(submission_mod, "get_song_title_with_artist", AsyncMock(return_value=("青花瓷", ["周杰伦"])))

    reply = await submission_mod.submit_request_song(
        submission_mod.RequestSongSubmission(bot_id=1, group_id=2, user_id=3, song_name="青花瓷")
    )

    assert reply == submission_mod.ACCEPTED_REPLY
    assert submission_mod.TaskManager.added[0][1]["song_name"] == "青花瓷"
    assert submission_mod.TaskManager.added[0][1]["song_artist"] == "周杰伦"
    assert post.await_args.args[0].startswith(f"{AI_ORIGIN}/api/request/")
    assert post.await_args.kwargs["headers"] == BEARER


@pytest.mark.asyncio
async def test_submit_registered_task_omits_header_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(submission_mod, "TaskManager", FakeTaskManager())
    monkeypatch.setattr(submission_mod, "tts_auth_headers", dict)
    post = AsyncMock(return_value=JsonResponse({"task_id": "remote"}))
    monkeypatch.setattr(submission_mod.HTTPXClient, "post", post)

    await submission_mod.submit_registered_task(
        request_id="req-1",
        payload={"bot_id": 1, "group_id": 2, "user_id": 3, "task_type": "play", "start_time": 0.0},
        url=f"{AI_ORIGIN}/api/play/req-1",
        body={"speaker": "pallas"},
    )

    assert post.await_args.kwargs["headers"] is None


@pytest.mark.asyncio
async def test_ncm_send_sms_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    post = AsyncMock(return_value=JsonResponse({"code": 200}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "post", post)
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: AI_ORIGIN)
    monkeypatch.setattr(ncm_login.ncm_login_cmd, "send", AsyncMock())

    await ncm_login.got_phone(SimpleNamespace(self_id=1001), {"need_phone": True}, phone="13800138000")

    post.assert_awaited_once_with(
        f"{AI_ORIGIN}/api/ncm/login/cellphone/send-sms",
        json={"phone": "13800138000", "ctcode": 86},
        headers=BEARER,
    )


@pytest.mark.asyncio
async def test_ncm_verify_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    post = AsyncMock(return_value=JsonResponse({"success": True}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "post", post)
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: AI_ORIGIN)
    monkeypatch.setattr(ncm_login.ncm_login_cmd, "send", AsyncMock())

    await ncm_login.got_captcha(
        SimpleNamespace(self_id=1001), {"need_captcha": True, "phone": "13800138000"}, captcha="123456"
    )

    post.assert_awaited_once_with(
        f"{AI_ORIGIN}/api/ncm/login/cellphone/verify-sms",
        json={"phone": "13800138000", "captcha": "123456", "ctcode": 86},
        headers=BEARER,
    )


@pytest.mark.asyncio
async def test_ncm_logout_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    post = AsyncMock(return_value=JsonResponse({"success": True}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "post", post)
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: AI_ORIGIN)
    monkeypatch.setattr(ncm_login.ncm_logout_cmd, "finish", AsyncMock())

    await ncm_login.handle_logout(PrivateMessageEvent.model_construct(self_id=1001))

    post.assert_awaited_once_with(f"{AI_ORIGIN}/api/ncm/login/logout", headers=BEARER)


@pytest.mark.asyncio
async def test_ncm_status_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    get = AsyncMock(return_value=JsonResponse({"success": True}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: AI_ORIGIN)

    assert await ncm_login.is_ncm_logged_in() is True
    get.assert_awaited_once_with(f"{AI_ORIGIN}/api/ncm/login/status", headers=BEARER)


@pytest.mark.asyncio
async def test_tts_submission_sends_bearer(monkeypatch: pytest.MonkeyPatch, ai_token: str) -> None:
    monkeypatch.setattr(tts_service, "TaskManager", FakeTaskManager())
    monkeypatch.setattr(tts_service, "tts_server_url", lambda cfg=None: AI_ORIGIN)
    post = AsyncMock(return_value=JsonResponse({"task_id": "tts-1"}))
    monkeypatch.setattr(tts_service.HTTPXClient, "post", post)

    error = await tts_service.submit_tts_request({
        "request_id": "req-tts",
        "bot_id": 1,
        "group_id": 2,
        "user_id": 3,
        "text": "你好",
    })

    assert error is None
    assert post.await_args.args[0].startswith(f"{AI_ORIGIN}/v1/tts/")
    assert post.await_args.kwargs["headers"] == BEARER


@pytest.mark.asyncio
async def test_httpx_client_does_not_follow_cross_origin_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(302, headers={"Location": "http://evil.example/steal"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(submission_mod.HTTPXClient, "_client", client)
    try:
        await submission_mod.HTTPXClient.post(f"{AI_ORIGIN}/api/sing/req-1", json={}, headers=BEARER)
    finally:
        await client.aclose()

    # 302 未被跟随，Authorization 只发往 AI 目标 origin，未泄漏给重定向目标
    assert seen == [(f"{AI_ORIGIN}/api/sing/req-1", f"Bearer {TOKEN}")]


@pytest.mark.asyncio
async def test_request_song_lookup_failure_returns_original_failed_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(submission_mod, "get_sing_config", lambda: make_sing_config())
    monkeypatch.setattr(submission_mod, "get_song_id", AsyncMock(return_value=None))

    reply = await submission_mod.submit_request_song(
        submission_mod.RequestSongSubmission(bot_id=1, group_id=2, user_id=3, song_name="不存在")
    )

    assert reply == submission_mod.FAILED_REPLY


@pytest.mark.asyncio
async def test_submit_registered_task_exception_cleans_up_and_returns_short_failure(
    monkeypatch: pytest.MonkeyPatch,
    ai_token: str,
) -> None:
    tasks = FakeTaskManager()
    monkeypatch.setattr(submission_mod, "TaskManager", tasks)
    monkeypatch.setattr(
        submission_mod.HTTPXClient,
        "post",
        AsyncMock(side_effect=RuntimeError("offline")),
    )

    response, task_id = await submission_mod.submit_registered_task(
        request_id="req-err",
        payload={"bot_id": 1, "group_id": 2, "user_id": 3, "task_type": "sing", "start_time": 0.0},
        url=f"{AI_ORIGIN}/api/sing/req-err",
        body={"speaker": "pallas"},
    )

    assert response is None
    assert task_id == ""
    assert tasks.removed == ["req-err"]


@pytest.mark.asyncio
async def test_tts_submission_exception_returns_short_reply(
    monkeypatch: pytest.MonkeyPatch,
    ai_token: str,
) -> None:
    tasks = FakeTaskManager()
    monkeypatch.setattr(tts_service, "TaskManager", tasks)
    monkeypatch.setattr(tts_service, "tts_server_url", lambda cfg=None: AI_ORIGIN)
    monkeypatch.setattr(tts_service.HTTPXClient, "post", AsyncMock(side_effect=RuntimeError("offline")))

    error = await tts_service.submit_tts_request({
        "request_id": "req-tts-err",
        "bot_id": 1,
        "group_id": 2,
        "user_id": 3,
        "text": "你好",
    })

    assert error == tts_service.TTS_SUBMIT_FAILED_REPLY
    assert tasks.removed == ["req-tts-err"]
