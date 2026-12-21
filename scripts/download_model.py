#!/usr/bin/env python3
"""
跨平台下载极速离线语音模型 SenseVoice-Small (int8)
支持 HuggingFace 国内镜像 (hf-mirror.com)、HuggingFace 官方源与 GitHub Releases 自动回退。
"""

from __future__ import annotations

import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

MODEL_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
TARGET_DIR = Path.home() / ".gemini" / "screen-annotator" / "models" / MODEL_NAME

HF_MIRRORS = [
    f"https://hf-mirror.com/csukuangfj/{MODEL_NAME}/resolve/main",
    f"https://huggingface.co/csukuangfj/{MODEL_NAME}/resolve/main",
]
GITHUB_TAR_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL_NAME}.tar.bz2"
)


def _make_openers() -> list[tuple[str, urllib.request.OpenerDirector]]:
    # 先尝试系统环境代理（若有），若因缺少 socks 支持或代理异常则自动回退直连
    return [
        ("direct", urllib.request.build_opener(urllib.request.ProxyHandler({}))),
        ("system", urllib.request.build_opener()),
    ]


def download_file(url: str, dest: Path, min_bytes: int) -> bool:
    part = dest.with_suffix(dest.suffix + ".part")
    for mode_name, opener in _make_openers():
        try:
            print(f"[download] 尝试 ({mode_name}): {url}", flush=True)
            req = urllib.request.Request(url, headers={"User-Agent": "antigravity-screen-annotator/1.0"})
            with opener.open(req, timeout=45) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                last_pct = -1
                with open(part, "wb") as fp:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        fp.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = int(downloaded * 100 / total)
                            if pct >= last_pct + 5 or pct == 100:
                                last_pct = pct
                                mb_done = downloaded / (1024 * 1024)
                                mb_tot = total / (1024 * 1024)
                                print(f"  进度: {pct:3d}% ({mb_done:.1f} / {mb_tot:.1f} MB)", flush=True)
            if part.exists() and part.stat().st_size >= min_bytes:
                part.replace(dest)
                return True
            part.unlink(missing_ok=True)
        except Exception as exc:
            print(f"  下载失败 ({mode_name}): {exc}", flush=True)
            part.unlink(missing_ok=True)
    return False


def ensure_sensevoice_model() -> bool:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    model_file = TARGET_DIR / "model.int8.onnx"
    tokens_file = TARGET_DIR / "tokens.txt"
    if model_file.exists() and model_file.stat().st_size > 100 * 1024 * 1024 and tokens_file.exists() and tokens_file.stat().st_size > 10 * 1024:
        print(f"✅ SenseVoice-Small (int8) 模型已就绪：{TARGET_DIR}", flush=True)
        return True

    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    print(f"📦 开始准备离线语音模型 SenseVoice-Small (int8) -> {TARGET_DIR}", flush=True)

    # 1. 优先尝试镜像与官方单文件下载（无需解压，国内极快）
    for base in HF_MIRRORS:
        ok_tok = tokens_file.exists() and tokens_file.stat().st_size > 10 * 1024
        if not ok_tok:
            ok_tok = download_file(f"{base}/tokens.txt", tokens_file, min_bytes=10 * 1024)
        if not ok_tok:
            continue
        ok_mod = model_file.exists() and model_file.stat().st_size > 100 * 1024 * 1024
        if not ok_mod:
            ok_mod = download_file(f"{base}/model.int8.onnx", model_file, min_bytes=100 * 1024 * 1024)
        if ok_tok and ok_mod:
            print(f"✅ 模型下载校验通过：{TARGET_DIR}", flush=True)
            return True

    # 2. 回退到 GitHub Releases 压缩包
    tar_path = TARGET_DIR.parent / f"{MODEL_NAME}.tar.bz2"
    if download_file(GITHUB_TAR_URL, tar_path, min_bytes=100 * 1024 * 1024):
        print("📂 正在解压模型压缩包…", flush=True)
        try:
            with tarfile.open(tar_path, "r:bz2") as tf:
                tf.extractall(path=TARGET_DIR.parent)
        finally:
            tar_path.unlink(missing_ok=True)
        if model_file.exists() and tokens_file.exists():
            print(f"✅ 模型解压校验通过：{TARGET_DIR}", flush=True)
            return True

    shutil.rmtree(TARGET_DIR, ignore_errors=True)
    print("❌ 模型自动下载失败，请检查网络连接后重试运行 scripts/download_model.py。", file=sys.stderr)
    return False


if __name__ == "__main__":
    sys.exit(0 if ensure_sensevoice_model() else 1)
