#!/usr/bin/env python3
"""
屏幕批注助手 (antigravity-screen-annotator) 跨平台本地轻量后端服务
适配 macOS (Intel x86_64 / Apple Silicon) 与 Windows 10/11。
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import mimetypes
import os
import platform
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PLUGIN_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent
DATA_ROOT = Path.home() / ".gemini" / "screen-annotator"
SESSIONS_DIR = DATA_ROOT / "sessions"
LATEST_DIR = DATA_ROOT / "latest"
CONFIG_FILE = DATA_ROOT / "config.json"
PID_FILE = DATA_ROOT / "server.pid"
HUD_PID_FILE = DATA_ROOT / "hud.pid"
CHAT_HISTORY_FILE = DATA_ROOT / "chat_history.json"
CHAT_HISTORY_MD = DATA_ROOT / "chat_history.md"
HUD_GROUP_ID = "screen-annotator-hud"

_CHAT_LOCK = threading.Lock()
_CHAT_MESSAGES: list[dict[str, Any]] = []
_RECORDED_CONV_IDS: set[str] = set()


BIN_DIR = DATA_ROOT / "bin"
MODELS_DIR = DATA_ROOT / "models"
SENSEVOICE_DIR = MODELS_DIR / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
MACOS_DIR = APP_DIR / "macos"
WINDOWS_DIR = APP_DIR / "windows"
MACOS_TRANSCRIBE_BIN = BIN_DIR / "macos_transcribe"
MACOS_TRANSCRIBE_SRC = (MACOS_DIR / "macos_transcribe.swift") if (MACOS_DIR / "macos_transcribe.swift").exists() else (APP_DIR / "macos_transcribe.swift")
FLOATING_HUD_BIN = BIN_DIR / "floating_hud"
FLOATING_HUD_SRC = (MACOS_DIR / "floating_hud.swift") if (MACOS_DIR / "floating_hud.swift").exists() else (APP_DIR / "floating_hud.swift")
INFO_PLIST_PATH = (MACOS_DIR / "Info.plist") if (MACOS_DIR / "Info.plist").exists() else (APP_DIR / "Info.plist")
WINDOWS_HUD_SCRIPT = WINDOWS_DIR / "floating_hud_win.py"

_INBOX_LOCK = threading.Lock()
_INBOX_SEQ = 0
_INBOX_ITEMS: list[dict[str, Any]] = []
_HUD_PROC: subprocess.Popen[Any] | None = None
_HUD_REC_LOCK = threading.Lock()
_HUD_REC_PROC: subprocess.Popen[Any] | None = None
_HUD_REC_SD: Any = None  # Windows / 跨平台 sounddevice 实时录音器实例
_HUD_REC_FILE: Path | None = None
_HUD_REC_DEVICE: str = ""
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_HUD_REC_STATE: dict[str, Any] = {
    "rec_id": "",
    "state": "idle",  # idle | listening | speaking | transcribing | done | error
    "started_at": 0.0,
    "device": "",
    "has_spoken": False,
    "auto_stop": True,
    "text": "",
    "stats": "",
    "error": "",
    "level": 0.0,
}
_SERVER_URL = ""

ANTIGRAVITY_LS_ADDRESS = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
ANTIGRAVITY_CSRF_TOKEN = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
ANTIGRAVITY_PROJECT_ID = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"


def ensure_dirs() -> None:
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    DATA_ROOT.mkdir(parents=True, exist_ok=True)


_FASTER_WHISPER_CACHE: dict[str, Any] = {}
_FASTER_WHISPER_LOCK = threading.Lock()
_FASTER_WHISPER_STATUS: dict[str, Any] = {"state": "idle", "model": "", "error": ""}

_SENSEVOICE_RECOGNIZER: Any = None
_SENSEVOICE_LOCK = threading.Lock()
_SENSEVOICE_STATUS: dict[str, Any] = {"state": "idle", "error": ""}


def detect_sensevoice() -> dict[str, Any]:
    model_file = SENSEVOICE_DIR / "model.int8.onnx"
    tokens_file = SENSEVOICE_DIR / "tokens.txt"
    try:
        import sherpa_onnx  # noqa: F401
        has_pkg = True
    except Exception:
        has_pkg = False
    ready_files = model_file.exists() and tokens_file.exists()
    return {
        "installed": has_pkg and ready_files,
        "has_package": has_pkg,
        "has_model": ready_files,
        "preload_state": _SENSEVOICE_STATUS.get("state", "idle"),
    }


def get_sensevoice_recognizer() -> Any:
    global _SENSEVOICE_RECOGNIZER
    with _SENSEVOICE_LOCK:
        if _SENSEVOICE_RECOGNIZER is None:
            _SENSEVOICE_STATUS["state"] = "loading"
            import sherpa_onnx
            model_file = SENSEVOICE_DIR / "model.int8.onnx"
            tokens_file = SENSEVOICE_DIR / "tokens.txt"
            threads = max(4, min(8, os.cpu_count() or 4))
            _SENSEVOICE_RECOGNIZER = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_file),
                tokens=str(tokens_file),
                num_threads=threads,
                use_itn=True,
                language="auto",
                debug=False,
            )
            _SENSEVOICE_STATUS["state"] = "ready"
        return _SENSEVOICE_RECOGNIZER


def preload_asr_bg() -> None:
    sv = detect_sensevoice()
    if sv["installed"]:
        try:
            sys.stderr.write("[screen-annotator] 后台预加载极速离线模型 SenseVoice-Small (int8)…\n")
            t0 = time.time()
            get_sensevoice_recognizer()
            sys.stderr.write(f"[screen-annotator] 离线语音模型 SenseVoice-Small 已就绪（加载 {time.time() - t0:.2f}s）！\n")
            return
        except Exception as exc:
            _SENSEVOICE_STATUS["state"] = "error"
            _SENSEVOICE_STATUS["error"] = str(exc)
            sys.stderr.write(f"[screen-annotator] SenseVoice 预加载失败，回退 faster-whisper：{exc}\n")
    preload_faster_whisper_bg()


def load_wav_float32_normalized(wav_path: Path) -> tuple[Any, int, float, float, str]:
    """读取 16-bit PCM WAV 为 float32，并对偏轻人声做安全峰值增益归一化。"""
    import math
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or 16000
        n_frames = wf.getnframes()
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(n_frames)

    duration = n_frames / float(rate)
    if sampwidth != 2 or not raw:
        return np.zeros(0, dtype=np.float32), rate, duration, 0.0, f"时长 {duration:.1f}s"

    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        pcm = pcm.reshape(-1, n_channels).mean(axis=1)

    peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
    db = 20.0 * math.log10(peak) if peak > 1e-6 else -96.0
    # 针对偏轻人声（如 -31 dB）自动做安全增益放大（最多 12 倍，目标峰值 0.65）
    gain_note = ""
    if 0.002 < peak < 0.35:
        gain = min(12.0, 0.65 / peak)
        pcm = np.clip(pcm * gain, -1.0, 1.0)
        gain_note = f"·已增益{gain:.1f}x"
    stats = f"时长 {duration:.1f}s，峰值 {db:.1f} dB{gain_note}"
    return pcm, rate, duration, peak, stats


def transcribe_with_sensevoice(audio_path: Path, language: str = "zh") -> dict[str, Any]:
    sv = detect_sensevoice()
    if not sv["installed"]:
        return {"ok": False, "error": "本机未就绪 SenseVoice-Small 模型"}

    ffmpeg_cmd = shutil.which("ffmpeg")
    input_path = audio_path
    wav_path = audio_path.with_suffix(".16k.wav")
    if audio_path.suffix.lower() != ".wav":
        if not ffmpeg_cmd:
            return {"ok": False, "error": "缺少 ffmpeg，无法转码音频"}
        conv = subprocess.run(
            [ffmpeg_cmd, "-y", "-i", str(audio_path), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if conv.returncode != 0 or not wav_path.exists():
            return {"ok": False, "error": f"音频转码失败：{conv.stderr.strip()[-200:]}"}
        input_path = wav_path

    try:
        ensure_dirs()
        shutil.copy2(input_path, DATA_ROOT / "last_recording.wav")
    except Exception:
        pass

    try:
        samples, sample_rate, duration, peak, audio_stats = load_wav_float32_normalized(input_path)
        sys.stderr.write(f"[screen-annotator] 收到语音：{input_path.name} ({audio_stats})\n")
        if duration > 0 and duration < 0.25:
            return {"ok": False, "error": f"录音时间太短（{audio_stats}），请至少说满 1 秒再点击停止。"}
        if duration > 0 and peak < 0.001:
            return {
                "ok": False,
                "error": f"麦克风完全没收到声音（{audio_stats}）。请确认选的是「MacBook Pro 麦克风」。",
                "stats": audio_stats,
            }

        recognizer = get_sensevoice_recognizer()
        t0 = time.time()
        stream = recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        recognizer.decode_stream(stream)
        text = (stream.result.text or "").strip()
        elapsed = time.time() - t0
        sys.stderr.write(f"[screen-annotator] 转写结果（SenseVoice, {elapsed:.2f}s）：{text!r}\n")
        if not text:
            return {"ok": False, "error": f"没有识别到有效文字（{audio_stats}）。", "stats": audio_stats}
        return {
            "ok": True,
            "text": text,
            "engine": "SenseVoice-Small (int8)",
            "stats": f"{audio_stats} · 耗时 {elapsed:.2f}s",
        }
    except Exception as exc:
        return {"ok": False, "error": f"SenseVoice 转写失败：{exc}"}
    finally:
        if wav_path.exists():
            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass


def transcribe_best_offline(audio_path: Path, language: str = "zh") -> dict[str, Any]:
    """优先使用极速离线的 SenseVoice-Small，不可用时自动回退 faster-whisper。"""
    if detect_sensevoice()["installed"]:
        res = transcribe_with_sensevoice(audio_path, language=language)
        if res.get("ok"):
            return res
    return transcribe_with_faster_whisper(audio_path, language=language)


def detect_faster_whisper() -> dict[str, Any]:
    try:
        import faster_whisper  # noqa: F401
        hub = Path.home() / ".cache" / "huggingface" / "hub"
        cached_models = []
        # 优先使用轻量高速模型（small/base 在 Intel Mac CPU 上比 medium 快 3~5 倍）
        for name in ("small", "base", "tiny", "medium", "large-v3"):
            if (hub / f"models--Systran--faster-whisper-{name}").exists():
                cached_models.append(name)
        return {
            "installed": True,
            "cached_models": cached_models,
            "default_model": cached_models[0] if cached_models else "small",
            "preload_state": _FASTER_WHISPER_STATUS.get("state", "idle"),
            "preload_model": _FASTER_WHISPER_STATUS.get("model", ""),
        }
    except Exception:
        return {"installed": False, "cached_models": [], "default_model": "", "preload_state": "unavailable"}


def get_faster_whisper_model(chosen: str, local_only: bool) -> Any:
    with _FASTER_WHISPER_LOCK:
        model = _FASTER_WHISPER_CACHE.get(chosen)
        if model is None:
            _FASTER_WHISPER_STATUS["state"] = "loading"
            _FASTER_WHISPER_STATUS["model"] = chosen
            from faster_whisper import WhisperModel
            threads = max(4, os.cpu_count() or 4)
            model = WhisperModel(
                chosen,
                device="cpu",
                compute_type="int8",
                cpu_threads=threads,
                local_files_only=local_only,
            )
            _FASTER_WHISPER_CACHE[chosen] = model
            _FASTER_WHISPER_STATUS["state"] = "ready"
            _FASTER_WHISPER_STATUS["model"] = chosen
        return model


def preload_faster_whisper_bg() -> None:
    fw = detect_faster_whisper()
    if not fw["installed"] or not fw["cached_models"]:
        return
    chosen = fw["default_model"]
    try:
        sys.stderr.write(f"[screen-annotator] 后台预加载离线语音模型 faster-whisper ({chosen})…\n")
        get_faster_whisper_model(chosen, local_only=True)
        sys.stderr.write(f"[screen-annotator] 离线语音模型 faster-whisper ({chosen}) 已就绪！\n")
    except Exception as exc:
        _FASTER_WHISPER_STATUS["state"] = "error"
        _FASTER_WHISPER_STATUS["error"] = str(exc)
        sys.stderr.write(f"[screen-annotator] 预加载失败：{exc}\n")


def analyze_wav_stats(wav_path: Path) -> tuple[float, float, str]:
    """返回 (duration_sec, peak_ratio 0..1, human_stats)。"""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            n_frames = wf.getnframes()
            rate = wf.getframerate() or 16000
            sampwidth = wf.getsampwidth()
            n_channels = wf.getnchannels()
            duration = n_frames / float(rate)
            raw = wf.readframes(n_frames)
        if sampwidth == 2 and raw:
            count = len(raw) // 2
            samples = struct.unpack(f"<{count}h", raw[: count * 2])
            peak = max((abs(s) for s in samples), default=0) / 32768.0
            import math
            db = 20.0 * math.log10(peak) if peak > 1e-6 else -96.0
            return duration, peak, f"时长 {duration:.1f}s，峰值 {db:.1f} dB"
        return duration, 0.0, f"时长 {duration:.1f}s ({n_channels}ch/{rate}Hz)"
    except Exception:
        return 0.0, 0.0, ""


def transcribe_with_faster_whisper(audio_path: Path, language: str = "zh", model_name: str = "") -> dict[str, Any]:
    fw_info = detect_faster_whisper()
    if not fw_info["installed"]:
        return {"ok": False, "error": "本机未安装 faster-whisper"}

    chosen = model_name or fw_info["default_model"] or "medium"
    ffmpeg_cmd = shutil.which("ffmpeg")
    input_path = audio_path
    wav_path = audio_path.with_suffix(".16k.wav")
    if audio_path.suffix.lower() != ".wav":
        if not ffmpeg_cmd:
            return {"ok": False, "error": "缺少 ffmpeg，无法转码音频"}
        conv = subprocess.run(
            [ffmpeg_cmd, "-y", "-i", str(audio_path), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if conv.returncode != 0 or not wav_path.exists():
            return {"ok": False, "error": f"音频转码失败：{conv.stderr.strip()[-200:]}"}
        input_path = wav_path

    # 保存一份最近录音便于诊断
    try:
        ensure_dirs()
        shutil.copy2(input_path, DATA_ROOT / "last_recording.wav")
    except Exception:
        pass

    duration, peak, audio_stats = analyze_wav_stats(input_path)
    sys.stderr.write(f"[screen-annotator] 收到语音：{input_path.name} ({input_path.stat().st_size} bytes, {audio_stats})\n")

    if duration > 0 and duration < 0.25:
        return {"ok": False, "error": f"录音时间太短（{audio_stats}），请至少说满 1 秒再点击停止。"}
    if duration > 0 and peak < 0.001:
        return {
            "ok": False,
            "error": f"麦克风完全没收到声音（{audio_stats}）。请确认点右上角「语音设置」选的是「MacBook Pro 麦克风」，且浏览器未被静音或拦截权限。",
            "stats": audio_stats,
        }

    try:
        local_only = chosen in fw_info["cached_models"]
        model = get_faster_whisper_model(chosen, local_only=local_only)

        lang = "zh" if language in ("zh", "zh-CN", "zh-Hans", "") else language
        t0 = time.time()
        segments, _info = model.transcribe(
            str(input_path),
            language=lang,
            vad_filter=False,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            without_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt="以下是普通话屏幕批注与软件需求讲解：",
        )
        text = "".join(seg.text for seg in segments).strip()
        elapsed = time.time() - t0
        sys.stderr.write(f"[screen-annotator] 转写结果（{chosen}, {elapsed:.2f}s）：{text!r}\n")
        if not text:
            hint = f"（{audio_stats}）" if audio_stats else ""
            return {
                "ok": False,
                "error": f"没有识别到有效文字{hint}。可以点旁边的试听播放条确认有没有录进人声。",
                "stats": audio_stats,
            }
        return {
            "ok": True,
            "text": text,
            "engine": f"faster-whisper ({chosen})",
            "stats": f"{audio_stats} · 耗时 {elapsed:.1f}s" if audio_stats else f"耗时 {elapsed:.1f}s",
        }
    except Exception as exc:
        return {"ok": False, "error": f"faster-whisper 本地转写失败：{exc}"}
    finally:
        if wav_path.exists():
            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass


def ensure_floating_hud() -> tuple[Path | None, str]:
    """确保 macOS 全局悬浮窗二进制已就绪。"""
    if platform.system() != "Darwin":
        return None, "仅 macOS 支持全局悬浮窗"
    if FLOATING_HUD_BIN.exists():
        return FLOATING_HUD_BIN, ""
    swiftc = shutil.which("swiftc")
    if not swiftc:
        return None, "未检测到 swiftc，无法编译全局悬浮窗"
    if not FLOATING_HUD_SRC.exists():
        return None, f"缺少源码文件：{FLOATING_HUD_SRC}"
    ensure_dirs()
    cmd = [swiftc, "-O", "-framework", "Cocoa", "-framework", "WebKit", str(FLOATING_HUD_SRC), "-o", str(FLOATING_HUD_BIN)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except Exception as exc:
        return None, f"编译全局悬浮窗失败：{exc}"
    if proc.returncode != 0 or not FLOATING_HUD_BIN.exists():
        return None, f"编译全局悬浮窗失败：{proc.stderr.strip()[:300]}"
    return FLOATING_HUD_BIN, ""


def stop_pid_file(pid_file: Path) -> None:
    if not pid_file.exists():
        return
    try:
        old_pid = int(pid_file.read_text(encoding="utf-8").strip())
        if old_pid != os.getpid():
            if platform.system() == "Windows":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    ["taskkill", "/PID", str(old_pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                    timeout=5,
                )
            else:
                os.kill(old_pid, signal.SIGTERM)
                for _ in range(15):
                    time.sleep(0.08)
                    try:
                        os.kill(old_pid, 0)
                    except OSError:
                        break
    except Exception:
        pass
    try:
        pid_file.unlink(missing_ok=True)
    except Exception:
        pass


def launch_floating_hud(server_url: str) -> tuple[bool, str]:
    global _HUD_PROC
    sys_name = platform.system()
    if sys_name == "Darwin":
        bin_path, err = ensure_floating_hud()
        if not bin_path:
            return False, err
        stop_pid_file(HUD_PID_FILE)
        try:
            proc = subprocess.Popen(
                [str(bin_path), server_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            _HUD_PROC = proc
            HUD_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
            return True, f"已启动 macOS 全局悬浮窗 (PID {proc.pid})"
        except Exception as exc:
            return False, f"启动 macOS 全局悬浮窗失败：{exc}"

    if sys_name == "Windows":
        if not WINDOWS_HUD_SCRIPT.exists():
            return False, f"缺少 Windows 悬浮窗脚本：{WINDOWS_HUD_SCRIPT}"
        stop_pid_file(HUD_PID_FILE)
        py_exe = Path(sys.executable)
        pyw_exe = py_exe.with_name("pythonw.exe")
        runner = str(pyw_exe) if pyw_exe.exists() else str(py_exe)
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
        try:
            proc = subprocess.Popen(
                [runner, str(WINDOWS_HUD_SCRIPT), server_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            _HUD_PROC = proc
            HUD_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
            return True, f"已启动 Windows 全局悬浮窗 (PID {proc.pid})"
        except Exception as exc:
            return False, f"启动 Windows 全局悬浮窗失败：{exc}"

    return False, f"当前系统 ({sys_name}) 暂仅支持网页工作台模式，请打开 {server_url}"


def _is_virtual_audio_device(name: str) -> bool:
    low = name.lower()
    return any(
        k in low
        for k in (
            "omi",
            "blackhole",
            "aggregate",
            "virtual",
            "soundflower",
            "loopback",
            "stereo mix",
            "立体声混音",
            "vb-audio",
            "cable output",
            "voicemeeter",
            "内录",
        )
    )


class _SoundDeviceRecorder:
    """跨平台（Windows 优先）实时 PCM WAV 录音器，持续增量落盘供 VAD 实时监测，无需安装 ffmpeg。"""

    def __init__(self, wav_path: Path, sample_rate: int = 16000) -> None:
        self.wav_path = wav_path
        self.sample_rate = sample_rate
        self.device_name = "默认麦克风"
        self._stream: Any = None
        self._fp: Any = None
        self._data_bytes = 0
        self._write_lock = threading.Lock()
        self._closed = False

    def start(self) -> str:
        import sounddevice as sd

        device_idx: int | None = None
        try:
            default_in = sd.default.device[0] if isinstance(sd.default.device, (tuple, list)) else sd.default.device
        except Exception:
            default_in = None

        devices = sd.query_devices()
        if isinstance(default_in, int) and 0 <= default_in < len(devices):
            d = devices[default_in]
            if d.get("max_input_channels", 0) > 0 and not _is_virtual_audio_device(str(d.get("name", ""))):
                device_idx = default_in
                self.device_name = str(d.get("name", "默认麦克风"))

        if device_idx is None:
            for idx, d in enumerate(devices):
                if d.get("max_input_channels", 0) > 0 and not _is_virtual_audio_device(str(d.get("name", ""))):
                    device_idx = idx
                    self.device_name = str(d.get("name", "默认麦克风"))
                    break

        if device_idx is None:
            for idx, d in enumerate(devices):
                if d.get("max_input_channels", 0) > 0:
                    device_idx = idx
                    self.device_name = str(d.get("name", "默认麦克风"))
                    break

        self._fp = open(self.wav_path, "wb")
        self._write_wav_header(0)
        self._fp.flush()

        def _callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            raw = bytes(indata)
            if not raw:
                return
            with self._write_lock:
                if self._closed or self._fp is None:
                    return
                try:
                    self._fp.write(raw)
                    self._fp.flush()
                    self._data_bytes += len(raw)
                except Exception:
                    pass

        self._stream = sd.RawInputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            device=device_idx,
            blocksize=800,  # 50ms 每块，与 VAD 实时节拍完美契合
            callback=_callback,
        )
        self._stream.start()
        return self.device_name

    def _write_wav_header(self, data_size: int) -> None:
        channels = 1
        sampwidth = 2
        byte_rate = self.sample_rate * channels * sampwidth
        block_align = channels * sampwidth
        riff_size = 36 + data_size
        header = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            riff_size,
            b"WAVE",
            b"fmt ",
            16,
            1,
            channels,
            self.sample_rate,
            byte_rate,
            block_align,
            sampwidth * 8,
            b"data",
            data_size,
        )
        self._fp.seek(0)
        self._fp.write(header)

    def is_running(self) -> bool:
        return not self._closed and self._stream is not None and bool(getattr(self._stream, "active", False))

    def stop(self) -> None:
        with self._write_lock:
            if self._closed:
                return
            self._closed = True
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:
            pass
        finally:
            self._stream = None
        with self._write_lock:
            if self._fp is not None:
                try:
                    self._write_wav_header(self._data_bytes)
                    self._fp.flush()
                    self._fp.close()
                except Exception:
                    pass
                self._fp = None

    def cancel(self) -> None:
        self.stop()
        try:
            self.wav_path.unlink(missing_ok=True)
        except Exception:
            pass


_CACHED_MIC_INFO: tuple[str, str] | None = None


def detect_avfoundation_mic(force_refresh: bool = False) -> tuple[str, str]:
    """探测 macOS 本机物理麦克风的 AVFoundation 索引和名称，首次探测后缓存以避免每次开录多花 400ms。"""
    global _CACHED_MIC_INFO
    if _CACHED_MIC_INFO is not None and not force_refresh:
        return _CACHED_MIC_INFO
    ffmpeg_cmd = shutil.which("ffmpeg")
    if not ffmpeg_cmd:
        return "0", "默认麦克风"
    try:
        proc = subprocess.run(
            [ffmpeg_cmd, "-f", "avfoundation", "-list_devices", "true", "-i", ""],
            capture_output=True,
            text=True,
            timeout=10,
        )
        lines = (proc.stderr or "").splitlines()
    except Exception:
        return "0", "默认麦克风"

    in_audio = False
    devices: list[tuple[str, str]] = []
    for line in lines:
        if "AVFoundation audio devices:" in line:
            in_audio = True
            continue
        if in_audio:
            if "Error opening input" in line:
                break
            if "] [" in line:
                part = line.split("] [", 1)[1]
                if "] " in part:
                    idx, name = part.split("] ", 1)
                    devices.append((idx.strip(), name.strip()))

    if not devices:
        return "0", "默认麦克风"

    def is_virtual(n: str) -> bool:
        low = n.lower()
        return any(k in low for k in ("omi", "blackhole", "aggregate", "virtual", "soundflower", "loopback", "内录"))

    chosen: tuple[str, str] | None = None
    for idx, name in devices:
        low = name.lower()
        if not is_virtual(name) and any(k in low for k in ("macbook", "built-in", "internal")):
            chosen = (idx, name)
            break
    if chosen is None:
        for idx, name in devices:
            if not is_virtual(name) and "“" not in name and "iphone" not in name.lower():
                chosen = (idx, name)
                break
    if chosen is None:
        for idx, name in devices:
            if not is_virtual(name):
                chosen = (idx, name)
                break
    _CACHED_MIC_INFO = chosen or devices[0]
    return _CACHED_MIC_INFO


def append_trailing_silence_wav(wav_path: Path, seconds: float = 0.4) -> None:
    """在 16kHz 16-bit 单声道 WAV 末尾追加静音尾垫，防止 Whisper 吞最后几个字。"""
    try:
        with wave.open(str(wav_path), "rb") as rf:
            params = rf.getparams()
            frames = rf.readframes(rf.getnframes())
        pad_frames = int(params.framerate * seconds)
        pad_bytes = b"\x00" * (pad_frames * params.nchannels * params.sampwidth)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setparams(params)
            wf.writeframes(frames + pad_bytes)
    except Exception:
        pass


def _finish_hud_rec_internal(rec_id: str, language: str = "zh", extra_tail_sec: float = 0.0) -> dict[str, Any]:
    """统一收尾停录并调用 SenseVoice 转写（供手动停止与 VAD 自动停止共用，幂等安全）。"""
    global _HUD_REC_PROC, _HUD_REC_SD, _HUD_REC_FILE
    with _HUD_REC_LOCK:
        if rec_id and _HUD_REC_STATE.get("rec_id") != rec_id:
            return {"ok": False, "error": "录音会话已变更"}
        if _HUD_REC_STATE.get("state") in ("transcribing", "done", "idle"):
            return {
                "ok": _HUD_REC_STATE.get("state") == "done",
                "text": _HUD_REC_STATE.get("text", ""),
                "stats": _HUD_REC_STATE.get("stats", ""),
                "error": _HUD_REC_STATE.get("error", ""),
                "state": _HUD_REC_STATE.get("state"),
            }
        proc = _HUD_REC_PROC
        sd_rec = _HUD_REC_SD
        wav_file = _HUD_REC_FILE
        device = _HUD_REC_DEVICE
        _HUD_REC_PROC = None
        _HUD_REC_SD = None
        _HUD_REC_FILE = None
        _HUD_REC_STATE["state"] = "transcribing"

    if (proc is None and sd_rec is None) or wav_file is None:
        with _HUD_REC_LOCK:
            _HUD_REC_STATE["state"] = "idle"
        return {"ok": False, "error": "当前未在录音"}

    if extra_tail_sec > 0:
        time.sleep(extra_tail_sec)

    if sd_rec is not None:
        try:
            sd_rec.stop()
        except Exception:
            pass
    elif proc is not None:
        try:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                proc.kill()

    if not wav_file.exists() or wav_file.stat().st_size < 1000:
        try:
            wav_file.unlink(missing_ok=True)
        except Exception:
            pass
        err_msg = f"未录到有效音频（设备：{device}）"
        with _HUD_REC_LOCK:
            if _HUD_REC_STATE.get("rec_id") == rec_id:
                _HUD_REC_STATE["state"] = "error"
                _HUD_REC_STATE["error"] = err_msg
        return {"ok": False, "error": err_msg}

    append_trailing_silence_wav(wav_file, seconds=0.25)
    try:
        res = transcribe_best_offline(wav_file, language=language)
        res["device"] = device
        with _HUD_REC_LOCK:
            if _HUD_REC_STATE.get("rec_id") == rec_id:
                if res.get("ok"):
                    _HUD_REC_STATE["state"] = "done"
                    _HUD_REC_STATE["text"] = res.get("text", "")
                    _HUD_REC_STATE["stats"] = res.get("stats", "")
                    _HUD_REC_STATE["error"] = ""
                else:
                    _HUD_REC_STATE["state"] = "error"
                    _HUD_REC_STATE["error"] = res.get("error", "未识别到语音")
        return res
    finally:
        try:
            wav_file.unlink(missing_ok=True)
        except Exception:
            pass


def _vad_monitor_thread(rec_id: str, wav_path: Path, language: str = "zh") -> None:
    """实时监测 WAV 增量帧能量：检测到用户开口后，自然停顿 1.5s 即自动停录并转写。"""
    import numpy as np

    read_offset = 44  # 跳过标准 WAV 头部
    baseline_rms: list[float] = []
    speech_hits = 0
    has_spoken = False
    silence_since: float | None = None
    started_at = time.time()

    # 稍等 ffmpeg 写完头和首批样本
    time.sleep(0.35)

    while True:
        with _HUD_REC_LOCK:
            if _HUD_REC_STATE.get("rec_id") != rec_id:
                return
            st = _HUD_REC_STATE.get("state")
            if st not in ("listening", "speaking"):
                return
            if not _HUD_REC_STATE.get("auto_stop", True):
                return

        now = time.time()
        elapsed = now - started_at

        # 最长连续录 60 秒自动收尾，避免误触长录
        if elapsed > 60.0:
            sys.stderr.write("[screen-annotator] VAD 达到 60s 上限，自动收尾转写\n")
            _finish_hud_rec_internal(rec_id, language=language, extra_tail_sec=0.0)
            return

        # 超过 12 秒一直没开口自动取消，避免忘了关麦一直在后台空录
        if not has_spoken and elapsed > 12.0:
            sys.stderr.write("[screen-annotator] 12s 内未检测到说话，自动停止空录\n")
            hud_rec_cancel(rec_id)
            with _HUD_REC_LOCK:
                if _HUD_REC_STATE.get("rec_id") == rec_id:
                    _HUD_REC_STATE["state"] = "error"
                    _HUD_REC_STATE["error"] = "12 秒内未检测到说话，已自动取消录音"
            return

        try:
            if wav_path.exists():
                fsize = wav_path.stat().st_size
                avail = fsize - read_offset
                # 至少有 1600 字节 (50ms @ 16kHz int16)
                if avail >= 1600:
                    to_read = (avail // 2) * 2
                    with open(wav_path, "rb") as f:
                        f.seek(read_offset)
                        chunk = f.read(to_read)
                    read_offset += len(chunk)
                    samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0

                    with _HUD_REC_LOCK:
                        if _HUD_REC_STATE.get("rec_id") == rec_id:
                            _HUD_REC_STATE["level"] = round(min(1.0, rms * 18.0), 3)

                    # 前 0.7 秒收集环境底噪样本（避免把极轻人声算进底噪，截断在 0.015 以下）
                    if len(baseline_rms) < 5 and rms < 0.015:
                        baseline_rms.append(rms)

                    noise_floor = float(np.median(baseline_rms)) if baseline_rms else 0.002
                    # 适配偏轻人声（比如 -30dB 约 rms ~ 0.008~0.02）
                    speech_thresh = max(0.009, noise_floor * 2.8)
                    silence_thresh = max(0.006, noise_floor * 1.9)

                    if not has_spoken:
                        if rms >= speech_thresh:
                            speech_hits += 1
                            if speech_hits >= 2:
                                has_spoken = True
                                silence_since = None
                                with _HUD_REC_LOCK:
                                    if _HUD_REC_STATE.get("rec_id") == rec_id:
                                        _HUD_REC_STATE["has_spoken"] = True
                                        _HUD_REC_STATE["state"] = "speaking"
                        else:
                            speech_hits = max(0, speech_hits - 1)
                    else:
                        if rms >= silence_thresh:
                            silence_since = None
                        else:
                            if silence_since is None:
                                silence_since = now
                            elif now - silence_since >= 1.45:
                                sys.stderr.write(f"[screen-annotator] VAD 检测到说完停顿 1.45s（总长 {elapsed:.1f}s），自动停录转写\n")
                                _finish_hud_rec_internal(rec_id, language=language, extra_tail_sec=0.0)
                                return
        except Exception:
            pass

        time.sleep(0.1)


def hud_rec_start(auto_stop: bool = True, language: str = "zh", force_restart: bool = False) -> dict[str, Any]:
    global _HUD_REC_PROC, _HUD_REC_SD, _HUD_REC_FILE, _HUD_REC_DEVICE
    if force_restart:
        hud_rec_cancel()
    with _HUD_REC_LOCK:
        proc_alive = _HUD_REC_PROC is not None and _HUD_REC_PROC.poll() is None
        sd_alive = _HUD_REC_SD is not None and _HUD_REC_SD.is_running()
        if proc_alive or sd_alive:
            return {
                "ok": True,
                "already_recording": True,
                "rec_id": _HUD_REC_STATE.get("rec_id", ""),
                "device": _HUD_REC_DEVICE,
            }
        ensure_dirs()
        rec_id = uuid.uuid4().hex[:12]
        tmp_wav = DATA_ROOT / f"hud_rec_{rec_id}.wav"

        sys_name = platform.system()
        ffmpeg_cmd = shutil.which("ffmpeg")
        use_ffmpeg = sys_name == "Darwin" and bool(ffmpeg_cmd)

        idx = "0"
        name = "默认麦克风"

        if use_ffmpeg:
            idx, name = detect_avfoundation_mic()
            cmd = [
                ffmpeg_cmd,
                "-y",
                "-f", "avfoundation",
                "-i", f":{idx}",
                "-ar", "16000",
                "-ac", "1",
                "-c:a", "pcm_s16le",
                "-flush_packets", "1",
                str(tmp_wav),
            ]
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except Exception as exc:
                return {"ok": False, "error": f"启动麦克风录音失败：{exc}"}
            time.sleep(0.05)
            if proc.poll() is not None:
                idx, name = detect_avfoundation_mic(force_refresh=True)
                cmd[5] = f":{idx}"
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                time.sleep(0.08)
                if proc.poll() is not None:
                    err = (proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else "").strip()
                    return {"ok": False, "error": f"无法打开麦克风（{name}）：{err[-220:]}"}
            _HUD_REC_PROC = proc
            _HUD_REC_SD = None
        else:
            try:
                sd_rec = _SoundDeviceRecorder(tmp_wav, sample_rate=16000)
                name = sd_rec.start()
                _HUD_REC_SD = sd_rec
                _HUD_REC_PROC = None
            except ImportError:
                return {
                    "ok": False,
                    "error": "缺少录音依赖：Windows 请安装 sounddevice（pip install sounddevice），macOS 请安装 ffmpeg 或 sounddevice。",
                }
            except Exception as exc:
                return {"ok": False, "error": f"无法打开麦克风：{exc}"}

        _HUD_REC_FILE = tmp_wav
        _HUD_REC_DEVICE = name
        _HUD_REC_STATE.update({
            "rec_id": rec_id,
            "state": "listening",
            "started_at": time.time(),
            "device": name,
            "has_spoken": False,
            "auto_stop": bool(auto_stop),
            "text": "",
            "stats": "",
            "error": "",
            "level": 0.0,
        })
        sys.stderr.write(f"[screen-annotator] 悬浮窗开始录音：{name} (rec_id={rec_id}, auto_stop={auto_stop})\n")

    if auto_stop:
        threading.Thread(target=_vad_monitor_thread, args=(rec_id, tmp_wav, language), daemon=True).start()
    return {"ok": True, "rec_id": rec_id, "device": name, "index": idx, "auto_stop": bool(auto_stop)}


def hud_rec_stop(language: str = "zh") -> dict[str, Any]:
    with _HUD_REC_LOCK:
        rec_id = str(_HUD_REC_STATE.get("rec_id", ""))
    if not rec_id:
        return {"ok": False, "error": "当前未在录音"}
    return _finish_hud_rec_internal(rec_id, language=language, extra_tail_sec=0.45)


def hud_rec_cancel(expected_rec_id: str = "") -> dict[str, Any]:
    global _HUD_REC_PROC, _HUD_REC_SD, _HUD_REC_FILE
    with _HUD_REC_LOCK:
        if expected_rec_id and _HUD_REC_STATE.get("rec_id") != expected_rec_id:
            return {"ok": True}
        proc = _HUD_REC_PROC
        sd_rec = _HUD_REC_SD
        wav_file = _HUD_REC_FILE
        _HUD_REC_PROC = None
        _HUD_REC_SD = None
        _HUD_REC_FILE = None
        if not expected_rec_id:
            _HUD_REC_STATE["state"] = "idle"
            _HUD_REC_STATE["text"] = ""
            _HUD_REC_STATE["error"] = ""
    if sd_rec is not None:
        try:
            sd_rec.cancel()
        except Exception:
            pass
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
    if wav_file is not None:
        try:
            wav_file.unlink(missing_ok=True)
        except Exception:
            pass
    return {"ok": True}


def hud_rec_status() -> dict[str, Any]:
    with _HUD_REC_LOCK:
        running = (
            (_HUD_REC_PROC is not None and _HUD_REC_PROC.poll() is None)
            or (_HUD_REC_SD is not None and _HUD_REC_SD.is_running())
        )
        st = dict(_HUD_REC_STATE)
        elapsed = round(time.time() - st["started_at"], 1) if st.get("started_at") and st.get("state") in ("listening", "speaking") else 0.0
        return {
            "recording": running,
            "rec_id": st.get("rec_id", ""),
            "state": st.get("state", "idle"),
            "device": st.get("device", ""),
            "has_spoken": bool(st.get("has_spoken")),
            "auto_stop": bool(st.get("auto_stop")),
            "elapsed": elapsed,
            "level": st.get("level", 0.0),
            "text": st.get("text", ""),
            "stats": st.get("stats", ""),
            "error": st.get("error", ""),
        }


def export_hud_batch(note: str = "") -> dict[str, Any]:
    ensure_dirs()
    with _INBOX_LOCK:
        items = list(_INBOX_ITEMS)
    if not items and not note.strip():
        return {"ok": False, "error": "还没有截图或说明内容，先点「✂️ 截区域」截一张图吧"}

    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    session_dir = SESSIONS_DIR / ts
    session_dir.mkdir(parents=True, exist_ok=True)

    saved_images: list[str] = []
    for idx, item in enumerate(items, start=1):
        img_bytes, _ = decode_data_url(item.get("data_url", ""))
        if not img_bytes:
            continue
        fname = f"shot_{idx}.png"
        fpath = session_dir / fname
        fpath.write_bytes(img_bytes)
        saved_images.append(fname)

    # 兼容单图工作流：最后一张也写一份 annotated.png / original.png
    if saved_images:
        last_bytes = (session_dir / saved_images[-1]).read_bytes()
        (session_dir / "annotated.png").write_bytes(last_bytes)
        (session_dir / "original.png").write_bytes(last_bytes)

    lines = [
        f"# 屏幕批注需求包（{ts}）",
        "",
        f"- **截图数量**：{len(saved_images)} 张",
    ]
    for i, fname in enumerate(saved_images, start=1):
        lines.append(f"- **截图 {i}**：`{LATEST_DIR / fname}`")
    lines.append("")
    if note.strip():
        lines.extend(["## 语音 / 文字需求说明", "", note.strip(), ""])
    else:
        lines.extend(["## 需求说明", "", "_（用户未附加文字说明，请直接查看上述截图）_", ""])

    md_text = "\n".join(lines).strip() + "\n"
    (session_dir / "README.md").write_text(md_text, encoding="utf-8")

    meta = {
        "session_id": ts,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source": "floating_hud_batch",
        "summary": note.strip(),
        "images": [str(session_dir / f) for f in saved_images],
        "latest_images": [str(LATEST_DIR / f) for f in saved_images],
        "annotated_image": str(session_dir / "annotated.png") if saved_images else "",
        "readme_file": str(session_dir / "README.md"),
    }
    (session_dir / "notes.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    if LATEST_DIR.exists():
        shutil.rmtree(LATEST_DIR, ignore_errors=True)
    shutil.copytree(session_dir, LATEST_DIR)

    img_lines = "\n".join(f"- 截图 {i}：{LATEST_DIR / fname}" for i, fname in enumerate(saved_images, start=1))
    prompt_parts = ["请读取我刚通过屏幕批注悬浮窗收集的需求包："]
    if img_lines:
        prompt_parts.append(img_lines)
    prompt_parts.append(f"- 需求说明：{LATEST_DIR / 'README.md'}")
    if note.strip():
        prompt_parts.append(f"\n我的口述/说明：{note.strip()}")
    prompt = "\n".join(prompt_parts)

    return {
        "ok": True,
        "session_id": ts,
        "count": len(saved_images),
        "session_dir": str(session_dir),
        "latest_dir": str(LATEST_DIR),
        "prompt": prompt,
    }


def add_inbox_image(data_url: str, source: str = "floating_hud") -> dict[str, Any]:
    global _INBOX_SEQ
    with _INBOX_LOCK:
        _INBOX_SEQ += 1
        item = {
            "id": _INBOX_SEQ,
            "created_at": dt.datetime.now().strftime("%H:%M:%S"),
            "source": source,
            "data_url": data_url,
        }
        _INBOX_ITEMS.append(item)
        if len(_INBOX_ITEMS) > 20:
            del _INBOX_ITEMS[:-20]
        return {"id": item["id"], "created_at": item["created_at"], "count": len(_INBOX_ITEMS)}


def agy_connected() -> bool:
    return bool(ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN)


def agy_rpc(method: str, payload: dict[str, Any], timeout: int = 20) -> tuple[dict[str, Any] | None, str]:
    if not agy_connected():
        return None, "当前服务未连接到 Antigravity 环境（请让我从 Antigravity 内启动悬浮窗）"
    url = f"http://{ANTIGRAVITY_LS_ADDRESS}/product.v1.ConversationService/{method}"
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": ANTIGRAVITY_CSRF_TOKEN,
        },
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), ""
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return None, f"Antigravity 接口 HTTP {exc.code}：{detail}"
    except Exception as exc:
        return None, f"连接 Antigravity 失败：{exc}"


def read_transcript_reply(conv_id: str) -> tuple[str, str]:
    """从本地 transcript.jsonl / transcript_full.jsonl 提取最新的助手回复与当前进度提示。"""
    logs_dir = BRAIN_DIR / conv_id / ".system_generated" / "logs"
    compact_path = logs_dir / "transcript.jsonl"
    full_path = logs_dir / "transcript_full.jsonl"
    if not compact_path.exists():
        return "", "等待 Antigravity 响应…"

    try:
        lines = compact_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return "", "正在读取回复…"

    latest_reply = ""
    latest_step_idx = None
    needs_full = False
    status_hint = "Antigravity 正在思考…"

    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        stype = obj.get("type", "")
        if stype == "PLANNER_RESPONSE":
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                latest_reply = content.strip()
                latest_step_idx = obj.get("step_index")
                trunc = obj.get("truncated_fields") or []
                needs_full = "content" in trunc
            elif obj.get("tool_calls"):
                calls = obj.get("tool_calls") or []
                names = [str(c.get("name", "")) for c in calls if isinstance(c, dict)]
                if any("read_file" in n for n in names):
                    status_hint = "Antigravity 正在查看你的截图…"
                else:
                    status_hint = "Antigravity 正在调用工具处理…"

    # 如果紧凑日志里 content 被截断了，从 transcript_full.jsonl 取回完整回复
    if needs_full and latest_step_idx is not None and full_path.exists():
        try:
            for ln in full_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if f'"step_index": {latest_step_idx}' not in ln and f'"step_index":{latest_step_idx}' not in ln:
                    continue
                obj = json.loads(ln)
                if obj.get("step_index") == latest_step_idx and isinstance(obj.get("content"), str):
                    latest_reply = obj["content"].strip()
                    break
        except Exception:
            pass

    return latest_reply, status_hint


def load_chat_history() -> list[dict[str, Any]]:
    global _CHAT_MESSAGES
    with _CHAT_LOCK:
        if not _CHAT_MESSAGES and CHAT_HISTORY_FILE.exists():
            try:
                data = json.loads(CHAT_HISTORY_FILE.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    _CHAT_MESSAGES = data[-40:]
            except Exception:
                _CHAT_MESSAGES = []
        return list(_CHAT_MESSAGES)


def persist_chat_history_locked() -> None:
    try:
        ensure_dirs()
        CHAT_HISTORY_FILE.write_text(json.dumps(_CHAT_MESSAGES[-40:], ensure_ascii=False, indent=2), encoding="utf-8")
        lines = ["# Antigravity 小浮窗对话记录", ""]
        for msg in _CHAT_MESSAGES[-40:]:
            who = "我" if msg.get("role") == "user" else "Antigravity"
            ts = msg.get("created_at", "")
            lines.append(f"### {who}（{ts}）")
            lines.append("")
            if msg.get("image_count"):
                lines.append(f"_附截图 {msg['image_count']} 张_")
                lines.append("")
            lines.append(str(msg.get("text", "")).strip())
            lines.append("")
        CHAT_HISTORY_MD.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    except Exception:
        pass


def append_chat_message(role: str, text: str, image_count: int = 0, conv_id: str = "") -> dict[str, Any]:
    with _CHAT_LOCK:
        entry = {
            "id": uuid.uuid4().hex[:10],
            "role": role,
            "text": text,
            "image_count": image_count,
            "conv_id": conv_id,
            "created_at": dt.datetime.now().strftime("%H:%M:%S"),
        }
        _CHAT_MESSAGES.append(entry)
        if len(_CHAT_MESSAGES) > 40:
            del _CHAT_MESSAGES[:-40]
        persist_chat_history_locked()
        return entry


def clear_chat_history() -> None:
    with _CHAT_LOCK:
        _CHAT_MESSAGES.clear()
        _RECORDED_CONV_IDS.clear()
        persist_chat_history_locked()


def ask_antigravity_from_hud(note: str = "", model: str = "flash") -> dict[str, Any]:
    note_clean = note.strip()
    with _INBOX_LOCK:
        has_imgs = len(_INBOX_ITEMS) > 0

    if not has_imgs and not note_clean:
        return {"ok": False, "error": "请先截一张图，或者用语音/文字输入你的问题"}

    saved_images: list[str] = []
    batch_prompt = ""
    if has_imgs:
        exported = export_hud_batch(note_clean)
        if not exported.get("ok"):
            return exported
        batch_prompt = exported.get("prompt", "")
        session_dir = Path(exported["session_dir"])
        count = int(exported.get("count", 0))
        saved_images = [str(session_dir / f"shot_{i}.png") for i in range(1, count + 1)]
    else:
        batch_prompt = note_clean

    if not agy_connected():
        return {
            "ok": False,
            "fallback_prompt": batch_prompt,
            "error": "当前未连接到 Antigravity 直连通道，已准备好提示词可复制发送。",
        }

    # 带上最近 6 条小浮窗历史，实现同一悬浮窗内连贯追问
    recent = load_chat_history()[-6:]
    prompt_lines = []
    if recent:
        prompt_lines.append("【此前小浮窗对话上下文（供延续理解）】")
        for m in recent:
            who = "用户" if m.get("role") == "user" else "助手"
            snippet = str(m.get("text", "")).strip()
            if len(snippet) > 600:
                snippet = snippet[:600] + "…"
            prompt_lines.append(f"- {who}：{snippet}")
        prompt_lines.append("")

    if saved_images:
        prompt_lines.append("用户正在通过桌面小浮窗向你提问，请立即用 read_file 查看以下截图并直接回答：")
        for i, p in enumerate(saved_images, start=1):
            prompt_lines.append(f"- 截图 {i}：{p}")
        prompt_lines.append("")
    if note_clean:
        prompt_lines.append(f"用户当前需求：{note_clean}")
    else:
        prompt_lines.append("用户当前需求：请帮我分析这些截图里的内容或给出改进建议。")
    prompt_lines.append("\n请直接用简洁清晰的简体中文 Markdown 回答，适合在桌面小浮窗里快速阅读。")
    final_prompt = "\n".join(prompt_lines)

    title_preview = (note_clean[:18] + "…") if len(note_clean) > 18 else (note_clean or "悬浮窗看图提问")
    req_body: dict[str, Any] = {
        "title": f"悬浮窗 · {title_preview}",
        "model": model or "flash",
        "tags": ["screen-annotator"],
        "prompt": [{"text": final_prompt}],
    }
    if ANTIGRAVITY_PROJECT_ID:
        req_body["projectId"] = ANTIGRAVITY_PROJECT_ID

    resp, err = agy_rpc("CreateConversation", req_body, timeout=25)
    if err or not resp:
        return {"ok": False, "error": err or "创建 Antigravity 对话失败", "fallback_prompt": batch_prompt}

    conv = resp.get("conversation") or {}
    conv_id = str(conv.get("id") or "")
    if not conv_id:
        return {"ok": False, "error": "Antigravity 未返回对话 ID", "fallback_prompt": batch_prompt}

    # 自动归入 Antigravity 左侧栏统一分组（方案 2：整洁折叠夹，不散落满屏）
    agy_rpc(
        "UpdateConversation",
        {"conversationId": conv_id, "annotations": {"conversationGroupId": HUD_GROUP_ID}},
        timeout=10,
    )

    user_display = note_clean or f"请帮我看看这 {len(saved_images)} 张截图"
    append_chat_message("user", user_display, image_count=len(saved_images), conv_id=conv_id)

    # 发送完清空本轮已提交的暂存截图，避免下一轮重复附旧图
    if has_imgs:
        with _INBOX_LOCK:
            _INBOX_ITEMS.clear()

    sys.stderr.write(f"[screen-annotator] 已直发 Antigravity 对话：{conv_id}（分组 {HUD_GROUP_ID}，截图 {len(saved_images)} 张）\n")
    return {
        "ok": True,
        "conversation_id": conv_id,
        "group_id": HUD_GROUP_ID,
        "image_count": len(saved_images),
        "fallback_prompt": batch_prompt,
    }


def poll_antigravity_reply(conv_id: str) -> dict[str, Any]:
    if not conv_id:
        return {"ok": False, "error": "缺少 conversation_id"}
    resp, err = agy_rpc("GetConversation", {"conversationId": conv_id}, timeout=15)
    run_state = ""
    if resp:
        state_obj = resp.get("state") or (resp.get("conversation") or {}).get("state") or {}
        run_state = str(state_obj.get("runState") or "")
    reply, hint = read_transcript_reply(conv_id)
    done = run_state in ("RUN_STATE_IDLE", "RUN_STATE_CANCELLING")
    if done and not reply and not err:
        time.sleep(0.25)
        reply, hint = read_transcript_reply(conv_id)
    if done and reply:
        with _CHAT_LOCK:
            already = conv_id in _RECORDED_CONV_IDS
            if not already:
                _RECORDED_CONV_IDS.add(conv_id)
        if not already:
            append_chat_message("assistant", reply, conv_id=conv_id)
    return {
        "ok": True,
        "conversation_id": conv_id,
        "run_state": run_state,
        "done": done,
        "reply": reply,
        "status_hint": "回复完成" if done else hint,
        "rpc_error": err,
    }


def detect_tools() -> dict[str, Any]:
    whisper_cmd = shutil.which("whisper") or shutil.which("whisper-cli")
    ffmpeg_cmd = shutil.which("ffmpeg")
    screencapture_cmd = shutil.which("screencapture")
    swiftc_cmd = shutil.which("swiftc")
    fw = detect_faster_whisper()
    macos_speech_ready = MACOS_TRANSCRIBE_BIN.exists()
    macos_speech_available = (
        platform.system() == "Darwin"
        and (macos_speech_ready or (bool(swiftc_cmd) and MACOS_TRANSCRIBE_SRC.exists()))
    )
    try:
        import sounddevice  # noqa: F401
        has_sounddevice = True
    except Exception:
        has_sounddevice = False
    return {
        "os": platform.system(),
        "arch": platform.machine(),
        "mac_version": platform.mac_ver()[0] if platform.system() == "Darwin" else "",
        "screencapture": bool(screencapture_cmd) or platform.system() == "Windows",
        "ffmpeg": bool(ffmpeg_cmd),
        "sounddevice": has_sounddevice,
        "whisper": whisper_cmd or "",
        "sensevoice": detect_sensevoice(),
        "faster_whisper": fw,
        "swiftc": bool(swiftc_cmd),
        "macos_speech_ready": macos_speech_ready,
        "macos_speech_available": macos_speech_available,
        "floating_hud_ready": FLOATING_HUD_BIN.exists() if platform.system() == "Darwin" else WINDOWS_HUD_SCRIPT.exists(),
        "antigravity_connected": agy_connected(),
        "data_root": str(DATA_ROOT),
    }


def ensure_macos_transcriber() -> tuple[Path | None, str]:
    """确保 macOS 原生语音识别二进制已就绪（不存在时自动用 swiftc 编译）。"""
    if platform.system() != "Darwin":
        return None, "仅 macOS 支持原生语音识别"
    if MACOS_TRANSCRIBE_BIN.exists():
        return MACOS_TRANSCRIBE_BIN, ""
    swiftc = shutil.which("swiftc")
    if not swiftc:
        return None, "未检测到 swiftc，无法编译 macOS 原生语音识别组件"
    if not MACOS_TRANSCRIBE_SRC.exists():
        return None, f"缺少源码文件：{MACOS_TRANSCRIBE_SRC}"
    ensure_dirs()
    cmd = [
        swiftc,
        "-O",
        "-framework",
        "Foundation",
        "-framework",
        "Speech",
    ]
    if INFO_PLIST_PATH.exists():
        cmd.extend([
            "-Xlinker", "-sectcreate",
            "-Xlinker", "__TEXT",
            "-Xlinker", "__info_plist",
            "-Xlinker", str(INFO_PLIST_PATH),
        ])
    cmd.extend([str(MACOS_TRANSCRIBE_SRC), "-o", str(MACOS_TRANSCRIBE_BIN)])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except Exception as exc:
        return None, f"编译 macOS 原生语音识别组件失败：{exc}"
    if proc.returncode != 0 or not MACOS_TRANSCRIBE_BIN.exists():
        return None, f"编译 macOS 原生语音识别组件失败：{proc.stderr.strip()[:300]}"
    return MACOS_TRANSCRIBE_BIN, ""


def transcribe_with_macos_speech(audio_path: Path, language: str = "zh-CN") -> dict[str, Any]:
    bin_path, err = ensure_macos_transcriber()
    if not bin_path:
        return {"ok": False, "error": err}

    locale = "zh-CN" if language in ("zh", "zh-CN", "zh-Hans", "") else language
    ffmpeg_cmd = shutil.which("ffmpeg")
    input_path = audio_path
    wav_path = audio_path.with_suffix(".16k.wav")
    if ffmpeg_cmd and audio_path.suffix.lower() != ".wav":
        conv = subprocess.run(
            [ffmpeg_cmd, "-y", "-i", str(audio_path), "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if conv.returncode == 0 and wav_path.exists():
            input_path = wav_path
    elif audio_path.suffix.lower() != ".wav":
        return {"ok": False, "error": "缺少 ffmpeg，无法将录音转换为 WAV 供 macOS 语音识别"}

    # 检查音频是否有效（是否太短或完全静音）
    if ffmpeg_cmd and input_path.exists():
        try:
            probe = subprocess.run(
                [ffmpeg_cmd, "-i", str(input_path), "-af", "volumedetect", "-f", "null", "-"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            stderr_info = probe.stderr or ""
            if "max_volume: -91.0 dB" in stderr_info or "max_volume: -inf dB" in stderr_info:
                return {
                    "ok": False,
                    "error": "没有录到任何声音（静音）。请检查浏览器麦克风权限，以及『系统设置 → 声音 → 输入』里的麦克风设备是否选对。",
                }
        except Exception:
            pass

    try:
        proc = subprocess.run(
            [str(bin_path), str(input_path), locale],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            stderr = (proc.stderr or "").strip()
            if "SPEECH_AUTH_DENIED" in stderr:
                return {
                    "ok": False,
                    "error": "未获得语音识别权限：请打开『系统设置 → 隐私与安全性 → 语音识别』，允许「终端」或对应应用访问语音识别后重试。",
                }
            if "Retry" in stderr or "203" in stderr or "1110" in stderr:
                return {
                    "ok": False,
                    "error": (
                        f"macOS 语音识别返回 Retry（{stderr[:160]}）。常见原因："
                        "1）未开启系统「听写」，请打开『系统设置 → 键盘 → 听写』开启并选择「中文（简体）」；"
                        "2）录音太短或没声音；"
                        "3）也可以在右上角「语音设置」切换为本机 Whisper 或 OpenAI 兼容 API。"
                    ),
                }
            return {"ok": False, "error": f"macOS 语音识别失败：{stderr[:300] or '未知错误'}"}
        text = (proc.stdout or "").strip()
        if not text:
            return {"ok": False, "error": "没有识别到有效语音，请靠近麦克风说得更清晰一点再试。"}
        return {"ok": True, "text": text, "engine": "macos-speech"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "macOS 语音识别超时"}
    except Exception as exc:
        return {"ok": False, "error": f"调用 macOS 语音识别失败：{exc}"}
    finally:
        if wav_path.exists():
            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass


def decode_data_url(data_url: str) -> tuple[bytes, str]:
    """将 data:image/png;base64,... 解码为 (bytes, ext)。"""
    if not data_url:
        return b"", ""
    if "," in data_url and data_url.startswith("data:"):
        header, b64 = data_url.split(",", 1)
        mime = header.split(";")[0].replace("data:", "").strip()
        ext = mimetypes.guess_extension(mime) or ""
        if ext == ".jpe":
            ext = ".jpg"
        return base64.b64decode(b64), ext
    return base64.b64decode(data_url), ""


def load_config() -> dict[str, Any]:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_config(cfg: dict[str, Any]) -> None:
    ensure_dirs()
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def capture_screen(mode: str = "region") -> dict[str, Any]:
    sys_name = platform.system()
    if sys_name == "Windows":
        try:
            import io
            import mss
            from PIL import Image

            with mss.mss() as sct:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(mon)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                img_bytes = buf.getvalue()
            b64 = base64.b64encode(img_bytes).decode("ascii")
            return {
                "ok": True,
                "data_url": f"data:image/png;base64,{b64}",
                "bytes": len(img_bytes),
                "hint": "Windows 截屏完成（建议使用桌面悬浮窗进行区域框选或透明画笔标注）",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Windows 截屏失败（请确认已安装 mss 与 Pillow）：{exc}"}

    if sys_name != "Darwin":
        return {"ok": False, "error": "当前系统暂不支持直接截屏，请粘贴或拖拽图片。"}
    ensure_dirs()
    tmp_path = Path(tempfile.gettempdir()) / f"sa_capture_{uuid.uuid4().hex}.png"
    cmd = ["screencapture", "-x"]
    if mode == "region":
        cmd.append("-i")
    cmd.append(str(tmp_path))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "截图操作超时"}
    except Exception as exc:
        return {"ok": False, "error": f"调用 screencapture 失败：{exc}"}

    if not tmp_path.exists() or tmp_path.stat().st_size == 0:
        stderr = (proc.stderr or "").strip()
        if stderr:
            return {
                "ok": False,
                "error": f"截图失败：{stderr}。若为权限问题，请在『系统设置 → 隐私与安全性 → 屏幕录制』中允许「终端」；或直接按 ⌘+Ctrl+Shift+4 截图后在本页面 ⌘+V 粘贴。",
            }
        # 用户在框选模式下按 Esc 取消也会走到这里
        return {
            "ok": False,
            "cancelled": True,
            "error": "已取消截图（若未看到框选十字光标，请在『系统设置 → 隐私与安全性 → 屏幕录制』中允许「终端」，或直接按 ⌘+Ctrl+Shift+4 截图后 ⌘+V 粘贴）",
        }

    img_bytes = tmp_path.read_bytes()
    try:
        tmp_path.unlink(missing_ok=True)
    except Exception:
        pass
    b64 = base64.b64encode(img_bytes).decode("ascii")
    return {
        "ok": True,
        "data_url": f"data:image/png;base64,{b64}",
        "bytes": len(img_bytes),
        "hint": proc.stderr.strip(),
    }


def transcribe_with_local_whisper(audio_path: Path, language: str = "zh") -> dict[str, Any]:
    whisper_cmd = shutil.which("whisper")
    whisper_cli = shutil.which("whisper-cli")
    ffmpeg_cmd = shutil.which("ffmpeg")
    if not whisper_cmd and not whisper_cli:
        return {"ok": False, "error": "本机未检测到 whisper 或 whisper-cli"}

    wav_path = audio_path.with_suffix(".16k.wav")
    input_path = audio_path
    if ffmpeg_cmd and audio_path.suffix.lower() != ".wav":
        conv = subprocess.run(
            [ffmpeg_cmd, "-y", "-i", str(audio_path), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if conv.returncode == 0 and wav_path.exists():
            input_path = wav_path

    try:
        if whisper_cmd:
            out_dir = audio_path.parent
            cmd = [
                whisper_cmd,
                str(input_path),
                "--language",
                language,
                "--output_format",
                "txt",
                "--output_dir",
                str(out_dir),
                "--model",
                os.environ.get("WHISPER_MODEL", "base"),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if proc.returncode != 0:
                return {"ok": False, "error": f"whisper 执行失败：{proc.stderr.strip()[:400]}"}
            txt_file = out_dir / f"{input_path.stem}.txt"
            text = txt_file.read_text(encoding="utf-8").strip() if txt_file.exists() else proc.stdout.strip()
            return {"ok": True, "text": text, "engine": "local-whisper"}
        else:
            model_path = os.environ.get("WHISPER_CPP_MODEL", "")
            if not model_path or not Path(model_path).exists():
                return {"ok": False, "error": "检测到 whisper-cli，但未设置有效的环境变量 WHISPER_CPP_MODEL"}
            cmd = [whisper_cli, "-m", model_path, "-f", str(input_path), "-l", language, "-nt"]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if proc.returncode != 0:
                return {"ok": False, "error": f"whisper-cli 执行失败：{proc.stderr.strip()[:400]}"}
            return {"ok": True, "text": proc.stdout.strip(), "engine": "whisper-cli"}
    finally:
        if wav_path.exists():
            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass


def transcribe_with_openai_api(
    audio_path: Path,
    api_key: str,
    base_url: str = "https://api.openai.com/v1",
    model: str = "whisper-1",
    language: str = "zh",
) -> dict[str, Any]:
    if not api_key:
        return {"ok": False, "error": "请先填写 API Key"}
    url = base_url.rstrip("/") + "/audio/transcriptions"
    boundary = f"----ScreenAnnotatorBoundary{uuid.uuid4().hex}"
    body = bytearray()

    def add_field(name: str, value: str) -> None:
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        body.extend(f"{value}\r\n".encode("utf-8"))

    add_field("model", model)
    if language:
        add_field("language", language)

    mime_type = mimetypes.guess_type(str(audio_path))[0] or "audio/webm"
    file_bytes = audio_path.read_bytes()
    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(
        f'Content-Disposition: form-data; name="file"; filename="{audio_path.name}"\r\n'.encode("utf-8")
    )
    body.extend(f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8"))
    body.extend(file_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    req = urllib.request.Request(
        url,
        data=bytes(body),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return {"ok": True, "text": payload.get("text", "").strip(), "engine": model}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        return {"ok": False, "error": f"转写 API 返回 HTTP {exc.code}：{detail}"}
    except Exception as exc:
        return {"ok": False, "error": f"转写 API 请求失败：{exc}"}


def build_markdown_report(session_id: str, summary: str, markers: list[dict[str, Any]], session_dir: Path) -> str:
    lines = [
        f"# 屏幕批注需求包（{session_id}）",
        "",
        f"- **批注图**：`{session_dir / 'annotated.png'}`",
        f"- **原图**：`{session_dir / 'original.png'}`",
        f"- **结构化数据**：`{session_dir / 'notes.json'}`",
        "",
    ]
    if summary.strip():
        lines.extend(["## 整体说明", "", summary.strip(), ""])
    lines.append("## 标记明细")
    lines.append("")
    if not markers:
        lines.append("_暂无编号标记，请直接查看批注图。_")
    else:
        for idx, m in enumerate(markers, start=1):
            num = m.get("number", idx)
            label = (m.get("note") or "").strip() or "_（无文字说明）_"
            x = m.get("x")
            y = m.get("y")
            pos_str = f"（位置: {int(x)}, {int(y)}）" if isinstance(x, (int, float)) and isinstance(y, (int, float)) else ""
            lines.append(f"### 标记 {num} {pos_str}")
            lines.append("")
            lines.append(label)
            if m.get("audio_file"):
                lines.append(f"\n- 原始录音：`{session_dir / m['audio_file']}`")
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def save_session(payload: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    session_dir = SESSIONS_DIR / ts
    session_dir.mkdir(parents=True, exist_ok=True)

    original_url = payload.get("original_data_url", "")
    annotated_url = payload.get("annotated_data_url", "")
    summary = str(payload.get("summary", ""))
    markers = payload.get("markers", [])
    if not isinstance(markers, list):
        markers = []

    if original_url:
        orig_bytes, _ = decode_data_url(original_url)
        (session_dir / "original.png").write_bytes(orig_bytes)
    if annotated_url:
        ann_bytes, _ = decode_data_url(annotated_url)
        (session_dir / "annotated.png").write_bytes(ann_bytes)

    cleaned_markers: list[dict[str, Any]] = []
    for idx, m in enumerate(markers, start=1):
        entry = {
            "number": m.get("number", idx),
            "x": m.get("x"),
            "y": m.get("y"),
            "color": m.get("color", "#ef4444"),
            "note": str(m.get("note", "")),
        }
        audio_url = m.get("audio_data_url")
        if audio_url:
            audio_bytes, ext = decode_data_url(audio_url)
            if not ext:
                ext = ".webm"
            audio_name = f"marker_{entry['number']}{ext}"
            (session_dir / audio_name).write_bytes(audio_bytes)
            entry["audio_file"] = audio_name
        cleaned_markers.append(entry)

    meta = {
        "session_id": ts,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "markers": cleaned_markers,
        "annotated_image": str(session_dir / "annotated.png"),
        "original_image": str(session_dir / "original.png"),
        "notes_file": str(session_dir / "notes.json"),
        "readme_file": str(session_dir / "README.md"),
    }
    (session_dir / "notes.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    md_text = build_markdown_report(ts, summary, cleaned_markers, session_dir)
    (session_dir / "README.md").write_text(md_text, encoding="utf-8")

    # 同步到 latest 目录，方便 Antigravity 直接读取
    if LATEST_DIR.exists():
        shutil.rmtree(LATEST_DIR, ignore_errors=True)
    shutil.copytree(session_dir, LATEST_DIR)

    prompt = (
        f"请读取我刚保存的屏幕批注需求包：\n"
        f"- 批注截图：{LATEST_DIR / 'annotated.png'}\n"
        f"- 标记说明：{LATEST_DIR / 'README.md'}\n"
        f"请结合截图里的红框/编号标记和对应的讲解文字，帮我理解并处理这些修改需求。"
    )
    return {
        "ok": True,
        "session_id": ts,
        "session_dir": str(session_dir),
        "latest_dir": str(LATEST_DIR),
        "prompt": prompt,
        "meta": meta,
    }


def get_latest_info() -> dict[str, Any] | None:
    notes_path = LATEST_DIR / "notes.json"
    if not notes_path.exists():
        return None
    try:
        return json.loads(notes_path.read_text(encoding="utf-8"))
    except Exception:
        return None


class AnnotatorHandler(BaseHTTPRequestHandler):
    server_version = "ScreenAnnotator/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # 保持终端输出简洁
        sys.stderr.write(f"[screen-annotator] {format % args}\n")

    def send_json(self, data: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            index_file = APP_DIR / "index.html"
            if not index_file.exists():
                self.send_json({"ok": False, "error": "index.html missing"}, HTTPStatus.NOT_FOUND)
                return
            html = index_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return

        if path in ("/hud", "/hud.html"):
            hud_file = APP_DIR / "hud.html"
            if not hud_file.exists():
                self.send_json({"ok": False, "error": "hud.html missing"}, HTTPStatus.NOT_FOUND)
                return
            html = hud_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/chat/state":
            with _INBOX_LOCK:
                thumbs = [
                    {"id": x["id"], "created_at": x["created_at"], "data_url": x["data_url"]}
                    for x in _INBOX_ITEMS
                ]
            self.send_json({
                "ok": True,
                "messages": load_chat_history(),
                "thumbs": thumbs,
                "group_id": HUD_GROUP_ID,
                "antigravity_connected": agy_connected(),
                "rec": hud_rec_status(),
            })
            return

        if path == "/api/status":
            cfg = load_config()
            with _INBOX_LOCK:
                inbox_latest_id = _INBOX_SEQ
                inbox_count = len(_INBOX_ITEMS)
            self.send_json({
                "ok": True,
                "tools": detect_tools(),
                "latest": get_latest_info(),
                "inbox": {"latest_id": inbox_latest_id, "count": inbox_count},
                "config": {
                    "base_url": cfg.get("base_url", "https://api.openai.com/v1"),
                    "model": cfg.get("model", "whisper-1"),
                    "language": cfg.get("language", "zh"),
                    "has_api_key": bool(cfg.get("api_key")),
                },
            })
            return

        if path == "/api/inbox":
            after = int((qs.get("after") or ["0"])[0] or 0)
            req_id = int((qs.get("id") or ["0"])[0] or 0)
            with _INBOX_LOCK:
                if req_id > 0:
                    found = next((x for x in _INBOX_ITEMS if x["id"] == req_id), None)
                    self.send_json({"ok": bool(found), "item": found})
                    return
                new_items = [x for x in _INBOX_ITEMS if x["id"] > after]
                summary_list = [{"id": x["id"], "created_at": x["created_at"], "source": x["source"]} for x in _INBOX_ITEMS]
                self.send_json({
                    "ok": True,
                    "latest_id": _INBOX_SEQ,
                    "new_items": new_items,
                    "history": summary_list,
                })
            return

        if path == "/api/hud/rec-status":
            self.send_json({"ok": True, **hud_rec_status()})
            return

        if path == "/api/antigravity/poll":
            conv_id = (qs.get("id") or [""])[0].strip()
            self.send_json(poll_antigravity_reply(conv_id))
            return

        if path == "/api/latest":
            latest = get_latest_info()
            self.send_json({"ok": True, "latest": latest})
            return

        self.send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        try:
            body = self.read_json_body()
        except Exception as exc:
            self.send_json({"ok": False, "error": f"无效的 JSON 请求：{exc}"}, HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/capture":
            mode = body.get("mode", "region")
            result = capture_screen(mode)
            if result.get("ok") and result.get("data_url"):
                add_inbox_image(result["data_url"], source="web")
            self.send_json(result)
            return

        if self.path == "/api/inbox":
            data_url = body.get("data_url", "")
            if not data_url:
                self.send_json({"ok": False, "error": "缺少图片数据"}, HTTPStatus.BAD_REQUEST)
                return
            info = add_inbox_image(data_url, source=str(body.get("source", "floating_hud")))
            sys.stderr.write(f"[screen-annotator] 收到悬浮窗截图 #{info['id']} ({info['created_at']})\n")
            self.send_json({"ok": True, **info})
            return

        if self.path == "/api/inbox/clear":
            with _INBOX_LOCK:
                _INBOX_ITEMS.clear()
            self.send_json({"ok": True, "count": 0})
            return

        if self.path == "/api/inbox/delete":
            target_id = int(body.get("id", 0) or 0)
            with _INBOX_LOCK:
                _INBOX_ITEMS[:] = [x for x in _INBOX_ITEMS if x["id"] != target_id]
                cnt = len(_INBOX_ITEMS)
            self.send_json({"ok": True, "count": cnt})
            return

        if self.path == "/api/inbox/replace":
            data_url = body.get("data_url", "")
            if not data_url:
                self.send_json({"ok": False, "error": "缺少图片数据"}, HTTPStatus.BAD_REQUEST)
                return
            with _INBOX_LOCK:
                if _INBOX_ITEMS:
                    _INBOX_ITEMS[-1]["data_url"] = data_url
                    _INBOX_ITEMS[-1]["source"] = "annotated"
                    _INBOX_ITEMS[-1]["created_at"] = dt.datetime.now().strftime("%H:%M:%S")
                    info = {"id": _INBOX_ITEMS[-1]["id"], "count": len(_INBOX_ITEMS)}
                else:
                    info = None
            if info is None:
                info = add_inbox_image(data_url, source="annotated")
            sys.stderr.write(f"[screen-annotator] 已回传批注图到小浮窗 #{info['id']}\n")
            self.send_json({"ok": True, **info})
            return

        if self.path == "/api/chat/new":
            clear_chat_history()
            with _INBOX_LOCK:
                _INBOX_ITEMS.clear()
            self.send_json({"ok": True})
            return

        if self.path == "/api/hud/rec-start":
            auto_stop = bool(body.get("auto_stop", True))
            lang = str(body.get("language", "zh"))
            force_restart = bool(body.get("force_restart", False))
            self.send_json(hud_rec_start(auto_stop=auto_stop, language=lang, force_restart=force_restart))
            return

        if self.path == "/api/hud/rec-stop":
            lang = str(body.get("language", "zh"))
            self.send_json(hud_rec_stop(lang))
            return

        if self.path == "/api/hud/rec-cancel":
            drop_latest = bool(body.get("drop_latest_shot", False))
            res = hud_rec_cancel()
            if drop_latest:
                with _INBOX_LOCK:
                    if _INBOX_ITEMS:
                        _INBOX_ITEMS.pop()
                    res["remaining_shots"] = len(_INBOX_ITEMS)
            self.send_json(res)
            return

        if self.path == "/api/hud/export-batch":
            note = str(body.get("note", ""))
            self.send_json(export_hud_batch(note))
            return

        if self.path == "/api/antigravity/ask":
            note = str(body.get("note", ""))
            model = str(body.get("model", "flash"))
            self.send_json(ask_antigravity_from_hud(note=note, model=model))
            return

        if self.path == "/api/open-hud":
            ok, msg = launch_floating_hud(_SERVER_URL or "http://127.0.0.1:18765")
            self.send_json({"ok": ok, "message": msg})
            return

        if self.path == "/api/config":
            cfg = load_config()
            for key in ("base_url", "model", "language"):
                if key in body and isinstance(body[key], str):
                    cfg[key] = body[key].strip()
            if "api_key" in body and isinstance(body["api_key"], str) and body["api_key"].strip():
                cfg["api_key"] = body["api_key"].strip()
            save_config(cfg)
            self.send_json({"ok": True})
            return

        if self.path == "/api/transcribe":
            audio_url = body.get("audio_data_url", "")
            provider = body.get("provider", "sensevoice")
            language = body.get("language", "zh")
            if not audio_url:
                self.send_json({"ok": False, "error": "缺少音频数据"}, HTTPStatus.BAD_REQUEST)
                return
            audio_bytes, ext = decode_data_url(audio_url)
            if not ext:
                ext = ".webm"
            with tempfile.TemporaryDirectory() as td:
                audio_path = Path(td) / f"voice{ext}"
                audio_path.write_bytes(audio_bytes)
                if provider == "sensevoice":
                    result = transcribe_best_offline(audio_path, language)
                elif provider == "faster_whisper":
                    result = transcribe_with_faster_whisper(audio_path, language, body.get("model", ""))
                elif provider == "macos_speech":
                    result = transcribe_with_macos_speech(audio_path, language)
                elif provider == "openai_api":
                    cfg = load_config()
                    api_key = (body.get("api_key") or cfg.get("api_key") or os.environ.get("OPENAI_API_KEY", "")).strip()
                    base_url = (body.get("base_url") or cfg.get("base_url") or "https://api.openai.com/v1").strip()
                    model = (body.get("model") or cfg.get("model") or "whisper-1").strip()
                    result = transcribe_with_openai_api(audio_path, api_key, base_url, model, language)
                else:
                    result = transcribe_with_local_whisper(audio_path, language)
            self.send_json(result)
            return

        if self.path == "/api/save":
            result = save_session(body)
            self.send_json(result)
            return

        if self.path == "/api/open-folder":
            ensure_dirs()
            target = body.get("path") or str(LATEST_DIR if LATEST_DIR.exists() else DATA_ROOT)
            sys_name = platform.system()
            if sys_name == "Darwin":
                subprocess.Popen(["open", target])
            elif sys_name == "Windows":
                try:
                    os.startfile(target)  # type: ignore[attr-defined]
                except Exception:
                    subprocess.Popen(["explorer", target])
            else:
                subprocess.Popen(["xdg-open", target])
            self.send_json({"ok": True, "path": target})
            return

        self.send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)


def find_free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def stop_previous_instance() -> None:
    """若已有旧版 screen-annotator 在运行，先优雅结束，避免旧进程一直占着 18765 端口。"""
    stop_pid_file(HUD_PID_FILE)
    stop_pid_file(PID_FILE)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def main() -> None:
    global _SERVER_URL
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="屏幕批注助手本地服务")
    parser.add_argument("--port", type=int, default=18765, help="监听端口（默认 18765，占用时自动切换）")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    parser.add_argument("--no-hud", action="store_true", help="不自动启动全局悬浮窗")
    args = parser.parse_args()

    ensure_dirs()
    stop_previous_instance()
    port = find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    _SERVER_URL = url
    server = ReusableThreadingHTTPServer(("127.0.0.1", port), AnnotatorHandler)
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    # 后台预热极速离线语音模型 + macOS 缓存麦克风索引（开录零延迟）
    if platform.system() == "Darwin":
        threading.Thread(target=detect_avfoundation_mic, daemon=True).start()
    threading.Thread(target=preload_asr_bg, daemon=True).start()

    print(f"SCREEN_ANNOTATOR_URL={url}", flush=True)
    print(f"屏幕批注助手已启动：{url} (PID {os.getpid()})", flush=True)
    print(f"保存目录：{DATA_ROOT}", flush=True)

    if platform.system() in ("Darwin", "Windows") and not args.no_hud:
        ok, msg = launch_floating_hud(url)
        print(f"悬浮窗状态：{msg}", flush=True)

    if args.open:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务。")
    finally:
        server.server_close()
        stop_pid_file(HUD_PID_FILE)
        try:
            if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
