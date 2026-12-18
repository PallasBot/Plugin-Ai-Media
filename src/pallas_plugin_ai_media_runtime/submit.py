"""Dispatch once and retain the callback binding if receipt is uncertain."""

from __future__ import annotations

from dataclasses import dataclass
from inspect import Parameter, signature
from typing import Literal

import httpx
from nonebot import logger


@dataclass(frozen=True, slots=True)
class MediaSubmission:
    state: Literal["accepted", "failed", "unknown"]
    status: int | None = None
    remote_task_id: str = ""


def response_task_id(response) -> str:
    try:
        data = response.json()
    except (AttributeError, ValueError):
        return ""
    raw = data.get("task_id") if isinstance(data, dict) else None
    return str(raw).strip() if isinstance(raw, (str, int)) and not isinstance(raw, bool) else ""


def response_status_code(response) -> int | None:
    value = getattr(response, "status_code", None)
    return value if type(value) is int else None


async def post_once(url, *, json, headers, timeout_sec=10.0):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=timeout_sec) as client:
        return await client.post(url, json=json, headers=headers)


async def record_rejection(task_manager, request_id: str, failure_class: str) -> None:
    remove = task_manager.remove_task
    try:
        parameters = signature(remove).parameters
        if "failure_class" in parameters or any(p.kind == Parameter.VAR_KEYWORD for p in parameters.values()):
            try:
                await remove(request_id, failure_class=failure_class)
            except ValueError as exc:
                # The old Bot validates this keyword before touching any binding.
                # Do not retry cleanup for arbitrary errors or an ambiguous remote response.
                if (
                    failure_class not in {"connect_failed", "submit_rejected"}
                    or str(exc) != "invalid media submission failure"
                ):
                    raise
                await remove(request_id, failure_class="submit_failed")
        else:
            await remove(request_id)
    except Exception:
        logger.warning("Media task [{}] cleanup was not confirmed", request_id)


async def dispatch_media_task(task_manager, post, *, request_id, payload, url, body, headers=None, timeout_sec=10.0):
    try:
        registered = await task_manager.add_task(request_id, payload)
    except Exception:
        logger.warning("Media task [{}] registration was not confirmed; not sent", request_id)
        return MediaSubmission("failed")
    if registered != "ok":
        return MediaSubmission("failed")
    try:
        response = await post(url, json=body, headers=headers, timeout_sec=timeout_sec)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.InvalidURL, httpx.UnsupportedProtocol):
        await record_rejection(task_manager, request_id, "connect_failed")
        return MediaSubmission("failed")
    except Exception:
        logger.warning("Media task [{}] dispatch outcome unknown; retaining callback binding", request_id)
        return MediaSubmission("unknown")
    status = response_status_code(response)
    # Limit cleanup to established pre-dispatch client rejection statuses.
    # In particular, 409 may belong to another binding, and proxy statuses
    # such as 499/407, 408/425 and every 5xx are not proof of non-dispatch.
    if status in {400, 401, 403, 404, 405, 410, 413, 415, 422, 429}:
        reason = "auth_failed" if status in {401, 403} else "queue_failed" if status == 429 else "submit_rejected"
        await record_rejection(task_manager, request_id, reason)
        return MediaSubmission("failed", status=status)
    if status is not None and 200 <= status < 300 and (remote_id := response_task_id(response)):
        return MediaSubmission("accepted", status=status, remote_task_id=remote_id)
    logger.warning("Media task [{}] dispatch outcome unknown; retaining callback binding", request_id)
    return MediaSubmission("unknown", status=status)
