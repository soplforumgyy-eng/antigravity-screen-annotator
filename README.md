# Antigravity Screen Annotator（屏幕批注小浮窗助手）

一款为 **Antigravity** 打造的跨平台轻量桌面小浮窗插件，同时支持 **macOS（Intel x86_64 & Apple Silicon）** 与 **Windows 10 / 11**。

不用切窗口、不用手动复制粘贴、不用配置云端语音 API Key：在任意网页或软件上**框选截图**或**直接落笔画箭头/红框**，完成后**自动开麦录音**，说完自然停顿 1.5 秒，由纯本地离线 **SenseVoice-Small (int8)** 不到 1 秒转成中文并直发 Antigravity，回复以精美 Markdown 气泡直接弹回桌面小浮窗，并自动归入左侧栏统一分组（`screen-annotator-hud`）。

---

## 核心特性

- **极简常驻小浮窗（两态切换）**
  - **收起胶囊态（`210 × 44 px`）**：深色高对比圆角胶囊，置顶悬浮在屏幕右上角，支持跨应用、跨全屏拖拽，完全不遮挡主页面。
  - **展开窄侧栏态（`272 × 486 px`）**：完整支持多轮连续追问、缩略图预览与删减、代码/表格横向滚动 Markdown 渲染，一键 `← 返回` 缩回小胶囊。
- **全屏透明画板（所见即所得）**
  - 点击画笔图标，直接在当前网页或软件上画 **箭头（`A`）**、**画笔（`P`）**、**矩形框（`R`）**、**圆形（`O`）**、**编号圆标（`M`）**（`⌘Z / Ctrl+Z` 撤销，`Enter` 完成，`Esc` 取消）。
  - 点击 **「✓ 完成并提问」** 后，自动按标注包围盒智能向外扩充上下文边距，高清截取带标注的画面。
- **截后自动录音 + 说完自动发送**
  - 截完图或画完箭头后立即秒开物理麦克风录音（自动避开虚拟声卡 / 内录设备）。
  - 实时语音活动检测（VAD）：说完自然停顿约 `1.45s` 自动停录、离线转写并发送；取消自动录音时同步清理刚截下的图片。
- **纯本地极速离线语音转写（SenseVoice-Small int8）**
  - 基于 `sherpa-onnx`，纯 CPU 运行、无需 GPU、无需 API Key、不传音频上云；Intel Mac / 普通 Windows 笔记本单句转写均不到 1 秒，支持中英混说、自动标点与偏轻人声自动增益。
- **Antigravity 直连与侧栏统一归集**
  - 通过 Antigravity 本地 `ConversationService` 直连，回答直接弹入桌面小浮窗，同时自动将历史会话整理进左侧栏 `screen-annotator-hud` 分组，保持主侧栏清爽不凌乱。

---

## 平台支持架构

| 平台 | 桌面悬浮窗与全屏画板 | 录音引擎 | 离线语音识别 |
| :--- | :--- | :--- | :--- |
| **macOS（Intel & Apple Silicon）** | 原生 Swift（AppKit + `NSVisualEffectView` 圆角磨砂 + WKWebView + 全屏透明覆盖画板） | `ffmpeg`（AVFoundation）或 `sounddevice` 自动回退 | `sherpa-onnx` SenseVoice-Small (int8) |
| **Windows 10 / 11** | 轻量原生壳（系统自带 Edge WebView2 `pywebview` + Win10/11 真圆角 + 高 DPI 适配 + 独立进程全屏画板 & 区域框选 + 系统托盘） | 纯 Python `sounddevice`（**无需安装 ffmpeg**） | `sherpa-onnx` SenseVoice-Small (int8) |

---

## 快速安装（3 种方式任选其一）

### 方式一：让你的 Antigravity 全自动帮你装（最省事）

直接把本仓库链接发给你的 Antigravity，说一句：

> 「请帮我按这个仓库的 README 安装并配置 `screen-annotator` 插件，装好后启动桌面小浮窗。」

### 方式二：Windows 10 / 11 一行 PowerShell 安装

前提：已安装 [Python 3.10~3.12](https://www.python.org/downloads/)（安装时勾选 *Add Python to PATH*），**无需安装 Git、无需安装 ffmpeg、无需编译工具**。

打开 PowerShell 执行：

```powershell
irm https://raw.githubusercontent.com/soplforumgyy-eng/antigravity-screen-annotator/main/scripts/install.ps1 | iex
```

脚本会自动完成：
1. 下载插件到 `%USERPROFILE%\.gemini\config\plugins\screen-annotator`
2. 创建隔离虚拟环境 `%USERPROFILE%\.gemini\screen-annotator\.venv` 并安装全部依赖
3. 自动拉取 228MB 的离线 SenseVoice-Small 模型（优先国内加速镜像，失败自动回退官方源）

### 方式三：macOS（Intel / Apple Silicon）一行终端安装

前提：已安装 Python 3.9+ 与 Xcode Command Line Tools（`xcode-select --install`）；建议安装 `ffmpeg`（`brew install ffmpeg`，未装时会自动回退 `sounddevice`）。

打开终端执行：

```bash
curl -fsSL https://raw.githubusercontent.com/soplforumgyy-eng/antigravity-screen-annotator/main/scripts/install.sh | bash
```

---

## 开始使用

1. 安装完成后，打开 Antigravity（若首次安装时未自动刷新插件列表，重启一次 Antigravity 即可）。
2. 在 Antigravity 对话中说：**「打开屏幕批注」** 或 **「启动悬浮窗」**。
3. 桌面右上角会弹出极简小胶囊：
   - 点 **截图图标**：框选任意应用或网页区域 -> 立即自动亮红条「请说话…」-> 直接说出你的问题 -> 停顿 1.5 秒自动发给 Antigravity 并在小浮窗弹出回复！
   - 点 **画笔图标**：直接在当前屏幕上画箭头 / 画笔 / 红框 / 圆 / 编号 -> 点 **「✓ 完成并提问」**（或按 `Enter`）-> 立即自动开麦录音提问！
   - 点 **麦克风图标**：不截图直接语音提问。
   - 点 **对话气泡图标**：展开窄侧栏查看多轮对话、复制回复或开启新对话；底栏可随时勾选/取消 **「截后录」** 与 **「自动发」**。
   - 点 **`···`** 或顶部菜单栏/右下角托盘图标：支持全屏截图、打开完整网页工作台（`http://127.0.0.1:18765`）或隐藏/显示小浮窗。

---

## 仓库目录结构

```text
antigravity-screen-annotator/
├── plugin.json                        # Antigravity 插件元数据清单
├── README.md                          # 使用与安装文档
├── LICENSE                            # MIT 开源协议
├── requirements.txt                   # 跨平台核心依赖 (sherpa-onnx, numpy)
├── requirements-windows.txt           # Windows 悬浮窗与免 ffmpeg 录音依赖
├── assets/logo.svg                    # 插件矢量图标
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
│       └── floating_hud_win.py        # Windows 原生级悬浮窗、全屏透明画板、区域框选与托盘
├── scripts/
│   ├── install.sh                     # macOS 一键安装脚本
│   ├── install.ps1                    # Windows PowerShell 一键安装脚本
│   └── download_model.py              # 跨平台离线语音模型自动下载器
└── .github/workflows/ci.yml           # macOS + Windows 双平台自动校验工作流
```

---

## 权限与常见问题

- **macOS 首次使用提示无法截屏或没声音**
  请在 **系统设置 → 隐私与安全性** 中，为启动服务的宿主应用（Antigravity / 终端）开启 **屏幕录制** 与 **麦克风** 权限。
- **Windows 端开启了代理软件（Clash / v2ray 等）会影响连接吗？**
  不会。悬浮窗上传截图与后端连接 Antigravity 本地接口均已强制绕过系统代理直连 `127.0.0.1`。
- **想在不依赖 Antigravity 时单独试用小浮窗？**
  - macOS：`~/.gemini/screen-annotator/.venv/bin/python ~/.gemini/config/plugins/screen-annotator/app/server.py`
  - Windows：`& "$env:USERPROFILE\.gemini\screen-annotator\.venv\Scripts\python.exe" "$env:USERPROFILE\.gemini\config\plugins\screen-annotator\app\server.py"`
  （独立运行时同样支持截图、画板和离线语音转写，提问时会自动复制需求提示词到剪贴板。）

---

## 隐私与安全

- 所有截图、录音临时文件、历史记录与离线语音模型均保存在用户本机 `~/.gemini/screen-annotator/`（Windows 为 `%USERPROFILE%\.gemini\screen-annotator\`），不会上传到任何第三方服务器。
- 本项目采用 [MIT License](LICENSE) 开源。
