from pallas.api.config import field_help, install_hot_reload_config
from pydantic import BaseModel, Field

from pallas_plugin_ai_media_runtime.conn import resolve_ai_server_url

# 与 __init__ 里 SING_CMD / 续唱 / 点歌 / 查歌 后缀一致；供 ingress command_prefixes 展开
SING_COMMAND_SUFFIXES: tuple[str, ...] = (
    "唱歌",
    "继续唱",
    "接着唱",
    "点歌",
    "什么歌",
    "哪首歌",
    "啥歌",
)


def _ui(group: str, order: int, **extra: object) -> dict[str, object]:
    return {"ui_group": group, "ui_order": order, **extra}


def build_sing_command_prefixes(speakers: dict[str, str] | None) -> list[str]:
    """由音频映射的命令名前缀展开为 ingress 路由前缀（如 一歌 → 一歌唱歌）。"""
    prefixes: list[str] = []
    seen: set[str] = set()
    for name in speakers or {}:
        head = str(name or "").strip()
        if not head:
            continue
        for suffix in SING_COMMAND_SUFFIXES:
            item = f"{head}{suffix}"
            if item in seen:
                continue
            seen.add(item)
            prefixes.append(item)
    return prefixes


def iter_sing_speaker_prefixes(speakers: dict[str, str] | None) -> list[str]:
    """命令前缀列表（去空白、保序去重）。"""
    out: list[str] = []
    seen: set[str] = set()
    for name in speakers or {}:
        head = str(name or "").strip()
        if not head or head in seen:
            continue
        seen.add(head)
        out.append(head)
    return out


def match_bare_play_speaker(text: str, speakers: dict[str, str] | None) -> str | None:
    """明文恰为「〈音色前缀〉唱歌」时返回 speaker；带歌名或重复命令返回 None。"""
    plain = (text or "").strip()
    if not plain:
        return None
    sing_suffix = "唱歌"
    # 较长前缀优先，避免短前缀误匹配更长命令名
    for name, speaker in sorted(
        (speakers or {}).items(),
        key=lambda item: len(str(item[0] or "")),
        reverse=True,
    ):
        head = str(name or "").strip()
        voice = str(speaker or "").strip()
        if not head or not voice or not plain.startswith(head):
            continue
        rest = plain[len(head) :].strip()
        if rest == sing_suffix:
            return voice
    return None


def group_sing_speaker_prefixes(speakers: dict[str, str] | None) -> list[list[str]]:
    """按音色归组命令前缀（不暴露音色 id），组内保序去重。"""
    by_voice: dict[str, list[str]] = {}
    for prefix, voice in (speakers or {}).items():
        head = str(prefix or "").strip()
        vid = str(voice or "").strip()
        if not head or not vid:
            continue
        bucket = by_voice.setdefault(vid, [])
        if head not in bucket:
            bucket.append(head)
    return list(by_voice.values())


def format_sing_speakers_help(speakers: dict[str, str] | None) -> str:
    """帮助文案（单行）：按音色归组命令前缀，仅展示触发名（不暴露音色 id）。

    例：帕拉斯、牛牛；兔兔、阿米娅
    """
    groups = group_sing_speaker_prefixes(speakers)
    if not groups:
        return ""
    return "；".join("、".join(prefixes) for prefixes in groups)


def format_sing_speakers_help_list(speakers: dict[str, str] | None) -> str:
    """帮助详情用列表：标题 + 每音色一组 · 条目（组间空行，便于帮助图/Markdown 当列表）。"""
    groups = group_sing_speaker_prefixes(speakers)
    if not groups:
        return ""
    bullets = "\n".join(f"· {'、'.join(prefixes)}" for prefixes in groups)
    return f"可用音色：\n\n{bullets}"


def resolve_sing_plugin_metas(meta: object | None = None) -> list[object]:
    targets: list[object] = []
    if meta is not None:
        targets.append(meta)
    else:
        try:
            from pallas_plugin_sing import __plugin_meta__ as plugin_meta

            targets.append(plugin_meta)
        except Exception:
            pass

    try:
        from nonebot import get_loaded_plugins

        for plugin in get_loaded_plugins():
            module = getattr(plugin, "module", None)
            module_name = str(getattr(module, "__name__", "") or "")
            if module_name != "pallas_plugin_sing" and not module_name.endswith(".pallas_plugin_sing"):
                continue
            loaded_meta = getattr(plugin, "metadata", None)
            if loaded_meta is not None and loaded_meta not in targets:
                targets.append(loaded_meta)
            break
    except Exception:
        pass
    return targets


def apply_sing_speakers_to_menu_data(
    menu_data: list[dict],
    speakers: dict[str, str] | None,
) -> list[dict]:
    """按当前音频映射改写 trigger / detail，并附上可用音色。"""
    voice_suffix = format_sing_speakers_help_list(speakers)
    out: list[dict] = []
    for raw in menu_data:
        item = dict(raw)
        func = str(item.get("func") or "")
        detail = str(item.get("detail_des") or "").strip()
        if voice_suffix:
            # 去掉旧的「可用音色：…」尾巴，避免热载叠加
            if "可用音色：" in detail:
                detail = detail.split("可用音色：", 1)[0].rstrip("；;。 \n")
            base = detail.rstrip("；;。 \n")
            # 另起一段，帮助图/Markdown 按段换行，避免与正文糊成一团
            item["detail_des"] = f"{base}。\n\n{voice_suffix}" if base else voice_suffix

        if func == "牛牛唱歌":
            item["trigger_condition"] = "〈音色〉唱歌 歌曲名 [key=±N]"
        elif func == "随机播放":
            item["trigger_condition"] = "〈音色〉唱歌"
        elif func == "继续唱":
            item["trigger_condition"] = "〈音色〉继续唱 / 〈音色〉接着唱"
        elif func == "点歌":
            item["trigger_condition"] = "〈音色〉点歌 歌曲名"
        elif func == "牛牛什么歌":
            item["trigger_condition"] = "〈音色〉什么歌 / 〈音色〉哪首歌 / 〈音色〉啥歌"
        out.append(item)
    return out


def sync_sing_help_menu(
    speakers: dict[str, str] | None,
    *,
    meta: object | None = None,
) -> str:
    """把可用音色写入 plugin usage / menu_data。"""
    speakers_help = format_sing_speakers_help(speakers)
    for item in resolve_sing_plugin_metas(meta):
        extra = getattr(item, "extra", None)
        if not isinstance(extra, dict):
            continue
        menu = extra.get("menu_data")
        if isinstance(menu, list):
            extra["menu_data"] = apply_sing_speakers_to_menu_data(menu, speakers)
        try:
            from pallas.api.metadata import join_usage, usage_line

            lines = [
                usage_line("〈音色〉唱歌 〈歌曲名〉 [key=±N]", "AI 翻唱，可调音调"),
                usage_line("〈音色〉唱歌", "不指定歌名，按音色随机播放"),
                usage_line("〈音色〉继续唱 / 〈音色〉接着唱", "续唱上一首"),
                usage_line("〈音色〉点歌 〈歌曲名〉", "播放网易云原曲"),
                usage_line("〈音色〉什么歌 / 〈音色〉哪首歌 / 〈音色〉啥歌", "查询歌名与歌手"),
            ]
            if speakers_help:
                lines.append(usage_line("可用音色", speakers_help))
            item.usage = join_usage(*lines)
        except Exception:
            if speakers_help:
                item.usage = f"{getattr(item, 'usage', '')}\n可用音色：{speakers_help}".strip()
    return speakers_help


def sync_sing_ingress_command_prefixes(
    speakers: dict[str, str] | None,
    *,
    meta: object | None = None,
) -> list[str]:
    """把 sing_speakers 同步进插件 metadata.command_prefixes，并清空 ingress 路由缓存。"""
    prefixes = build_sing_command_prefixes(speakers)
    for item in resolve_sing_plugin_metas(meta):
        extra = getattr(item, "extra", None)
        if isinstance(extra, dict):
            extra["command_prefixes"] = list(prefixes)

    sync_sing_help_menu(speakers, meta=meta)

    try:
        from pallas.core.platform.ingress.plugin_command_plaintext import (
            clear_plugin_command_plaintext_cache,
        )

        clear_plugin_command_plaintext_cache()
    except Exception:
        try:
            from pallas.core.platform.ingress.route_index import clear_route_index_cache

            clear_route_index_cache()
        except Exception:
            pass
    return prefixes


class Config(BaseModel, extra="ignore"):
    ai_server_host: str = Field(
        default="127.0.0.1",
        description=field_help(
            "点歌/唱歌服务所在机器的地址",
            "由 AI 配置 · 媒体服务统一管理；此处仅作兼容回退",
        ),
        json_schema_extra=_ui("服务地址", 10, ui_hidden=True),
    )
    ai_server_port: int = Field(
        default=9099,
        description=field_help(
            "点歌/唱歌服务监听的端口",
            "由 AI 配置 · 媒体服务统一管理；此处仅作兼容回退",
        ),
        json_schema_extra=_ui("服务地址", 20, ui_hidden=True),
    )
    sing_enable: bool = Field(
        default=False,
        description=field_help(
            "是否启用唱歌与播放相关命令",
            "开启前请确认后端服务已部署且地址正确",
        ),
        json_schema_extra=_ui("唱歌", 10),
    )
    sing_endpoint: str = Field(
        default="/api/sing",
        description=field_help(
            "提交合成任务的接口路径",
            "以 / 开头的路径，会拼在「主机:端口」后面",
            "legacy 模式使用；media_task 模式改走 /api/media/tasks",
        ),
        json_schema_extra=_ui("服务地址", 30, ui_hidden=True),
    )
    sing_runtime_mode: str = Field(
        default="legacy",
        description=field_help(
            "唱歌任务提交模式",
            "legacy 直连 /api/sing；media_task 走 AI 仓统一媒体任务 API",
        ),
        json_schema_extra=_ui("唱歌", 20),
    )
    play_endpoint: str = Field(
        default="/api/play",
        description=field_help(
            "触发播放任务的接口路径",
            "将以 POST /{request_id} 形式调用，并在 body 中传 speaker",
            "以 / 开头；留空或错误会导致播放失败",
        ),
        json_schema_extra=_ui("服务地址", 40, ui_hidden=True),
    )
    request_endpoint: str = Field(
        default="/api/request",
        description=field_help(
            "唱歌排队请求的接口路径",
            "通用配置页「服务网关」主要使用此项做连通检测",
        ),
        json_schema_extra=_ui("服务地址", 50, ui_hidden=True),
    )
    sing_length: int = Field(
        default=120, description="单次合成音频的默认最大时长（秒），具体以后端为准。", json_schema_extra=_ui("唱歌", 30)
    )
    sing_speakers: dict[str, str] = Field(
        default_factory=lambda: {
            "帕拉斯": "pallas",
            "牛牛": "pallas",
        },
        description=field_help(
            "命令名前缀 → 音色 id",
            "键是群里命令前缀（如「一歌」），会匹配「一歌唱歌 / 一歌点歌」等；值是媒体服务里的音色目录名",
        ),
        json_schema_extra=_ui("音频映射", 40),
    )
    sing_rule_debug: bool = Field(
        default=False,
        description=field_help(
            "是否在日志中输出每条消息的 rule 匹配跳过原因",
            "仅排障时开启；群消息量大时 INFO 级刷屏会拖慢 worker",
        ),
        json_schema_extra=_ui("排障", 10),
    )


def on_sing_config_reload(cfg: Config) -> None:
    sync_sing_ingress_command_prefixes(cfg.sing_speakers)
    try:
        from packages.help.plugin_availability import (
            invalidate_plugin_help_availability_cache,
        )

        invalidate_plugin_help_availability_cache()
    except Exception:
        pass


_FIELD_TO_ENV = {
    "ai_server_host": "AI_SERVER_HOST",
    "ai_server_port": "AI_SERVER_PORT",
}

plugin_webui = install_hot_reload_config(
    Config,
    config_module=__name__,
    on_reload=on_sing_config_reload,
    field_to_env=_FIELD_TO_ENV,
)
get_sing_config = plugin_webui.get
reload_sing_config = plugin_webui.reload
clear_sing_config_cache = plugin_webui.clear_cache


def sing_server_url(cfg: Config | None = None) -> str:
    c = cfg or get_sing_config()
    return resolve_ai_server_url(
        fallback_host=str(c.ai_server_host or "127.0.0.1"),
        fallback_port=int(c.ai_server_port or 9099),
    )


def sing_runtime_mode(cfg: Config | None = None) -> str:
    c = cfg or get_sing_config()
    raw = (c.sing_runtime_mode or "legacy").strip().lower()
    return "media_task" if raw == "media_task" else "legacy"
