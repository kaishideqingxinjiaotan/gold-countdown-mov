#!/usr/bin/env python3
"""Golden transparent countdown overlay -> MOV (ProRes 4444 with alpha).

Format: MM:SS:CC  (CC = hundredths of a second, 00-99; called "milliseconds" in the brief)
Cycle : 59:59:99 -> ... -> 00:00:00 -> 59:59:99
Motion: whole group pulses (scales 1.00 -> 1.20 -> 1.00) on every whole-second tick.

The artwork is rebuilt from scratch on a fully transparent RGBA canvas, so only the
bevelled gold digits, separators and their soft shadow contain non-zero alpha.
"""
from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT_DEFAULT = HERE / "fonts" / "BarlowSemiCondensed-ExtraBold.ttf"
TOTAL_CS = 60 * 60 * 100  # 360000 display steps: 59:59:99 ... 00:00:00

# ---------------------------------------------------------------------------
# Style / geometry (base canvas 1600x360)
# ---------------------------------------------------------------------------
STYLE = dict(
    font_size=300,
    digit_tracking=22,
    dot_w=52,
    dot_h=62,
    dot_gap=24,
    dot_radius=10,
    dot_bottom=289,
    depth=12,
    depth_dx=0.30,
    outline=3,
    outline_alpha=0.92,
    shadow_dx=3,
    shadow_dy=7,
    shadow_blur=5.5,
    shadow_alpha=0.44,
    bevel=4,
    hi_strength=1.25,
    sh_strength=0.90,
    diag_strength=18.0,
)

# top (pale highlight) -> bottom (deep amber)
FACE_STOPS = [
    (0.00, (255, 248, 204)),
    (0.10, (255, 241, 170)),
    (0.30, (254, 226, 124)),
    (0.52, (249, 208, 88)),
    (0.72, (237, 184, 58)),
    (0.88, (213, 150, 39)),
    (1.00, (176, 110, 26)),
]
EXT_STOPS = [
    (0.00, (196, 136, 44)),
    (0.45, (176, 116, 34)),
    (1.00, (130, 80, 22)),
]
OUTLINE_STOPS = [(0.0, (112, 68, 20)), (1.0, (74, 42, 11))]


def shift_mask(arr: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """Translate a float mask by integer pixels, filling with zero."""
    h, w = arr.shape[:2]
    out = np.zeros_like(arr)
    xs0, xs1 = max(0, -dx), min(w, w - dx)
    ys0, ys1 = max(0, -dy), min(h, h - dy)
    if xs1 > xs0 and ys1 > ys0:
        out[ys0 + dy : ys1 + dy, xs0 + dx : xs1 + dx] = arr[ys0:ys1, xs0:xs1]
    return out


def vertical_gradient(h: int, stops, y0: float, y1: float) -> np.ndarray:
    """Return Hx1x3 float32 gradient (0..255) mapped from y0..y1."""
    ys = np.arange(h, dtype=np.float32)
    u = np.clip((ys - y0) / max(1.0, (y1 - y0)), 0.0, 1.0)
    pos = [p for p, _ in stops]
    out = np.zeros((h, 1, 3), np.float32)
    for c in range(3):
        out[:, 0, c] = np.interp(u, pos, [col[c] for _, col in stops])
    return out


def make_gold_tile(mask: np.ndarray, grad_top: float, grad_bottom: float, st: dict) -> Image.Image:
    """Turn a float alpha mask into a bevelled/extruded gold RGBA sprite."""
    h, w = mask.shape
    face = mask.astype(np.float32)

    # extrusion silhouette (down + slightly right)
    ext = np.zeros_like(face)
    for k in range(0, st["depth"] + 1):
        dx = int(round(k * st["depth_dx"]))
        np.maximum(ext, shift_mask(face, dx, k), out=ext)

    # dark contour around extrusion
    ksz = st["outline"] * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksz, ksz))
    outline = cv2.dilate(ext, kernel)
    outline = cv2.GaussianBlur(outline, (0, 0), 0.7)

    # soft drop shadow
    shadow = shift_mask(ext, st["shadow_dx"], st["shadow_dy"])
    shadow = cv2.GaussianBlur(shadow, (0, 0), st["shadow_blur"]) * st["shadow_alpha"]

    grad = vertical_gradient(h, FACE_STOPS, grad_top, grad_bottom)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    diag = (xx / w) * 0.5 + (yy / h) * 0.5 - 0.5
    face_rgb = np.clip(grad + diag[..., None] * st["diag_strength"], 0, 255)

    ext_rgb = np.broadcast_to(vertical_gradient(h, EXT_STOPS, grad_top, grad_bottom), (h, w, 3))
    outline_rgb = np.broadcast_to(
        vertical_gradient(h, OUTLINE_STOPS, grad_top, grad_bottom), (h, w, 3)
    )

    # inner bevel: pale rim on top-left, amber rim on bottom-right
    r = st["bevel"]
    rim_hi = np.clip(face * (1.0 - shift_mask(face, r, r)), 0, 1)
    rim_hi = cv2.GaussianBlur(rim_hi, (0, 0), 1.0)
    rim_sh = np.clip(face * (1.0 - shift_mask(face, -r, -r)), 0, 1)
    rim_sh = cv2.GaussianBlur(rim_sh, (0, 0), 1.2)
    hi_a = np.clip(rim_hi * st["hi_strength"], 0, 0.9)[..., None]
    sh_a = np.clip(rim_sh * st["sh_strength"], 0, 0.75)[..., None]
    hi_col = np.array([255, 252, 230], np.float32)
    sh_col = np.array([130, 78, 20], np.float32)
    face_rgb = face_rgb * (1 - hi_a) + hi_col * hi_a
    face_rgb = face_rgb * (1 - sh_a) + sh_col * sh_a

    # back-to-front premultiplied compositing
    p = np.zeros((h, w, 3), np.float32)
    a_total = np.zeros((h, w), np.float32)

    def add_layer(color: np.ndarray, alpha: np.ndarray) -> None:
        nonlocal p, a_total
        a = np.clip(alpha, 0.0, 1.0)[..., None]
        p = color * a + p * (1.0 - a)
        a_total = a[..., 0] + a_total * (1.0 - a[..., 0])

    add_layer(np.array([42, 24, 6], np.float32), shadow)
    add_layer(outline_rgb, outline * st["outline_alpha"])
    add_layer(ext_rgb, ext)
    add_layer(face_rgb, face)

    rgb = np.zeros_like(p)
    nz = a_total > 1e-4
    rgb[nz] = p[nz] / a_total[nz, None]
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(np.round(a_total * 255.0), 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


class Artwork:
    """Pre-renders gold digit sprites and lays out MM:SS:CC."""

    def __init__(self, width: int, height: int, font_path: Path, sep: str = "dot",
                 st: dict | None = None, scale: float | None = None):
        self.w, self.h = width, height
        self.st = dict(STYLE)
        if st:
            self.st.update(st)
        # scale the artwork proportionally with the canvas height (baseline design 360px)
        k = height / 360.0
        self.k = k
        if scale is not None:
            k *= scale
        s = self.st
        self.font_size = int(round(s["font_size"] * k))
        self.font_path = Path(font_path)
        self.font = ImageFont.truetype(str(self.font_path), self.font_size)
        bbox = self.font.getbbox("0", anchor="ls")  # (x0, top, x1, bottom)
        self.cap_top, self.cap_bottom = bbox[1], bbox[3]
        self.digit_adv = int(round(self.font.getlength("0")))
        self.digit_tracking = int(round(s["digit_tracking"] * k))
        # Fixed-width digit cells: each glyph (including the narrow "1") is centred in
        # its cell, so the clock never jitters horizontally as digits change.
        self.cell_w = self.digit_adv + self.digit_tracking
        self.pad_x = int(round(44 * k))

        # visual centre (digits + extrusion) on the canvas
        glyph_center = (self.cap_top + self.cap_bottom) / 2.0
        self.baseline = int(round(height / 2.0 - glyph_center - s["depth"] * k * 0.20))
        self.grad_top = self.baseline + self.cap_top
        self.grad_bottom = self.baseline + self.cap_bottom

        st_k = dict(s)
        for key in ("depth", "outline", "bevel"):
            st_k[key] = max(1, int(round(s[key] * k)))
        st_k["depth_dx"] = s["depth_dx"]
        for key in ("shadow_dx", "shadow_dy"):
            st_k[key] = max(1, int(round(s[key] * k)))
        for key in ("shadow_blur", "dot_w", "dot_h", "dot_gap", "dot_radius"):
            st_k[key] = s[key] * k
        self.st_k = st_k

        # digits
        tile_w = self.cell_w + 2 * self.pad_x
        self.digit_sprites: list[Image.Image] = []
        for d in "0123456789":
            m = Image.new("L", (tile_w, height), 0)
            ink = self.font.getbbox(d, anchor="ls")
            draw_x = self.pad_x + (self.cell_w - (ink[2] - ink[0])) / 2.0 - ink[0]
            ImageDraw.Draw(m).text((draw_x, self.baseline), d, font=self.font, fill=255, anchor="ls")
            self.digit_sprites.append(
                make_gold_tile(np.asarray(m, np.float32) / 255.0, self.grad_top, self.grad_bottom, st_k)
            )

        # separator(s)
        self.sep = sep
        dot_w = int(round(st_k["dot_w"]))
        dot_h = int(round(st_k["dot_h"]))
        dot_radius = int(round(st_k["dot_radius"]))
        dot_bottom = self.grad_bottom
        dot_top = dot_bottom - dot_h
        dot_tile = Image.new("L", (dot_w + 2 * self.pad_x, height), 0)
        dd = ImageDraw.Draw(dot_tile)
        if sep == "dot":
            dd.rounded_rectangle(
                (self.pad_x, dot_top, self.pad_x + dot_w - 1, dot_bottom),
                radius=dot_radius, fill=255,
            )
        else:  # two-dot colon
            dh = int(round(dot_h * 0.82))
            dw = int(round(dot_w * 0.86))
            x0 = self.pad_x + (dot_w - dw) // 2
            for cyu in (0.28, 0.80):
                cy = int(round(self.grad_top + (self.grad_bottom - self.grad_top) * cyu))
                dd.rounded_rectangle((x0, cy - dh // 2, x0 + dw - 1, cy + dh // 2), radius=dot_radius, fill=255)
        self.dot_sprite = make_gold_tile(
            np.asarray(dot_tile, np.float32) / 255.0,
            max(0, dot_top), min(height, dot_bottom), st_k,
        )

        # layout
        dot_gap = int(round(st_k["dot_gap"]))
        dot_slot_w = dot_gap + dot_w + dot_gap
        self.dot_w_px = dot_slot_w
        self.dot_gap = dot_gap
        total_w = 6 * self.cell_w + 2 * dot_slot_w
        x0 = (width - total_w) // 2
        self.total_w = total_w
        self.digit_x: list[int] = []
        self.dot_x: list[int] = []
        x = 0
        for g in range(3):
            for _ in range(2):
                self.digit_x.append(x0 + x)
                x += self.cell_w
            if g < 2:
                self.dot_x.append(x0 + x + dot_gap)
                x += dot_slot_w
        self.blank = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        self.pad = self.pad_x

    def compose(self, minutes: int, seconds: int, centis: int) -> Image.Image:
        frame = self.blank.copy()
        digits = f"{minutes:02d}{seconds:02d}{centis:02d}"
        px = self.pad
        for i, ch in enumerate(digits):
            frame.alpha_composite(self.digit_sprites[ord(ch) - 48], (self.digit_x[i] - px, 0))
        for dx in self.dot_x:
            frame.alpha_composite(self.dot_sprite, (dx - px, 0))
        return frame


def pulse_scale(age: float) -> float:
    """Reference-matched expansion pulse.

    Ticks at 30 fps: 1.09 -> 1.20 -> 1.10 -> 1.04 -> 1.004 -> 1.00
    Peak +20 %, total duration 150 ms.
    """
    if age < 0:
        return 1.0
    peak_t = 1.0 / 30.0
    decay_t = 7.0 / 60.0
    if age <= peak_t:
        u = age / peak_t
        return 1.09 + 0.11 * (1.0 - (1.0 - u) ** 2)
    if age < peak_t + decay_t:
        u = (age - peak_t) / decay_t
        return 1.0 + 0.20 * (1.0 - u) ** 2
    return 1.0


def scaled_frame(base: Image.Image, scale: float, cx: float, cy: float) -> Image.Image:
    """Scale around (cx, cy) using premultiplied alpha to avoid fringes."""
    if abs(scale - 1.0) < 1e-4:
        return base
    arr = np.asarray(base)
    h, w = arr.shape[:2]
    af = arr[..., 3:4].astype(np.float32) / 255.0
    pm = np.empty((h, w, 4), np.float32)
    pm[..., :3] = arr[..., :3].astype(np.float32) * af
    pm[..., 3] = arr[..., 3].astype(np.float32)
    # cv2.warpAffine applies this as the source->destination (forward) transform.
    m = np.array(
        [[scale, 0.0, cx * (1.0 - scale)],
         [0.0, scale, cy * (1.0 - scale)]],
        np.float32,
    )
    out = cv2.warpAffine(pm, m, (w, h), flags=cv2.INTER_LANCZOS4,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    out = np.clip(out, 0.0, 255.0)
    alpha = out[..., 3]
    res = np.zeros((h, w, 4), np.uint8)
    res[..., 3] = np.clip(np.round(alpha), 0, 255).astype(np.uint8)
    nz = alpha > 0.5
    rgb = out[..., :3]
    res[..., :3][nz] = np.clip(
        np.round(rgb[nz] / (alpha[nz, None] / 255.0)), 0, 255
    ).astype(np.uint8)
    return Image.fromarray(res, "RGBA")


def find_ffmpeg(user_arg: str | None = None) -> str:
    if user_arg:
        return user_arg
    env = os.environ.get("FFMPEG")
    if env and Path(env).exists():
        return env
    local = HERE / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.exists():
        return str(local)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    raise SystemExit("找不到 ffmpeg：请安装 ffmpeg，或用 --ffmpeg 指定路径。")


def build_encoder_cmd(ffmpeg: str, codec: str, width: int, height: int, fps: int,
                      out_path: Path, threads: int, qscale: int) -> list[str]:
    inp = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-stats",
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{width}x{height}", "-r", str(fps),
           "-i", "pipe:0", "-an"]
    if codec == "prores":
        # Apple ProRes 4444 with real 16-bit alpha, BT.709, QuickTime MOV.
        base = inp + [
            "-vf", "scale=out_color_matrix=bt709:out_range=tv",
            "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le",
            "-alpha_bits", "16", "-vendor", "apl0", "-qscale:v", str(qscale),
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-color_range", "tv",
        ]
    elif codec == "qtrle":
        # QuickTime Animation, lossless ARGB with alpha (bigger, classic OBS-friendly).
        base = inp + ["-c:v", "qtrle", "-pix_fmt", "argb", "-r", str(fps)]
    elif codec == "ffv1":
        # Experimental: lossless FFV1 with alpha (smaller, less widely supported in editors).
        base = inp + ["-c:v", "ffv1", "-level", "3", "-g", "1", "-pix_fmt", "bgra"]
    elif codec == "utvideo":
        # Experimental: lossless Ut Video with alpha.
        base = inp + ["-c:v", "utvideo", "-pix_fmt", "gbrap"]
    elif codec == "png":
        # Experimental: PNG-in-MOV, lossless RGBA (large; for archival workflows).
        base = inp + ["-c:v", "png", "-pix_fmt", "rgba", "-compression_level", "9", "-pred", "mixed"]
    else:
        raise SystemExit(f"未知编码: {codec}")
    base += ["-threads", str(threads), "-movflags", "+faststart", "-f", "mov", str(out_path)]
    return base


def fmt_time(cs: int) -> str:
    cs %= TOTAL_CS
    return f"{cs // 6000:02d}:{(cs // 100) % 60:02d}:{cs % 100:02d}"


def parse_start(text: str) -> int:
    parts = [int(p) for p in text.replace(".", ":").split(":")]
    if len(parts) == 2:
        m, s, c = 0, parts[0], parts[1]
    elif len(parts) == 3:
        m, s, c = parts
    else:
        raise argparse.ArgumentTypeError("开始时间格式: MM:SS:CC 或 SS:CC")
    if not (0 <= m <= 59 and 0 <= s <= 59 and 0 <= c <= 99):
        raise argparse.ArgumentTypeError("范围: MM 00-59, SS 00-59, CC 00-99")
    return m * 6000 + s * 100 + c


def main() -> int:
    ap = argparse.ArgumentParser(description="金色透明倒计时 MOV 生成器 (MM:SS:CC)")
    ap.add_argument("--out", required=True, help="输出 .mov 路径")
    ap.add_argument("--width", type=int, default=1600)
    ap.add_argument("--height", type=int, default=360)
    ap.add_argument("--fps", type=int, default=30, choices=[24, 25, 30, 50, 60, 100])
    ap.add_argument("--start", type=parse_start, default="59:59:99", help="开始时间 MM:SS:CC（默认 59:59:99）")
    ap.add_argument("--duration", type=float, default=None, help="秒；省略=完整 59:59:99→00:00:00 循环")
    ap.add_argument("--codec", choices=["prores", "qtrle", "ffv1", "utvideo", "png"], default="prores")
    ap.add_argument("--qscale", type=int, default=9, help="ProRes 量化，越小越清晰/越大文件 (4-31)")
    ap.add_argument("--threads", type=int, default=max(2, (os.cpu_count() or 4) - 2))
    ap.add_argument("--font", default=str(FONT_DEFAULT))
    ap.add_argument("--sep", choices=["dot", "colon"], default="dot", help="分隔符: 参考视频的低位方点 / 双点冒号")
    ap.add_argument("--ffmpeg", default=None)
    ap.add_argument("--no-initial-pulse", action="store_true", help="第一帧不膨胀（默认首帧作为循环回绕帧带膨胀）")
    ap.add_argument("--loop-skip-zero-hold", action="store_true", help="完整版末尾不额外保留 1 帧 00:00:00")
    ap.add_argument("--seed", type=int, default=0, help="保留参数（本渲染是确定性的）")
    args = ap.parse_args()

    if not Path(args.font).exists():
        raise SystemExit(f"字体不存在: {args.font}")
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg(args.ffmpeg)

    artwork = Artwork(args.width, args.height, Path(args.font), sep=args.sep)
    full = args.duration is None
    fps = args.fps
    if full:
        n_frames = 3600 * fps + (0 if args.loop_skip_zero_hold else 1)
    else:
        n_frames = max(1, int(round(args.duration * fps)))

    cx, cy = args.width / 2.0, args.height / 2.0
    cmd = build_encoder_cmd(ffmpeg, args.codec, args.width, args.height, fps,
                            out_path, args.threads, args.qscale)
    print("编码命令:", " ".join(cmd))
    print(f"画面: {args.width}x{args.height} @ {fps}fps  帧数: {n_frames:,}  "
          f"时长: {n_frames / fps:.3f}s  开始: {fmt_time(args.start)}  "
          f"结束显示: {fmt_time(args.start - min(TOTAL_CS - 1, ((n_frames - 1) * 100) // fps))}")
    t0 = time.time()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None

    elapsed_cap = TOTAL_CS - 1
    last_q: int | None = None
    tick_i = 0
    try:
        for i in range(n_frames):
            elapsed = min(elapsed_cap, (i * 100) // fps) if full else (i * 100) // fps
            remaining = (args.start - elapsed) % TOTAL_CS
            q = remaining // 100
            # pulse at every whole-second boundary; frame 0 is the loop wrap frame by default
            if i == 0:
                if not args.no_initial_pulse:
                    tick_i = 0
                else:
                    tick_i = -10 ** 9
            elif full and i == n_frames - 1 and not args.loop_skip_zero_hold:
                pass  # final held 00:00:00 frame: no new tick here
            elif q != last_q:
                tick_i = i
            last_q = q
            age = (i - tick_i) / fps
            scale = pulse_scale(age)
            m = remaining // 6000
            s = (remaining % 6000) // 100
            c = remaining % 100
            base = artwork.compose(m, s, c)
            frame = scaled_frame(base, scale, cx, cy) if scale > 1.0001 else base
            proc.stdin.write(frame.tobytes())
            if (i + 1) % (fps * 20) == 0 or i == n_frames - 1:
                el = time.time() - t0
                rate = (i + 1) / max(el, 1e-6)
                eta = (n_frames - i - 1) / max(rate, 1e-6)
                print(f"  {i + 1:,}/{n_frames:,} frames  {rate:.1f} fps  elapsed {el:.0f}s  eta {eta:.0f}s  "
                      f"显示 {m:02d}:{s:02d}:{c:02d}", flush=True)
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        rc = proc.wait()
    if rc != 0:
        print(f"ffmpeg 退出码 {rc}", file=sys.stderr)
        return rc
    size = out_path.stat().st_size
    print(f"完成: {out_path}  {size / (1024 ** 2):.1f} MiB  "
          f"用时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
