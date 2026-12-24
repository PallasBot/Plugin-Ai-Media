<p align="center">
  <img src="./assets/brand-avatar.png" width="220" height="220" alt="牛牛唱歌">
</p>

<h1 align="center">牛牛唱歌 / 牛牛说 pallas-plugin-ai-media</h1>

<p align="center">提供牛牛唱歌与文字转语音（TTS），依赖 Pallas-Bot-AI 媒体服务。</p>

<p align="center">
  <img alt="官方插件" src="https://img.shields.io/badge/%E5%AE%98%E6%96%B9%E6%8F%92%E4%BB%B6-FE7D37">
  <img alt="控制台插件商店" src="https://img.shields.io/badge/%E6%8E%A7%E5%88%B6%E5%8F%B0-%E6%8F%92%E4%BB%B6%E5%95%86%E5%BA%97-4EA94B">
  <img alt="安装命令" src="https://img.shields.io/badge/uv%20run%20pallas%20ext%20install%20pallas--plugin--ai--media-586069">
  <img alt="PyPI 版本" src="https://img.shields.io/pypi/v/pallas-plugin-ai-media?label=%E7%89%88%E6%9C%AC&color=2563EB">
</p>

## 安装方式

最低支持 [Pallas-Bot v4.5.0](https://github.com/PallasBot/Pallas-Bot/releases/tag/v4.5.0)（`d9b0e687`），并需部署 [Pallas-Bot-AI](https://github.com/PallasBot/Pallas-Bot-AI)。控制台展示歌名、歌手和任务来源需要媒体任务台账，预计随 Bot v4.6.0 和配套 WebUI 提供。完整提交号见 [兼容性清单](release-manifest.json)。

推荐直接在控制台插件商店安装，或在本体项目中执行：

```bash
uv run pallas ext install pallas-plugin-ai-media
```

也可单独安装本包：

```bash
uv pip install pallas-plugin-ai-media
```

> 酒后对话由本体 `llm_chat` 承接（纯文字）。语音请用本包「牛牛说」。

## 怎么使用

### 牛牛唱歌（sing）

AI 翻唱、随机播放、续唱、点歌与查歌名；依赖 AI 仓与本体 `callback` 回传音频。

| 口令 / 触发 | 场景 | 说明 |
| --- | --- | --- |
| `牛牛唱歌 歌曲名 [key=±N]` | 群内 | AI 翻唱，音调为 -12 到 12 的整数，默认 0 |
| `牛牛唱歌` | 群内 | 不加歌名或音调，按音色随机播放 |
| `牛牛继续唱` / `牛牛接着唱` | 群内 | 续唱上一首 |
| `牛牛点歌 歌曲名` | 群内 | 网易云原曲 |
| `牛牛什么歌` / `牛牛哪首歌` / `牛牛啥歌` | 群内 | 查询本群记录的歌名与歌手 |
| `网易云登录` / `网易云登出` | 私聊 | 超管维护 Cookie |

| 命令 ID | 默认等级 |
| --- | --- |
| `sing.sing` | 所有人（指定歌名与续唱） |
| `sing.play` | 所有人（随机播放） |
| `sing.request_song` | 所有人（点歌） |
| `sing.song_title` | 所有人（查歌名） |
| `sing.ncm_login` | 仅超管 |
| `sing.ncm_logout` | 仅超管 |

撤回唱歌、续唱、随机播放或点歌命令可取消尚未开始投递的任务，已开始投递的音频不会因此撤回。

### 牛牛说（tts）

| 口令 / 触发 | 场景 | 说明 |
| --- | --- | --- |
| `牛牛说 你好呀` | 群内 | 文字转语音；命令后须有空格，多行仅取第一行；单次字数上限由 TTS 配置决定（默认 200 字） |

| 命令 ID | 默认等级 |
| --- | --- |
| `tts.speak` | 所有人 |

> 详细用法、限制条件和可用范围以帮助为主。

## 配置项

> 推荐在控制台 **AI 配置 · 媒体**：服务地址与 Bearer 在「媒体服务」连接里配置；网易云文本搜索和歌曲详情也需要该 Bearer，并须与 AI 侧 `PALLAS_AI_API_TOKEN` 一致；音色映射 / 启停等在「唱歌」「TTS」面板（与插件页同源）。

- 唱歌：[`src/pallas_plugin_sing/config.py`](src/pallas_plugin_sing/config.py)
- TTS：[`src/pallas_plugin_tts/config.py`](src/pallas_plugin_tts/config.py)

自备唱歌音色放到 AI 仓 `resource/sing/models/<音色名>/`。

## 排障

| 现象 | 处理 |
| --- | --- |
| 唱歌无语音 | 查 AI 服务、`/callback` 可达；**牛牛连通** 测唱歌网关 |
| 「牛牛说」无语音 | 确认已启用 TTS；媒体服务 Bearer 与 AI 侧 `PALLAS_AI_API_TOKEN` 一致；音色默认已配置 |
| 网易云文本点歌搜索 / 歌曲详情失败 | 在控制台「AI 配置 → 媒体 → 媒体服务 → 连接 → Bearer Token」确认已配置，且与 AI 侧 `PALLAS_AI_API_TOKEN` 一致；未配置时接口返回 HTTP 503 |

## 实现

- [`src/pallas_plugin_sing/`](src/pallas_plugin_sing/)
- [`src/pallas_plugin_tts/`](src/pallas_plugin_tts/)

## 相关链接

| 说明 | 链接 |
| --- | --- |
| 唱歌 | [文档站 · sing](https://PallasBot.github.io/Pallas-Bot-Docs/plugins/sing) |
| 智能对话 / 酒后 | [文档站 · llm_chat](https://PallasBot.github.io/Pallas-Bot-Docs/plugins/llm_chat) |
| Pallas-Bot-AI | [GitHub](https://github.com/PallasBot/Pallas-Bot-AI) |
