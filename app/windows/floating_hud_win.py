#!/usr/bin/env python3
"""
Antigravity 屏幕批注助手 - Windows 10/11 原生级轻量悬浮窗与全屏画板
特性：
- Edge WebView2 (pywebview) 无边框置顶胶囊 (210x44) 与窄侧栏对话窗 (272x486)，复用共享 hud.html
- Win10/11 原生真圆角裁切 + 高 DPI (Per-Monitor DPI Aware) 像素级对齐 + 系统托盘驻留
- 独立子进程驱动区域框选截屏与全屏屏幕直接画箭头/画笔/矩形/圆/编号画板（零 GUI 线程冲突）
- 2x 超采样抗锯齿标注合成 + 智能上下文扩充裁剪 + 绕过系统代理直传本地服务
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

CAPSULE_SIZE = (210, 44)
EXPANDED_SIZE = (272, 486)

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def enable_dpi_awareness() -> None:
    """开启 Windows Per-Monitor 高分屏 DPI 感知，防止 125%/150%/200% 缩放下截图与画笔错位。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_cursor_pos() -> tuple[int, int]:
    if sys.platform != "win32":
        return (0, 0)
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def get_active_monitor_rect() -> dict[str, int]:
    """获取当前鼠标所在显示器的物理像素区域（供 mss 抓取与全屏覆盖层对齐）。"""
    import mss
    cx, cy = get_cursor_pos()
    with mss.mss() as sct:
        monitors = sct.monitors[1:] if len(sct.monitors) > 1 else sct.monitors
        for mon in monitors:
            if (
                mon["left"] <= cx < mon["left"] + mon["width"]
                and mon["top"] <= cy < mon["top"] + mon["height"]
            ):
                return dict(mon)
        return dict(monitors[0])


def get_primary_work_area() -> tuple[int, int, int, int]:
    """返回主屏工作区（排除任务栏）(left, top, right, bottom)。"""
    if sys.platform != "win32":
        return (0, 0, 1440, 900)
    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]
    rect = RECT()
    SPI_GETWORKAREA = 0x0030
    if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    w = ctypes.windll.user32.GetSystemMetrics(0)
    h = ctypes.windll.user32.GetSystemMetrics(1)
    return (0, 0, int(w), int(h))


def set_clipboard_text(text: str) -> None:
    """纯 Win32 Unicode 剪贴板写入（零依赖、不闪黑框）。"""
    if sys.platform != "win32":
        return
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    data = (text + "\x00").encode("utf-16-le")
    if not user32.OpenClipboard(0):
        return
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(hmem)
        user32.SetClipboardData(CF_UNICODETEXT, hmem)
    finally:
        user32.CloseClipboard()


def upload_png_bytes(server_url: str, png_bytes: bytes, source: str = "floating_hud") -> tuple[bool, str]:
    """无代理直连本地后端上传截图 PNG。"""
    url = server_url.rstrip("/") + "/api/inbox"
    payload = json.dumps(
        {
            "data_url": "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii"),
            "source": source,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=15) as resp:
            if 200 <= resp.status < 300:
                return True, ""
            return False, f"保存截图失败 (HTTP {resp.status})"
    except Exception as exc:
        return False, f"上传截图失败：{exc}"


def compute_smart_crop_box(
    strokes: list[dict[str, Any]],
    screen_w: int,
    screen_h: int,
) -> tuple[int, int, int, int]:
    """根据所有画笔笔触计算智能上下文裁剪区域 (x1, y1, x2, y2)，与 macOS 端算法保持一致。"""
    if not strokes:
        return (0, 0, screen_w, screen_h)

    min_x, min_y = float("inf"), float("inf")
    max_x, max_y = float("-inf"), float("-inf")

    def include(x: float, y: float, pad: float = 20.0) -> None:
        nonlocal min_x, min_y, max_x, max_y
        min_x = min(min_x, x - pad)
        min_y = min(min_y, y - pad)
        max_x = max(max_x, x + pad)
        max_y = max(max_y, y + pad)

    for s in strokes:
        if s.get("tool") == "pen":
            for px, py in s.get("points", []):
                include(px, py)
        else:
            sx, sy = s.get("start", (0, 0))
            ex, ey = s.get("end", (sx, sy))
            include(sx, sy)
            include(ex, ey)

    if min_x >= max_x or min_y >= max_y:
        return (0, 0, screen_w, screen_h)

    pad_x, pad_y = 220.0, 180.0
    x1, y1 = min_x - pad_x, min_y - pad_y
    x2, y2 = max_x + pad_x, max_y + pad_y

    if (x2 - x1) < 460:
        d = (460 - (x2 - x1)) / 2.0
        x1 -= d
        x2 += d
    if (y2 - y1) < 320:
        d = (320 - (y2 - y1)) / 2.0
        y1 -= d
        y2 += d

    ix1 = max(0, int(round(x1)))
    iy1 = max(0, int(round(y1)))
    ix2 = min(screen_w, int(round(x2)))
    iy2 = min(screen_h, int(round(y2)))

    if (ix2 - ix1) < 40 or (iy2 - iy1) < 40:
        return (0, 0, screen_w, screen_h)
    return (ix1, iy1, ix2, iy2)


def render_strokes_on_image(base_img: Any, strokes: list[dict[str, Any]], crop_box: tuple[int, int, int, int]) -> bytes:
    """在裁剪区域上使用 2x 超采样抗锯齿绘制所有箭头、画笔、框、圆和编号圆标，返回高清 PNG 字节。"""
    from PIL import Image, ImageDraw, ImageFont

    x1, y1, x2, y2 = crop_box
    cropped = base_img.crop((x1, y1, x2, y2)).convert("RGBA")
    cw, ch = cropped.size

    scale = 2
    overlay = Image.new("RGBA", (cw * scale, ch * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def pt(p: tuple[float, float]) -> tuple[float, float]:
        return ((p[0] - x1) * scale, (p[1] - y1) * scale)

    def hex_to_rgba(hx: str, alpha: int = 255) -> tuple[int, int, int, int]:
        hx = hx.lstrip("#")
        if len(hx) == 6:
            return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), alpha)
        return (245, 66, 66, alpha)

    def load_badge_font(px: int) -> Any:
        for fname in ("segoeuib.ttf", "arialbd.ttf", "msyhbd.ttc", "DejaVuSans-Bold.ttf"):
            try:
                return ImageFont.truetype(fname, px)
            except Exception:
                continue
        return ImageFont.load_default()

    badge_font = load_badge_font(13 * scale)

    for s in strokes:
        tool = s.get("tool", "arrow")
        color = hex_to_rgba(str(s.get("color", "#f54242")))
        shadow = (0, 0, 0, 110)
        lw = max(2, int(round(float(s.get("lineWidth", 3.8)) * scale)))

        if tool == "pen":
            raw_pts = s.get("points", [])
            pts = [pt(p) for p in raw_pts]
            if len(pts) > 1:
                sh_pts = [(p[0], p[1] + 2) for p in pts]
                draw.line(sh_pts, fill=shadow, width=lw + 2, joint="curve")
                draw.line(pts, fill=color, width=lw, joint="curve")
            elif len(pts) == 1:
                px, py = pts[0]
                r = lw / 2
                draw.ellipse((px - r, py - r, px + r, py + r), fill=color)

        elif tool == "rect":
            sx, sy = pt(s["start"])
            ex, ey = pt(s["end"])
            box = (min(sx, ex), min(sy, ey), max(sx, ex), max(sy, ey))
            sh_box = (box[0], box[1] + 2, box[2], box[3] + 2)
            draw.rounded_rectangle(sh_box, radius=6 * scale, outline=shadow, width=lw + 2)
            draw.rounded_rectangle(box, radius=6 * scale, outline=color, width=lw)

        elif tool == "circle":
            sx, sy = pt(s["start"])
            ex, ey = pt(s["end"])
            box = (min(sx, ex), min(sy, ey), max(sx, ex), max(sy, ey))
            sh_box = (box[0], box[1] + 2, box[2], box[3] + 2)
            draw.ellipse(sh_box, outline=shadow, width=lw + 2)
            draw.ellipse(box, outline=color, width=lw)

        elif tool == "arrow":
            sx, sy = pt(s["start"])
            ex, ey = pt(s["end"])
            dx, dy = ex - sx, ey - sy
            dist = math.hypot(dx, dy)
            if dist < 4:
                continue
            angle = math.atan2(dy, dx)
            head_len = max(16 * scale, lw * 4.2)
            head_angle = math.pi / 6.5
            line_end = (ex - math.cos(angle) * (head_len * 0.55), ey - math.sin(angle) * (head_len * 0.55))
            p1 = (ex - head_len * math.cos(angle - head_angle), ey - head_len * math.sin(angle - head_angle))
            p2 = (ex - head_len * math.cos(angle + head_angle), ey - head_len * math.sin(angle + head_angle))

            # 柔和投影
            draw.line([(sx, sy + 2), (line_end[0], line_end[1] + 2)], fill=shadow, width=lw + 2)
            draw.polygon([(ex, ey + 2), (p1[0], p1[1] + 2), (p2[0], p2[1] + 2)], fill=shadow)
            # 箭头主体
            draw.line([(sx, sy), line_end], fill=color, width=lw)
            draw.polygon([(ex, ey), p1, p2], fill=color)

        elif tool == "badge":
            cx, cy = pt(s["start"])
            r = 14 * scale
            draw.ellipse((cx - r, cy - r + 2, cx + r, cy + r + 2), fill=shadow)
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color, outline=(255, 255, 255, 255), width=2 * scale)
            num_txt = str(s.get("badgeNumber", 1))
            bbox = draw.textbbox((0, 0), num_txt, font=badge_font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.text((cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1]), num_txt, fill=(255, 255, 255, 255), font=badge_font)

    resampler = getattr(Image, "Resampling", Image).LANCZOS
    overlay_smooth = overlay.resize((cw, ch), resampler)
    composed = Image.alpha_composite(cropped, overlay_smooth).convert("RGB")
    buf = io.BytesIO()
    composed.save(buf, format="PNG")
    return buf.getvalue()


# ==============================================================================
# 模式 1：Windows 区域框选截屏覆盖层（独立子进程，零线程冲突）
# ==============================================================================

def run_region_capture_mode(server_url: str) -> int:
    enable_dpi_awareness()
    import mss
    import tkinter as tk
    from PIL import Image, ImageEnhance, ImageTk

    mon = get_active_monitor_rect()
    with mss.mss() as sct:
        shot = sct.grab(mon)
        raw_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    dim_img = ImageEnhance.Brightness(raw_img).enhance(0.55)
    w, h = raw_img.size

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"{w}x{h}+{mon['left']}+{mon['top']}")
    root.configure(cursor="crosshair")

    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0, bd=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)

    tk_dim = ImageTk.PhotoImage(dim_img)
    canvas.create_image(0, 0, anchor="nw", image=tk_dim)

    hint_bg = canvas.create_rectangle(w // 2 - 175, 24, w // 2 + 175, 56, fill="#11141c", outline="#4b5563", width=1)
    hint_txt = canvas.create_text(
        w // 2,
        40,
        text="按住左键框选区域截图 · Esc 取消",
        fill="#f3f4f6",
        font=("Microsoft YaHei UI", 10, "bold"),
    )

    state: dict[str, Any] = {
        "start": None,
        "rect_id": None,
        "crop_tk": None,
        "crop_img_id": None,
        "size_txt_id": None,
        "result_box": None,
    }

    def on_down(event: Any) -> None:
        state["start"] = (event.x, event.y)
        canvas.delete(hint_bg)
        canvas.delete(hint_txt)

    def on_drag(event: Any) -> None:
        if not state["start"]:
            return
        sx, sy = state["start"]
        ex, ey = max(0, min(w, event.x)), max(0, min(h, event.y))
        x1, y1, x2, y2 = min(sx, ex), min(sy, ey), max(sx, ex), max(sy, ey)
        if x2 - x1 < 2 or y2 - y1 < 2:
            return
        if state["crop_img_id"]:
            canvas.delete(state["crop_img_id"])
        if state["rect_id"]:
            canvas.delete(state["rect_id"])
        if state["size_txt_id"]:
            canvas.delete(state["size_txt_id"])

        part = raw_img.crop((x1, y1, x2, y2))
        state["crop_tk"] = ImageTk.PhotoImage(part)
        state["crop_img_id"] = canvas.create_image(x1, y1, anchor="nw", image=state["crop_tk"])
        state["rect_id"] = canvas.create_rectangle(x1, y1, x2, y2, outline="#60a5fa", width=2)
        state["size_txt_id"] = canvas.create_text(
            x1 + 4,
            max(14, y1 - 12),
            anchor="w",
            text=f"{x2 - x1} × {y2 - y1}",
            fill="#ffffff",
            font=("Segoe UI", 9, "bold"),
        )

    def on_up(event: Any) -> None:
        if not state["start"]:
            return
        sx, sy = state["start"]
        ex, ey = max(0, min(w, event.x)), max(0, min(h, event.y))
        x1, y1, x2, y2 = min(sx, ex), min(sy, ey), max(sx, ex), max(sy, ey)
        if (x2 - x1) >= 8 and (y2 - y1) >= 8:
            state["result_box"] = (x1, y1, x2, y2)
        root.destroy()

    def on_cancel(_event: Any = None) -> None:
        state["result_box"] = None
        root.destroy()

    canvas.bind("<ButtonPress-1>", on_down)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_up)
    root.bind("<Escape>", on_cancel)
    root.bind("<ButtonPress-3>", on_cancel)
    root.focus_force()
    root.mainloop()

    box = state["result_box"]
    if not box:
        return 2  # 用户取消

    cropped = raw_img.crop(box)
    buf = io.BytesIO()
    cropped.save(buf, format="PNG")
    ok, err = upload_png_bytes(server_url, buf.getvalue())
    if not ok:
        sys.stderr.write(err + "\n")
        return 1
    return 0


# ==============================================================================
# 模式 2：Windows 全屏所见即所得透明画板（箭头/画笔/矩形/圆/编号）
# ==============================================================================

def run_draw_overlay_mode(server_url: str) -> int:
    enable_dpi_awareness()
    import mss
    import tkinter as tk
    from PIL import Image, ImageTk

    mon = get_active_monitor_rect()
    with mss.mss() as sct:
        shot = sct.grab(mon)
        raw_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    w, h = raw_img.size

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"{w}x{h}+{mon['left']}+{mon['top']}")

    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0, bd=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)

    tk_bg = ImageTk.PhotoImage(raw_img)
    canvas.create_image(0, 0, anchor="nw", image=tk_bg)

    COLORS = ["#f54242", "#fa9124", "#3b8cfa", "#1fc780"]
    TOOLS = [
        ("arrow", "↗ 箭头"),
        ("pen", "✎ 画笔"),
        ("rect", "▭ 框"),
        ("circle", "◯ 圆"),
        ("badge", "① 标"),
    ]

    state: dict[str, Any] = {
        "tool": "arrow",
        "color": COLORS[0],
        "lineWidth": 3.8,
        "strokes": [],
        "current": None,
        "accepted": False,
        "tool_btns": {},
        "color_btns": [],
    }

    def redraw() -> None:
        canvas.delete("stroke")
        all_strokes = list(state["strokes"])
        if state["current"] is not None:
            all_strokes.append(state["current"])
        for s in all_strokes:
            t = s["tool"]
            col = s["color"]
            lw = s["lineWidth"]
            if t == "pen":
                pts = s.get("points", [])
                if len(pts) > 1:
                    flat = [coord for p in pts for coord in p]
                    canvas.create_line(*flat, fill=col, width=lw, capstyle=tk.ROUND, joinstyle=tk.ROUND, smooth=True, tags="stroke")
                elif len(pts) == 1:
                    px, py = pts[0]
                    r = lw / 2
                    canvas.create_oval(px - r, py - r, px + r, py + r, fill=col, outline=col, tags="stroke")
            elif t == "rect":
                sx, sy = s["start"]
                ex, ey = s["end"]
                canvas.create_rectangle(sx, sy, ex, ey, outline=col, width=lw, tags="stroke")
            elif t == "circle":
                sx, sy = s["start"]
                ex, ey = s["end"]
                canvas.create_oval(sx, sy, ex, ey, outline=col, width=lw, tags="stroke")
            elif t == "arrow":
                sx, sy = s["start"]
                ex, ey = s["end"]
                if math.hypot(ex - sx, ey - sy) >= 2:
                    canvas.create_line(
                        sx, sy, ex, ey,
                        fill=col,
                        width=lw,
                        arrow=tk.LAST,
                        arrowshape=(16, 20, 7),
                        capstyle=tk.ROUND,
                        tags="stroke",
                    )
            elif t == "badge":
                cx, cy = s["start"]
                r = 14
                canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="#ffffff", width=2, tags="stroke")
                canvas.create_text(
                    cx, cy,
                    text=str(s.get("badgeNumber", 1)),
                    fill="#ffffff",
                    font=("Segoe UI", 10, "bold"),
                    tags="stroke",
                )

    def select_tool(t: str) -> None:
        state["tool"] = t
        for tid, btn in state["tool_btns"].items():
            btn.configure(bg="#3b82f6" if tid == t else "#252936")

    def select_color(idx: int) -> None:
        state["color"] = COLORS[idx]
        for i, btn in enumerate(state["color_btns"]):
            btn.configure(highlightthickness=2 if i == idx else 0)

    def do_undo(_event: Any = None) -> None:
        if state["strokes"]:
            state["strokes"].pop()
            redraw()

    def do_clear() -> None:
        state["strokes"].clear()
        state["current"] = None
        redraw()

    def do_finish(_event: Any = None) -> None:
        state["accepted"] = True
        root.destroy()

    def do_cancel(_event: Any = None) -> None:
        state["accepted"] = False
        root.destroy()

    # 顶部高对比深色悬浮工具条（光标普通箭头/按钮小手，绝不透传误画）
    toolbar = tk.Frame(
        root,
        bg="#141621",
        highlightbackground="#4b5563",
        highlightthickness=1,
        padx=8,
        pady=5,
        cursor="arrow",
    )

    for tid, label in TOOLS:
        b = tk.Button(
            toolbar,
            text=label,
            command=lambda x=tid: select_tool(x),
            bg="#3b82f6" if tid == "arrow" else "#252936",
            fg="#ffffff",
            activebackground="#2563eb",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=8,
            pady=3,
            font=("Microsoft YaHei UI", 9, "bold"),
            cursor="hand2",
        )
        b.pack(side="left", padx=2)
        state["tool_btns"][tid] = b

    tk.Frame(toolbar, width=1, height=20, bg="#374151").pack(side="left", padx=6)

    for idx, col in enumerate(COLORS):
        cb = tk.Button(
            toolbar,
            text="",
            width=2,
            height=1,
            bg=col,
            activebackground=col,
            relief="flat",
            bd=0,
            highlightbackground="#ffffff",
            highlightcolor="#ffffff",
            highlightthickness=2 if idx == 0 else 0,
            cursor="hand2",
            command=lambda i=idx: select_color(i),
        )
        cb.pack(side="left", padx=2)
        state["color_btns"].append(cb)

    tk.Frame(toolbar, width=1, height=20, bg="#374151").pack(side="left", padx=6)

    for txt, cmd, bg_col in [
        ("↩", do_undo, "#252936"),
        ("清空", do_clear, "#252936"),
        ("✓ 完成并提问", do_finish, "#10b981"),
        ("✕", do_cancel, "#252936"),
    ]:
        b = tk.Button(
            toolbar,
            text=txt,
            command=cmd,
            bg=bg_col,
            fg="#ffffff",
            activebackground=bg_col,
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=9 if len(txt) > 2 else 7,
            pady=3,
            font=("Microsoft YaHei UI", 9, "bold"),
            cursor="hand2",
        )
        b.pack(side="left", padx=2)

    toolbar.place(relx=0.5, y=28, anchor="n")

    def on_down(event: Any) -> None:
        pt = (float(event.x), float(event.y))
        if state["tool"] == "badge":
            max_n = max((s.get("badgeNumber", 0) for s in state["strokes"] if s["tool"] == "badge"), default=0)
            state["strokes"].append({
                "tool": "badge",
                "color": state["color"],
                "lineWidth": state["lineWidth"],
                "start": pt,
                "end": pt,
                "badgeNumber": max_n + 1,
            })
            redraw()
            return
        state["current"] = {
            "tool": state["tool"],
            "color": state["color"],
            "lineWidth": state["lineWidth"],
            "start": pt,
            "end": pt,
            "points": [pt],
        }
        redraw()

    def on_drag(event: Any) -> None:
        cur = state["current"]
        if cur is None:
            return
        pt = (float(event.x), float(event.y))
        cur["end"] = pt
        if cur["tool"] == "pen":
            cur["points"].append(pt)
        redraw()

    def on_up(event: Any) -> None:
        cur = state["current"]
        if cur is None:
            return
        pt = (float(event.x), float(event.y))
        cur["end"] = pt
        if cur["tool"] == "pen":
            cur["points"].append(pt)
        state["strokes"].append(cur)
        state["current"] = None
        redraw()

    canvas.bind("<ButtonPress-1>", on_down)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_up)
    root.bind("<Escape>", do_cancel)
    root.bind("<Return>", do_finish)
    root.bind("<Control-z>", do_undo)
    root.bind("<Control-Z>", do_undo)
    root.bind("a", lambda _e: select_tool("arrow"))
    root.bind("p", lambda _e: select_tool("pen"))
    root.bind("r", lambda _e: select_tool("rect"))
    root.bind("o", lambda _e: select_tool("circle"))
    root.bind("m", lambda _e: select_tool("badge"))

    root.focus_force()
    root.mainloop()

    if not state["accepted"]:
        return 2  # 用户取消

    crop_box = compute_smart_crop_box(state["strokes"], w, h)
    png_bytes = render_strokes_on_image(raw_img, state["strokes"], crop_box)
    ok, err = upload_png_bytes(server_url, png_bytes)
    if not ok:
        sys.stderr.write(err + "\n")
        return 1
    return 0


# ==============================================================================
# 模式 3：暗色极简弹出菜单（避免受 44px 胶囊高度裁剪）
# ==============================================================================

def run_popup_menu_mode(x: int, y: int) -> int:
    enable_dpi_awareness()
    import tkinter as tk

    chosen = {"action": ""}
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg="#181b24")

    frame = tk.Frame(root, bg="#181b24", highlightbackground="#3f4656", highlightthickness=1, padx=5, pady=5)
    frame.pack(fill="both", expand=True)

    items = [
        ("全屏截图", "capture_full"),
        ("屏幕直接画箭头 / 圈画", "open_annotator"),
        ("清空开启新对话", "new_chat"),
        ("---", ""),
        ("打开完整网页工作台", "open_workbench"),
        ("藏到右下角托盘", "hide"),
    ]

    def pick(act: str) -> None:
        chosen["action"] = act
        root.destroy()

    for label, act in items:
        if label == "---":
            tk.Frame(frame, height=1, bg="#2c3140").pack(fill="x", padx=4, pady=3)
            continue
        btn = tk.Button(
            frame,
            text=label,
            anchor="w",
            command=lambda a=act: pick(a),
            bg="#181b24",
            fg="#f3f4f6",
            activebackground="#2d3344",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=10,
            pady=5,
            width=20,
            font=("Microsoft YaHei UI", 9),
            cursor="hand2",
        )
        btn.pack(fill="x")

    root.update_idletasks()
    mw, mh = root.winfo_reqwidth(), root.winfo_reqheight()
    wl, wt, wr, wb = get_primary_work_area()
    px = max(wl + 8, min(x - mw + 24, wr - mw - 8))
    py = max(wt + 8, min(y + 6, wb - mh - 8))
    root.geometry(f"{mw}x{mh}+{px}+{py}")

    root.bind("<Escape>", lambda _e: root.destroy())
    root.bind("<FocusOut>", lambda _e: root.destroy())
    root.focus_force()
    root.mainloop()

    if chosen["action"]:
        print(chosen["action"], flush=True)
        return 0
    return 2


# ==============================================================================
# 模式 4（默认）：Windows 主悬浮窗宿主（Edge WebView2 + Win32 原生特性 + 托盘）
# ==============================================================================

class WindowsHUDApp:
    def __init__(self, server_url: str) -> None:
        self.server_url = server_url.rstrip("/")
        self.window: Any = None
        self.hwnd: int = 0
        self.expanded = False
        self.is_capturing = False
        self.tray_icon: Any = None
        self._lock = threading.Lock()
        self._script_path = str(Path(__file__).resolve())

    # ---- Win32 底层窗口增强（真圆角、工具窗隐任务栏、无闪拖拽） ----

    def _find_hwnd(self) -> int:
        if self.hwnd:
            return self.hwnd
        if sys.platform != "win32":
            return 0
        # pywebview 原生标题查找
        hwnd = ctypes.windll.user32.FindWindowW(None, "AntigravityHUDWin")
        if hwnd:
            self.hwnd = int(hwnd)
        return self.hwnd

    def _get_dpi_scale(self, hwnd: int) -> float:
        if sys.platform != "win32" or not hwnd:
            return 1.0
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
            if dpi > 0:
                return dpi / 96.0
        except Exception:
            pass
        return 1.0

    def _apply_win32_style(self, radius_logical: int) -> None:
        if sys.platform != "win32":
            return
        hwnd = self._find_hwnd()
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        # 1. 设为工具窗口（不在底部任务栏占坑，同时保持置顶）
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_ex = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if new_ex != ex_style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)

        # 2. Win11 原生圆角属性（DWMWCP_ROUND = 2）
        try:
            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref)
            )
        except Exception:
            pass

        # 3. 精确窗口圆角裁切区域（兼容 Win10 与 Win11，杜绝四角白边）
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        rect = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            pw = max(1, rect.right - rect.left)
            ph = max(1, rect.bottom - rect.top)
            scale = self._get_dpi_scale(hwnd)
            r = max(4, int(round(radius_logical * scale)))
            rgn = gdi32.CreateRoundRectRgn(0, 0, pw + 1, ph + 1, r * 2, r * 2)
            if rgn:
                user32.SetWindowRgn(hwnd, rgn, True)

    def _begin_native_drag(self) -> None:
        if sys.platform != "win32":
            return
        hwnd = self._find_hwnd()
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        user32.ReleaseCapture()
        user32.SendMessageW(hwnd, 0x00A1, 2, 0)  # WM_NCLBUTTONDOWN, HTCAPTION

    # ---- JS <-> Python 桥接 API ----

    def handle_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "drag":
            threading.Thread(target=self._begin_native_drag, daemon=True).start()
        elif action == "resize":
            self.resize_hud(bool(payload.get("expanded", False)))
        elif action == "capture":
            mode = str(payload.get("mode", "region"))
            threading.Thread(target=self.perform_capture, args=(mode,), daemon=True).start()
        elif action == "openAnnotator":
            threading.Thread(target=self.open_draw_overlay, daemon=True).start()
        elif action == "showMenu":
            threading.Thread(target=self.show_more_menu, daemon=True).start()
        elif action == "hide":
            self.hide_window()
        elif action == "copy":
            txt = str(payload.get("text", ""))
            set_clipboard_text(txt)
        return {"ok": True}

    def show_window(self) -> None:
        if self.window:
            try:
                self.window.show()
                self._apply_win32_style(16 if self.expanded else 22)
            except Exception:
                pass

    def hide_window(self) -> None:
        if self.window:
            try:
                self.window.hide()
            except Exception:
                pass

    def resize_hud(self, expanded: bool) -> None:
        if not self.window:
            return
        self.expanded = expanded
        tw, th = EXPANDED_SIZE if expanded else CAPSULE_SIZE
        try:
            old_x, old_y = int(self.window.x), int(self.window.y)
            old_w = int(self.window.width)
            wl, wt, wr, wb = get_primary_work_area()
            # 锚定右上角向左下展开/收起，与 macOS 习惯一致
            right_edge = old_x + old_w
            new_x = max(wl + 12, min(right_edge - tw, wr - tw - 12))
            new_y = max(wt + 12, min(old_y, wb - th - 12))
            self.window.resize(tw, th)
            self.window.move(new_x, new_y)
            threading.Timer(0.06, lambda: self._apply_win32_style(16 if expanded else 22)).start()
        except Exception:
            pass

    def notify_capture_result(self, ok: bool, message: str = "") -> None:
        self.is_capturing = False
        self.show_window()
        if not self.window:
            return
        msg_json = json.dumps(message, ensure_ascii=False)
        ok_js = "true" if ok else "false"
        js = f"window.onNativeCaptureDone && window.onNativeCaptureDone({ok_js}, {msg_json});"
        try:
            self.window.evaluate_js(js)
        except Exception:
            pass

    def _spawn_helper(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run(
            [sys.executable, self._script_path, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

    def perform_capture(self, mode: str = "region") -> None:
        with self._lock:
            if self.is_capturing:
                return
            self.is_capturing = True

        self.hide_window()
        time.sleep(0.14)

        try:
            if mode == "full":
                import mss
                from PIL import Image

                mon = get_active_monitor_rect()
                with mss.mss() as sct:
                    shot = sct.grab(mon)
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                ok, err = upload_png_bytes(self.server_url, buf.getvalue())
                self.notify_capture_result(ok, err)
            else:
                res = self._spawn_helper(["--mode", "region", "--server", self.server_url])
                if res.returncode == 0:
                    self.notify_capture_result(True, "")
                elif res.returncode == 2:
                    self.notify_capture_result(False, "已取消截图")
                else:
                    self.notify_capture_result(False, (res.stderr or "区域截图失败").strip()[:120])
        except Exception as exc:
            self.notify_capture_result(False, f"截图失败：{exc}")

    def open_draw_overlay(self) -> None:
        with self._lock:
            if self.is_capturing:
                return
            self.is_capturing = True

        self.hide_window()
        time.sleep(0.10)

        try:
            res = self._spawn_helper(["--mode", "overlay", "--server", self.server_url])
            if res.returncode == 0:
                self.notify_capture_result(True, "")
            elif res.returncode == 2:
                self.notify_capture_result(False, "")
            else:
                self.notify_capture_result(False, (res.stderr or "画板标注失败").strip()[:120])
        except Exception as exc:
            self.notify_capture_result(False, f"打开画板失败：{exc}")

    def show_more_menu(self) -> None:
        cx, cy = get_cursor_pos()
        try:
            res = self._spawn_helper(["--mode", "menu", "--x", str(cx), "--y", str(cy)])
            act = (res.stdout or "").strip()
        except Exception:
            act = ""
        if act == "capture_full":
            self.perform_capture("full")
        elif act == "open_annotator":
            self.open_draw_overlay()
        elif act == "new_chat":
            if self.window:
                try:
                    self.window.evaluate_js("window.onNativeNewChat && window.onNativeNewChat();")
                except Exception:
                    pass
        elif act == "open_workbench":
            webbrowser.open(self.server_url)
        elif act == "hide":
            self.hide_window()

    def _start_tray_icon(self) -> None:
        try:
            import pystray
            from PIL import Image, ImageDraw
        except Exception:
            return

        # 实时绘制蓝绿圆角托盘图标
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((4, 4, 60, 60), radius=16, fill=(24, 29, 44, 255), outline=(96, 165, 250, 255), width=3)
        d.ellipse((20, 20, 44, 44), fill=(52, 211, 153, 255))

        def on_quit(_icon: Any, _item: Any) -> None:
            try:
                _icon.stop()
            except Exception:
                pass
            if self.window:
                try:
                    self.window.destroy()
                except Exception:
                    pass
            os._exit(0)

        menu = pystray.Menu(
            pystray.MenuItem("显示小浮窗", lambda _i, _it: self.show_window(), default=True),
            pystray.MenuItem("隐藏小浮窗", lambda _i, _it: self.hide_window()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("区域截图", lambda _i, _it: threading.Thread(target=self.perform_capture, args=("region",), daemon=True).start()),
            pystray.MenuItem("全屏截图", lambda _i, _it: threading.Thread(target=self.perform_capture, args=("full",), daemon=True).start()),
            pystray.MenuItem("屏幕直接画箭头 / 圈画", lambda _i, _it: threading.Thread(target=self.open_draw_overlay, daemon=True).start()),
            pystray.MenuItem("打开完整网页工作台", lambda _i, _it: webbrowser.open(self.server_url)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", on_quit),
        )
        self.tray_icon = pystray.Icon("antigravity_hud", img, "Antigravity 屏幕批注小浮窗", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def run(self) -> None:
        enable_dpi_awareness()
        import webview

        wl, wt, wr, _wb = get_primary_work_area()
        init_x = max(wl + 12, wr - CAPSULE_SIZE[0] - 24)
        init_y = wt + 20

        self.window = webview.create_window(
            title="AntigravityHUDWin",
            url=f"{self.server_url}/hud",
            js_api=self,
            width=CAPSULE_SIZE[0],
            height=CAPSULE_SIZE[1],
            x=init_x,
            y=init_y,
            frameless=True,
            easy_drag=False,
            on_top=True,
            resizable=False,
            background_color="#12141c",
        )

        def on_shown() -> None:
            time.sleep(0.15)
            self._apply_win32_style(22)
            self._start_tray_icon()

        self.window.events.shown += on_shown
        # 优先 Edge WebView2（Windows 10/11 原生内置）
        webview.start(gui="edgechromium", debug=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="Antigravity 屏幕批注 Windows 悬浮窗与透明画板")
    parser.add_argument("server_url", nargs="?", default="http://127.0.0.1:18765", help="本地服务地址")
    parser.add_argument("--mode", choices=["hud", "region", "overlay", "menu"], default="hud")
    parser.add_argument("--server", default="", help="覆盖本地服务地址")
    parser.add_argument("--x", type=int, default=0)
    parser.add_argument("--y", type=int, default=0)
    args = parser.parse_args()

    url = (args.server or args.server_url).rstrip("/")

    if args.mode == "region":
        return run_region_capture_mode(url)
    if args.mode == "overlay":
        return run_draw_overlay_mode(url)
    if args.mode == "menu":
        return run_popup_menu_mode(args.x, args.y)

    app = WindowsHUDApp(url)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
