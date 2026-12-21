#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/soplforumgyy-eng/antigravity-screen-annotator.git}"
PLUGIN_DIR="$HOME/.gemini/config/plugins/screen-annotator"
DATA_DIR="$HOME/.gemini/screen-annotator"
VENV_DIR="$DATA_DIR/.venv"
BIN_DIR="$DATA_DIR/bin"

echo "=== Antigravity 屏幕批注助手 (macOS 一键安装) ==="

# 1. 同步插件源码到 Antigravity 插件目录
mkdir -p "$HOME/.gemini/config/plugins" "$DATA_DIR" "$BIN_DIR"

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fi

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/plugin.json" ] && [ -f "$SCRIPT_DIR/app/server.py" ]; then
  if [ "$SCRIPT_DIR" != "$PLUGIN_DIR" ]; then
    echo "📦 从本地仓库复制插件到 $PLUGIN_DIR ..."
    rm -rf "$PLUGIN_DIR"
    mkdir -p "$PLUGIN_DIR"
    cp -R "$SCRIPT_DIR/plugin.json" "$SCRIPT_DIR/README.md" "$SCRIPT_DIR/LICENSE" \
          "$SCRIPT_DIR/requirements.txt" "$SCRIPT_DIR/requirements-windows.txt" \
          "$SCRIPT_DIR/assets" "$SCRIPT_DIR/skills" "$SCRIPT_DIR/app" "$SCRIPT_DIR/scripts" \
          "$PLUGIN_DIR/"
  else
    echo "📦 插件已位于 $PLUGIN_DIR"
  fi
else
  if [ -d "$PLUGIN_DIR/.git" ]; then
    echo "🔄 更新已有插件仓库 $PLUGIN_DIR ..."
    git -C "$PLUGIN_DIR" pull --ff-only || true
  else
    echo "📥 克隆插件仓库到 $PLUGIN_DIR ..."
    rm -rf "$PLUGIN_DIR"
    git clone --depth 1 "$REPO_URL" "$PLUGIN_DIR"
  fi
fi

# 2. 检查 Python 3
PYTHON_BIN="$(command -v python3 || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "❌ 未检测到 python3，请先安装 Python 3.9+（如 brew install python）。"
  exit 1
fi
echo "🐍 使用 Python: $($PYTHON_BIN --version)"

# 3. 创建独立虚拟环境并安装核心依赖
if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "🔧 创建独立虚拟环境 $VENV_DIR ..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

echo "📦 安装离线语音推理依赖 (sherpa-onnx, numpy)..."
"$VENV_DIR/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
if ! env -u ALL_PROXY -u all_proxy "$VENV_DIR/bin/pip" install -r "$PLUGIN_DIR/requirements.txt"; then
  echo "🌐 切换国内 PyPI 镜像重试安装..."
  env -u ALL_PROXY -u all_proxy "$VENV_DIR/bin/pip" install -i https://pypi.tuna.tsinghua.edu.cn/simple -r "$PLUGIN_DIR/requirements.txt"
fi

# 若未装 ffmpeg，自动装 sounddevice 作为无依赖录音备选
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ℹ️ 未检测到 ffmpeg，自动安装 sounddevice 作为麦克风录音引擎（也可稍后 brew install ffmpeg）..."
  env -u ALL_PROXY -u all_proxy "$VENV_DIR/bin/pip" install sounddevice || true
fi

# 4. 下载极速离线语音模型 SenseVoice-Small (int8)
echo "🎙 准备 SenseVoice-Small (int8) 离线模型..."
"$VENV_DIR/bin/python" "$PLUGIN_DIR/scripts/download_model.py"

# 5. 编译 macOS 原生 Swift 全局悬浮窗
SWIFT_SRC="$PLUGIN_DIR/app/macos/floating_hud.swift"
if command -v swiftc >/dev/null 2>&1 && [ -f "$SWIFT_SRC" ]; then
  echo "⚡ 编译 macOS 原生悬浮窗与全屏透明画板..."
  swiftc -O -framework Cocoa -framework WebKit "$SWIFT_SRC" -o "$BIN_DIR/floating_hud"
  chmod +x "$BIN_DIR/floating_hud"
else
  echo "⚠️ 未检测到 swiftc（Xcode Command Line Tools），首次运行前请执行：xcode-select --install"
fi

echo ""
echo "✅ 安装完成！"
echo "👉 下一步："
echo "   1. 在 Antigravity 中直接说：「打开屏幕批注」或「启动悬浮窗」"
echo "   2. 首次截图/录音时，请在 macOS 系统设置里允许『屏幕录制』与『麦克风』权限"
echo "   3. 如需手动测试运行：$VENV_DIR/bin/python $PLUGIN_DIR/app/server.py"
