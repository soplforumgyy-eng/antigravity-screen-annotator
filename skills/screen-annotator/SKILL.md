---
name: screen-annotator
description: 跨平台（macOS Intel/Apple Silicon & Windows 10/11）屏幕批注与极速离线语音讲解小浮窗插件：支持原生桌面悬浮胶囊、全屏透明画笔/箭头标注、截后自动录音、SenseVoice 本地离线秒级转写与 Antigravity 直连对话。当用户说“打开屏幕批注”、“启动批注工具”、“启动悬浮窗”、“截一张图我来标注”、“读取刚才的批注/需求包”时使用此技能。
---

# 屏幕批注助手（screen-annotator）

本技能提供跨平台（macOS Intel / Apple Silicon 与 Windows 10 / 11）的原生轻量全局悬浮窗、全屏屏幕直接画箭头/圈画、截后自动录音 + VAD 停顿自动发送、纯本地离线 **SenseVoice-Small (int8)** 极速转写，以及 Antigravity 直连侧栏分组（`screen-annotator-hud`）回复能力。

## 关键路径

- **插件根目录**：
  - macOS：`~/.gemini/config/plugins/screen-annotator/`
  - Windows：`%USERPROFILE%\.gemini\config\plugins\screen-annotator\`
- **后端服务**：`<插件根目录>/app/server.py`
- **独立 Python 虚拟环境**（由安装脚本创建，启动时优先使用）：
  - macOS：`~/.gemini/screen-annotator/.venv/bin/python`
  - Windows：`%USERPROFILE%\.gemini\screen-annotator\.venv\Scripts\python.exe`
- **运行数据与需求包目录**：`~/.gemini/screen-annotator/`（Windows 为 `%USERPROFILE%\.gemini\screen-annotator\`）
  - `latest/README.md`：最近一次截图路径与语音/文字讲解
  - `latest/notes.json`：结构化标记与图片清单
  - `latest/shot_1.png`, `annotated.png`：截图与圈画导出图
  - `chat_history.md`：小浮窗多轮连续对话记录

## 工作流

### 1. 启动全局悬浮窗服务（默认静默不跳浏览器）

当用户要使用桌面小浮窗截屏、画箭头或语音提需求时，以后台守护进程方式启动 `server.py`（从 Antigravity 内启动可自动继承本地直连环境变量，使回复直接弹回小浮窗并归类到左侧栏 `screen-annotator-hud` 分组）：

- **macOS**：
  ```bash
  if [ -x ~/.gemini/screen-annotator/.venv/bin/python ]; then
    ~/.gemini/screen-annotator/.venv/bin/python ~/.gemini/config/plugins/screen-annotator/app/server.py
  else
    python3 ~/.gemini/config/plugins/screen-annotator/app/server.py
  fi
  ```
- **Windows (PowerShell)**：
  ```powershell
  $venvPy = "$env:USERPROFILE\.gemini\screen-annotator\.venv\Scripts\python.exe"
  $srv = "$env:USERPROFILE\.gemini\config\plugins\screen-annotator\app\server.py"
  if (Test-Path $venvPy) { & $venvPy $srv } else { python $srv }
  ```

运行注意事项：
- 调用 `run_command` 时设置 `IsDaemon: true`，`WaitMsBeforeAsync: 4000`。
- 若沙箱阻断本地端口监听、桌面 GUI 悬浮窗启动或 Antigravity 直连通信，使用 `BypassSandbox: true` 运行。
- 若用户明确希望打开完整网页版批注工作台，追加 `--open` 参数或访问 `http://127.0.0.1:18765`。

### 2. 读取用户保存的批注需求包

当用户说“读取刚才的批注”或直接从悬浮窗/工作台发起提问时：

1. 使用 `read_file` 读取 `~/.gemini/screen-annotator/latest/README.md`（或提示词里给出的 `sessions/<ts>/shot_*.png` 路径）。
2. 对其中列出的所有截图路径逐张调用 `read_file` 查看画面与红色箭头/画笔/编号标记。
3. 结合用户的口述转写或文字需求，给出简洁清晰的简体中文回复。
