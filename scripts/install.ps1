$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoOwner = "soplforumgyy-eng"
$RepoName = "antigravity-screen-annotator"
$RepoUrl = "https://github.com/$RepoOwner/$RepoName.git"
$ZipUrl = "https://github.com/$RepoOwner/$RepoName/archive/refs/heads/main.zip"

$PluginRoot = Join-Path $env:USERPROFILE ".gemini\config\plugins"
$PluginDir = Join-Path $PluginRoot "screen-annotator"
$DataDir = Join-Path $env:USERPROFILE ".gemini\screen-annotator"
$VenvDir = Join-Path $DataDir ".venv"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

Write-Host "=== Antigravity 屏幕批注助手 (Windows 10/11 一键安装) ===" -ForegroundColor Cyan

New-Item -ItemType Directory -Force -Path $PluginRoot | Out-Null
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

# 1. 检测本地运行还是远程执行，并将插件安装到 Antigravity 插件目录
$LocalRepo = ""
if ($PSScriptRoot) {
    $Candidate = Split-Path -Parent $PSScriptRoot
    if ((Test-Path (Join-Path $Candidate "plugin.json")) -and (Test-Path (Join-Path $Candidate "app\server.py"))) {
        $LocalRepo = $Candidate
    }
}

if ($LocalRepo -and ($LocalRepo -ne $PluginDir)) {
    Write-Host "📦 从本地目录复制插件到 $PluginDir ..." -ForegroundColor Yellow
    if (Test-Path $PluginDir) { Remove-Item -Recurse -Force $PluginDir }
    New-Item -ItemType Directory -Force -Path $PluginDir | Out-Null
    foreach ($item in @("plugin.json", "README.md", "LICENSE", "requirements.txt", "requirements-windows.txt", "assets", "skills", "app", "scripts")) {
        $src = Join-Path $LocalRepo $item
        if (Test-Path $src) { Copy-Item -Recurse -Force $src (Join-Path $PluginDir $item) }
    }
} elseif (-not $LocalRepo) {
    $GitCmd = Get-Command git -ErrorAction SilentlyContinue
    if ($GitCmd) {
        if (Test-Path (Join-Path $PluginDir ".git")) {
            Write-Host "🔄 更新已有插件仓库 $PluginDir ..." -ForegroundColor Yellow
            git -C $PluginDir pull --ff-only
        } else {
            Write-Host "📥 克隆插件仓库到 $PluginDir ..." -ForegroundColor Yellow
            if (Test-Path $PluginDir) { Remove-Item -Recurse -Force $PluginDir }
            git clone --depth 1 $RepoUrl $PluginDir
        }
    } else {
        Write-Host "📥 未检测到 git，改为直接下载源码压缩包..." -ForegroundColor Yellow
        $TmpZip = Join-Path $env:TEMP "antigravity-screen-annotator.zip"
        $TmpExtract = Join-Path $env:TEMP "antigravity-screen-annotator-extract"
        Invoke-WebRequest -Uri $ZipUrl -OutFile $TmpZip -UseBasicParsing
        if (Test-Path $TmpExtract) { Remove-Item -Recurse -Force $TmpExtract }
        Expand-Archive -Path $TmpZip -DestinationPath $TmpExtract -Force
        $Unpacked = Join-Path $TmpExtract "$RepoName-main"
        if (Test-Path $PluginDir) { Remove-Item -Recurse -Force $PluginDir }
        Move-Item -Path $Unpacked -Destination $PluginDir
        Remove-Item -Force $TmpZip -ErrorAction SilentlyContinue
        Remove-Item -Recurse -Force $TmpExtract -ErrorAction SilentlyContinue
    }
}

# 2. 查找 Python 3.9+
$PyCmd = $null
$PyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    try {
        & py -3 --version | Out-Null
        $PyCmd = "py"
        $PyArgs = @("-3")
    } catch {}
}
if (-not $PyCmd -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $PyCmd = "python"
}
if (-not $PyCmd) {
    Write-Host "❌ 未检测到 Python 3，请先从 https://www.python.org/downloads/ 或 Microsoft Store 安装 Python 3.10+（勾选 Add Python to PATH）。" -ForegroundColor Red
    exit 1
}
$PyVer = & $PyCmd @PyArgs --version
Write-Host "🐍 使用 Python: $PyVer" -ForegroundColor Green

# 3. 创建独立虚拟环境并安装核心 + Windows 悬浮窗依赖（无需 ffmpeg / 无需编译）
if (-not (Test-Path $VenvPy)) {
    Write-Host "🔧 创建独立虚拟环境 $VenvDir ..." -ForegroundColor Yellow
    & $PyCmd @PyArgs -m venv $VenvDir
}

Write-Host "📦 安装运行依赖（sherpa-onnx, pywebview, mss, Pillow, sounddevice, pystray）..." -ForegroundColor Yellow
$ReqCore = Join-Path $PluginDir "requirements.txt"
$ReqWin = Join-Path $PluginDir "requirements-windows.txt"

try {
    & $VenvPip install --upgrade pip | Out-Null
} catch {}

& $VenvPip install -r $ReqCore -r $ReqWin
if ($LASTEXITCODE -ne 0) {
    Write-Host "🌐 切换清华 PyPI 镜像重试安装..." -ForegroundColor Yellow
    & $VenvPip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r $ReqCore -r $ReqWin
    if ($LASTEXITCODE -ne 0) {
        Write-Host "❌ 依赖安装失败，请检查网络连接或 Python 版本（建议 Python 3.10~3.12）。" -ForegroundColor Red
        exit 1
    }
}

# 4. 下载极速离线语音模型 SenseVoice-Small (int8)
Write-Host "🎙 准备离线语音模型 SenseVoice-Small (int8)..." -ForegroundColor Yellow
$DlScript = Join-Path $PluginDir "scripts\download_model.py"
& $VenvPy $DlScript
if ($LASTEXITCODE -ne 0) {
    Write-Host "⚠️ 模型下载未完成，稍后可重试：& `"$VenvPy`" `"$DlScript`"" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "✅ 安装完成！" -ForegroundColor Green
Write-Host "👉 下一步：" -ForegroundColor Cyan
Write-Host "   1. 打开 Antigravity（如正在运行，首次安装后建议重启一次以加载新插件），直接说：「打开屏幕批注」或「启动悬浮窗」"
Write-Host "   2. 桌面右上角会弹出极简悬浮胶囊，截屏/画箭头后直接开口说话，说完停顿 1.5 秒自动发给 Antigravity"
Write-Host "   3. 手动试运行命令：& `"$VenvPy`" `"$PluginDir\app\server.py`""
