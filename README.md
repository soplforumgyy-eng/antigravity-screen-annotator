<div align="center">

# Antigravity Screen Annotator

### 指着屏幕说话，让 AI 当场看见并回答

**专为 Antigravity 打造的跨平台桌面小浮窗插件 · 截图 / 屏幕直接画箭头 + 本地极速离线语音提问**

[![Platform](https://img.shields.io/badge/Platform-macOS%20(Intel%20%26%20Apple%20Silicon)%20%7C%20Windows%2010%2F11-2563eb?style=flat-square)](#平台支持架构)
[![ASR](https://img.shields.io/badge/Offline%20ASR-SenseVoice--Small%20(%3C1s)-10b981?style=flat-square)](#为什么好用)
[![CI](https://github.com/soplforumgyy-eng/antigravity-screen-annotator/actions/workflows/ci.yml/badge.svg)](https://github.com/soplforumgyy-eng/antigravity-screen-annotator/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-6b7280?style=flat-square)](LICENSE)

</div>

---

## 这是什么？

平时用 AI 看网页、改界面、查报错，总要来回切换窗口：`截图 → 保存/复制 → 切回 AI 聊天框 → 粘贴 → 打一大段字解释“我说的是右上角那个按钮”`。

**Antigravity Screen Annotator** 把整套流程压缩成了一个动作——在桌面右上角常驻一颗极简小浮窗胶囊：

```text
  ① 框选截图 / 直接在屏幕上画箭头、红框
          ↓
  ② 松手瞬间自动开麦，直接张嘴说需求（纯本地转文字 < 1 秒）
          ↓
  ③ 说完停顿 1.5 秒自动发送，不用点任何按钮
          ↓
  ④ Antigravity 看完图，直接把 Markdown 回复弹回桌面小浮窗
```

**全程不切出当前网页、不手动粘贴、不配任何云端语音 API Key、不花一分钱语音接口费。**

---

## 适合用来做什么？

- **看文档 / 外文网页 / 论文**：框选一段看不懂的图表或外文，直接张嘴问「帮我通俗解释一下这个图」。
- **改网页 / 审设计稿 / 提需求**：点画笔直接在页面上画箭头和编号 ① ②，口述「把箭头指的这里改窄一点、颜色深一点」。
- **查代码 / 看报错**：圈出终端或网页里的报错，直接问「这个报错是什么原因，怎么修」。
- **跨应用随时追问**：小浮窗可随时展开为窄侧栏，支持多轮连续追问，历史会话自动收纳在 Antigravity 左侧栏的统一分组里，不把主侧栏弄乱。

---

## 为什么好用？

- **原生级轻巧小浮窗**：平时只是一颗 `210 × 44 px` 的深色圆角迷你胶囊，挂在屏幕角落完全不挡视线；点击即展开为窄侧栏多轮对话窗，支持代码与表格舒适阅读。
- **屏幕直接落笔标注**：点击画笔即铺开全屏画板，支持 **箭头 (`A`) / 画笔 (`P`) / 矩形 (`R`) / 圆形 (`O`) / 编号 (`M`)**，画完按 `Enter` 自动按标注区域向外智能扩充上下文高清截屏。
- **纯本地极速离线语音**：内置 `sherpa-onnx` + **SenseVoice-Small (int8)**，纯 CPU 运行，普通 Intel Mac 和 Windows 笔记本也能不到 1 秒出字，支持中英混说、自动加标点、小声说话自动增益，录音绝不上传云端。
- **macOS & Windows 全支持**：
  - **macOS（Intel & Apple Silicon）**：原生 Swift 磨砂悬浮窗 + 全屏透明覆盖画板。
  - **Windows 10 / 11**：原生 Edge WebView2 轻量悬浮窗 + 高 DPI 全屏画板 & 框选截屏 + 纯 Python 录音（**无需安装 ffmpeg、无需装 Git**）。

---

## 1 分钟快速安装

> [!TIP]
> **最省事的方法：直接交给你的 Antigravity 帮你装！**
> 把本仓库链接发给你的 Antigravity，说一句：
> **「帮我按这个仓库的 README 安装并配置 `screen-annotator` 插件，装好后打开桌面小浮窗。」**

如果想自己手动一行命令安装：

### Windows 10 / 11（PowerShell 一行搞定）

前提：电脑已安装 [Python 3.10~3.12](https://www.python.org/downloads/)（安装时勾选 *Add Python to PATH*）。

```powershell
irm https://raw.githubusercontent.com/soplforumgyy-eng/antigravity-screen-annotator/main/scripts/install.ps1 | iex
```

### macOS（Intel / Apple Silicon 一行搞定）

前提：已安装 Python 3.9+ 与 Xcode 命令行工具（`xcode-select --install`）；建议安装 `ffmpeg`（`brew install ffmpeg`，未装会自动回退 `sounddevice`）。

```bash
curl -fsSL https://raw.githubusercontent.com/soplforumgyy-eng/antigravity-screen-annotator/main/scripts/install.sh | bash
```

> 安装脚本会自动把插件装入 Antigravity 插件目录、创建独立 Python 虚拟环境（不污染系统环境），并优先从国内镜像下载约 228MB 的离线 SenseVoice 模型。

---

## 开始使用

1. 安装完成后打开 Antigravity（首次安装建议重启一次 Antigravity 刷新插件列表）。
2. 在 Antigravity 对话中说：**「打开屏幕批注」** 或 **「启动悬浮窗」**。
3. 桌面右上角出现迷你悬浮胶囊后：
   - **点截图图标**：框选屏幕区域 → 胶囊立刻亮起红底 `1图·请说话…` → 直接开口提问 → 说完停顿 1.5 秒自动发送并弹出回复。
   - **点画笔图标**：直接在当前页面画箭头 / 红框 / 编号 → 点 **「✓ 完成并提问」**（或按 `Enter`）→ 立刻自动录音提问。
   - **点麦克风图标**：不截图直接语音向 Antigravity 提问。
   - **点气泡图标**：展开窄侧栏查看多轮对话、复制 Markdown 回复或切换 **「截后录 / 自动发」** 开关。
   - **点 `···`**（或顶部菜单栏 `✦` / Windows 右下角托盘）：支持全屏截图、开启新对话、打开完整网页工作台（`http://127.0.0.1:18765`）或隐藏悬浮窗。

---

## 平台支持架构

| 平台 | 桌面悬浮窗与全屏画板 | 录音引擎 | 离线语音识别 |
| :--- | :--- | :--- | :--- |
| **macOS（Intel & Apple Silicon）** | 原生 Swift（AppKit + `NSVisualEffectView` 圆角磨砂 + WKWebView + 全屏透明画板） | `ffmpeg`（AVFoundation）或 `sounddevice` | `sherpa-onnx` SenseVoice-Small (int8) |
| **Windows 10 / 11** | 系统内置 Edge WebView2 (`pywebview`) + Win10/11 原生圆角 + 高 DPI 全屏画板与区域框选 + 系统托盘 | 纯 Python `sounddevice`（免 ffmpeg） | `sherpa-onnx` SenseVoice-Small (int8) |

---

## 仓库目录结构

```text
antigravity-screen-annotator/
├── plugin.json                        # Antigravity 插件元数据清单
├── README.md                          # 项目介绍与安装指南
├── LICENSE                            # MIT 开源协议
├── requirements.txt                   # 跨平台核心依赖 (sherpa-onnx, numpy)
├── requirements-windows.txt           # Windows 悬浮窗与免 ffmpeg 录音依赖
├── assets/logo.svg                    # 插件图标
├── skills/screen-annotator/SKILL.md   # Antigravity 跨平台技能路由说明
├── app/
│   ├── server.py                      # 跨平台本地服务（VAD 录音、SenseVoice 推理、Antigravity 直连）
│   ├── hud.html                       # 双端共享极简小浮窗 UI
│   ├── index.html                     # 双端共享完整网页批注工作台
│   ├── macos/
│   │   ├── floating_hud.swift         # macOS 原生磨砂胶囊与全屏透明画板
│   │   ├── macos_transcribe.swift     # macOS 原生语音备选组件
│   │   └── Info.plist
│   └── windows/
│       └── floating_hud_win.py        # Windows 原生级悬浮窗、全屏画板、区域框选与托盘
├── scripts/
│   ├── install.sh                     # macOS 一键安装脚本
│   ├── install.ps1                    # Windows PowerShell 一键安装脚本
│   └── download_model.py              # 跨平台离线语音模型自动下载器（支持国内镜像）
└── .github/workflows/ci.yml           # macOS + Windows 双平台自动校验工作流
```

---

## 常见问题

- **macOS 提示无法截屏或录不到声音？**
  请在 **系统设置 → 隐私与安全性** 中，为启动服务的宿主应用（Antigravity / 终端）打开 **屏幕录制** 和 **麦克风** 权限。
- **开了代理软件（Clash / v2ray 等）会影响连接吗？**
  不会。悬浮窗上传截图与后端调用 Antigravity 本地接口均强制绕过系统代理直连 `127.0.0.1`。
- **数据隐私安全吗？**
  所有截图、录音临时文件、多轮历史与离线语音模型全部存储在你本机的 `~/.gemini/screen-annotator/`（Windows 为 `%USERPROFILE%\.gemini\screen-annotator\`），不经过任何第三方语音或图床服务器。

---

## License

[MIT License](LICENSE)
