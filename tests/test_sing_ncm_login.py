from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("pallas.api.runtime")

import nonebot  # noqa: E402

nonebot.init(driver="nonebot.drivers.none:Driver")  # noqa: E402

from pallas_plugin_sing import ncm_login  # noqa: E402


class JsonResponse:
    def __init__(self, payload: object):
        self.payload = payload

    def json(self) -> object:
        return self.payload


@pytest.mark.asyncio
async def test_get_song_title_with_artist_returns_name_and_artists(monkeypatch: pytest.MonkeyPatch) -> None:
    get = AsyncMock(return_value=JsonResponse({"name": "青花瓷", "artists": ["周杰伦"]}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: "http://media:9099")

    result = await ncm_login.get_song_title_with_artist(123)

    assert result == ("青花瓷", ["周杰伦"])
    get.assert_awaited_once_with(
        "http://media:9099/v1/ncm/songs/123",
        headers={"Authorization": "Bearer secret-token"},
        timeout=ncm_login.NCM_SEARCH_TIMEOUT,
    )


@pytest.mark.asyncio
async def test_get_song_title_with_artist_falls_back_without_artists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ncm_login.HTTPXClient,
        "get",
        AsyncMock(return_value=JsonResponse({"name": "青花瓷", "artists": []})),
    )
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})

    assert await ncm_login.get_song_title_with_artist(123) == ("青花瓷", [])


@pytest.mark.asyncio
async def test_get_song_title_with_artist_returns_none_on_empty_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ncm_login.HTTPXClient,
        "get",
        AsyncMock(return_value=JsonResponse({"name": "", "artists": []})),
    )
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})

    assert await ncm_login.get_song_title_with_artist(123) is None


@pytest.mark.asyncio
async def test_get_song_title_with_artist_returns_none_on_missing_service(monkeypatch: pytest.MonkeyPatch) -> None:
    get = AsyncMock(return_value=None)
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})

    assert await ncm_login.get_song_title_with_artist(123) is None
    get.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_song_title_with_artist_does_not_request_without_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get = AsyncMock()
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: None)

    assert await ncm_login.get_song_title_with_artist(123) is None
    get.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_song_id_keeps_numeric_shortcut(monkeypatch: pytest.MonkeyPatch) -> None:
    get = AsyncMock()
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)

    assert await ncm_login.get_song_id("123") == "123"
    get.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_song_id_uses_authenticated_media_search(monkeypatch: pytest.MonkeyPatch) -> None:
    get = AsyncMock(return_value=JsonResponse({"song_id": 123}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: "http://media:9099")

    assert await ncm_login.get_song_id("青花瓷") == 123
    get.assert_awaited_once_with(
        "http://media:9099/v1/ncm/search",
        params={"q": "青花瓷"},
        headers={"Authorization": "Bearer secret-token"},
        timeout=ncm_login.NCM_SEARCH_TIMEOUT,
    )


@pytest.mark.asyncio
async def test_get_song_id_returns_none_for_missing_token_or_invalid_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get = AsyncMock()
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: None)
    assert await ncm_login.get_song_id("青花瓷") is None
    get.assert_not_awaited()

    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})
    get.return_value = JsonResponse({"song_id": "not numeric"})
    assert await ncm_login.get_song_id("青花瓷") is None


@pytest.mark.asyncio
async def test_ncm_sms_failure_finishes_without_asking_captcha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ncm_login,
        "HTTPXClient",
        SimpleNamespace(
            post=AsyncMock(return_value=JsonResponse({"code": 500})),
            get=AsyncMock(),
        ),
    )
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: "http://media:9099")
    finish = AsyncMock()
    monkeypatch.setattr(ncm_login.ncm_login_cmd, "finish", finish)
    state = {"need_phone": True}

    await ncm_login.got_phone(SimpleNamespace(self_id=1001), state, phone="13800138000")

    assert "need_captcha" not in state
    finish.assert_awaited_once_with("验证码发送失败，请稍后重试。")


@pytest.mark.asyncio
async def test_get_song_id_returns_none_when_request_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ncm_login, "HTTPXClient", SimpleNamespace(get=AsyncMock(side_effect=RuntimeError("offline"))))
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer secret-token"})

    assert await ncm_login.get_song_id("青花瓷") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [None, 123, True, [], {}, "  "])
async def test_song_title_rejects_non_string_name(monkeypatch, name):
    get = AsyncMock(return_value=JsonResponse({"name": name, "artists": ["周杰伦"]}))
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer fixture"})
    assert await ncm_login.get_song_title_with_artist(123) is None


@pytest.mark.asyncio
async def test_song_title_preserves_artist_order_and_ignores_non_strings(monkeypatch):
    get = AsyncMock(
        return_value=JsonResponse({"name": " 青花瓷 ", "artists": [None, 12, " 周杰伦 ", "", {}, " 歌手乙 "]})
    )
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer fixture"})
    assert await ncm_login.get_song_title_with_artist(123) == ("青花瓷", ["周杰伦", "歌手乙"])


@pytest.mark.asyncio
async def test_best_effort_song_details_do_not_retry_or_follow_redirects(monkeypatch):
    import httpx

    requests = []
    warnings = []
    monkeypatch.setattr(ncm_login, "logger", SimpleNamespace(warning=lambda *args: warnings.append(args)))

    async def fail(request):
        requests.append(request)
        raise httpx.ConnectTimeout("private fixture exception")

    client_factory = httpx.AsyncClient
    monkeypatch.setattr(
        ncm_login.httpx,
        "AsyncClient",
        lambda **kwargs: client_factory(transport=httpx.MockTransport(fail), **kwargs),
    )
    retrying_get = AsyncMock()
    monkeypatch.setattr(ncm_login.HTTPXClient, "get", retrying_get)
    monkeypatch.setattr(ncm_login, "ncm_api_headers", lambda: {"Authorization": "Bearer fixture"})
    monkeypatch.setattr(ncm_login, "sing_server_url", lambda: "http://media:9099")
    assert await ncm_login.get_song_title_with_artist(123, single_attempt_timeout=1) is None
    assert len(requests) == 1
    assert warnings == []
    retrying_get.assert_not_awaited()

    retrying_get.side_effect = RuntimeError("interactive failure")
    assert await ncm_login.get_song_title_with_artist(123) is None
    assert len(warnings) == 1
