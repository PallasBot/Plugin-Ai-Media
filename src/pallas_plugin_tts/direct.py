from __future__ import annotations

from pallas.api.limits import is_command_cooldown_ready, refresh_command_cooldown
from pallas.api.runtime import (
    DirectCommandContext,
    DirectCommandResult,
    DirectWorkJob,
    completion_effect,
    matcher_fallback,
    register_prefix_command_handler,
    reply,
)
from ulid import ULID

from .config import get_tts_config
from .text import extract_speak_text, is_speak_command_text

TTS_COMMAND_ID = "tts.speak"
TTS_PREFIX = "牛牛说"


async def speak(context: DirectCommandContext) -> DirectCommandResult:
    cfg = get_tts_config()
    if not cfg.tts_enable:
        return reply("牛牛说还没开启，请稍后再试。")

    route = (cfg.tts_route or "sidecar").strip().lower()
    if route != "sidecar":
        return reply("牛牛说暂时不可用，请稍后再试。")

    raw = context.command_text.strip()
    if not is_speak_command_text(raw):
        return matcher_fallback("invalid_command_shape")
    text = extract_speak_text(raw)
    if not text:
        return reply("用法：牛牛说 你好呀（「牛牛说」后加空格）。")
    max_chars = int(cfg.tts_max_chars)
    if len(text) > max_chars:
        return reply(f"太长了，请控制在 {max_chars} 字以内。")
    if not await is_command_cooldown_ready(context.event, TTS_COMMAND_ID):
        return matcher_fallback("cooldown")

    request_id = str(ULID())
    job = DirectWorkJob(
        kind="tts.submit",
        payload={
            "request_id": request_id,
            "bot_id": context.bot_id,
            "group_id": context.group_id,
            "user_id": int(context.event.user_id),
            "text": text,
            "message_id": context.message_id,
        },
        idempotency_key=f"tts:{context.bot_id}:{context.group_id}:{context.message_id}",
    )

    async def refresh_cooldown() -> None:
        await refresh_command_cooldown(context.event, TTS_COMMAND_ID)

    return DirectCommandResult(
        work_jobs=(job,),
        effects=(completion_effect("tts.speak.cooldown", refresh_cooldown),),
    )


SPEAK_DECLARATION = register_prefix_command_handler(
    handler_id="tts.speak.direct",
    module="tts",
    prefixes=(TTS_PREFIX,),
    command_id=TTS_COMMAND_ID,
    execute=speak,
)
