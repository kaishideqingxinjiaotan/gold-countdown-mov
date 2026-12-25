#!/usr/bin/env python3
"""Parallel, MOV-only renderer for the full one-hour 59:59:99 -> 00:00:00 countdown.

Why this file exists
--------------------
make_countdown.py scales the composed RGBA frame with OpenCV on every pulse frame.
At 1600x360 that resampling dominates render time.  For the full-hour master we
instead pre-scale the ten digit sprites and the separator sprite once for each of
the five pulse sizes, then every frame is only alpha-compositing eight sprites.
The hour is rendered in independent ProRes 4444 parts in parallel and joined with
ffmpeg's stream-copy concat demuxer (no re-encode, alpha untouched).

Usage (coordinator):
    python render_full_mov.py --out output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov

The coordinator writes parts under output/_mov_parts_<stamp>/ and removes them after
a successful concat unless --keep-parts is given.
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
from PIL import Image

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import make_countdown as mc  # noqa: E402


# ---------------------------------------------------------------------------
# Fast sprite composer
# ---------------------------------------------------------------------------
def _premul_resize_rgba(img: Image.Image, scale: float) -> Image.Image:
    """Resize an RGBA sprite with premultiplied alpha (avoids dark/light fringes)."""
    arr = np.asarray(img)
    h, w = arr.shape[:2]
    w2, h2 = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    a = arr[..., 3:4].astype(np.float32) / 255.0
    pm = np.empty((h, w, 4), np.float32)
    pm[..., :3] = arr[..., :3].astype(np.float32) * a
    pm[..., 3] = arr[..., 3].astype(np.float32)
    out = cv2.resize(pm, (w2, h2), interpolation=cv2.INTER_LANCZOS4)
    out = np.clip(out, 0.0, 255.0)
    alpha = out[..., 3]
    res = np.zeros((h2, w2, 4), np.uint8)
    res[..., 3] = np.clip(np.round(alpha), 0, 255).astype(np.uint8)
    nz = alpha > 0.5
    res[..., :3][nz] = np.clip(
        np.round(out[..., :3][nz] / (alpha[nz, None] / 255.0)), 0, 255
    ).astype(np.uint8)
    return Image.fromarray(res, "RGBA")


class FastComposer:
    def __init__(self, art: mc.Artwork, fps: int, width: int, height: int):
        self.art = art
        self.fps = fps
        self.w, self.h = width, height
        self.cx, self.cy = width / 2.0, height / 2.0
        phase_scales = [mc.pulse_scale(k / fps) for k in range(fps)]
        phase_scales = [s if s > 1.0001 else 1.0 for s in phase_scales]
        # unique scale sets, keyed by rounded scale
        self.set_for_phase: list[int] = []
        self.sets: dict[float, tuple[list[Image.Image], Image.Image, list[tuple[int, int]], list[tuple[int, int]]]] = {}
        for s in phase_scales:
            key = round(s, 6)
            if key not in self.sets:
                self.sets[key] = self._make_set(key)
            self.set_for_phase.append(self._index_for_key(key))
        self.scale_keys = list(self.sets.keys())
        self.blank = art.blank

    def _index_for_key(self, key: float) -> int:
        for i, k in enumerate(self.sets.keys()):
            if k == key:
                return i
        raise KeyError(key)

    def _mapped(self, x: int, y: int, s: float) -> tuple[int, int]:
        return (
            int(round(self.cx + (x - self.cx) * s)),
            int(round(self.cy + (y - self.cy) * s)),
        )

    def _make_set(self, s: float):
        art = self.art
        if abs(s - 1.0) < 1e-9:
            digits = art.digit_sprites
            dot = art.dot_sprite
        else:
            digits = [_premul_resize_rgba(sp, s) for sp in art.digit_sprites]
            dot = _premul_resize_rgba(art.dot_sprite, s)
        digit_pos = [self._mapped(art.digit_x[i] - art.pad_x, 0, s) for i in range(6)]
        dot_pos = [self._mapped(art.dot_x[i] - art.pad_x, 0, s) for i in range(2)]
        return digits, dot, digit_pos, dot_pos

    def compose(self, minutes: int, seconds: int, centis: int, scale_index: int) -> Image.Image:
        digits, dot, dpos, dotpos = self.sets[self.scale_keys[scale_index]]
        frame = self.blank.copy()
        text = f"{minutes:02d}{seconds:02d}{centis:02d}"
        for i, ch in enumerate(text):
            frame.alpha_composite(digits[ord(ch) - 48], dpos[i])
        for pos in dotpos:
            frame.alpha_composite(dot, pos)
        return frame


def build_worker_cmd(args) -> list[str]:
    return [
        sys.executable, "-u", str(Path(__file__).resolve()),
        "--worker", str(args.worker),
        "--part-out", str(args.part_out),
        "--f0", str(args.f0), "--f1", str(args.f1),
        "--total-frames", str(args.total_frames),
        "--width", str(args.width), "--height", str(args.height),
        "--fps", str(args.fps), "--start", args.start,
        "--codec", args.codec, "--qscale", str(args.qscale),
        "--ffmpeg", args.ffmpeg or "",
        "--threads", str(args.threads),
    ]


def worker_main(args) -> int:
    total_frames = args.total_frames
    full_hold = total_frames == 3600 * args.fps + 1
    start_cs = mc.parse_start(args.start)
    fps = args.fps
    art = mc.Artwork(args.width, args.height, mc.FONT_DEFAULT, sep="dot")
    fast = FastComposer(art, fps, args.width, args.height)
    ffmpeg = mc.find_ffmpeg(args.ffmpeg or None)
    cmd = mc.build_encoder_cmd(
        ffmpeg, args.codec, args.width, args.height, fps,
        Path(args.part_out), args.threads, args.qscale,
    )
    t0 = time.time()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    n_done = 0
    try:
        for gi in range(args.f0, args.f1):
            elapsed = min(mc.TOTAL_CS - 1, (gi * 100) // fps) if full_hold else (gi * 100) // fps
            rem = (start_cs - elapsed) % mc.TOTAL_CS
            m, s, c = rem // 6000, (rem % 6000) // 100, rem % 100
            scale_index = fast.set_for_phase[gi % fps]
            # The final held 00:00:00 frame is not a new tick: no pulse there.
            if full_hold and gi == total_frames - 1:
                scale_index = 0  # phase 0 is a pulse set; choose the 1.0x set below
                for idx, key in enumerate(fast.scale_keys):
                    if abs(key - 1.0) < 1e-6:
                        scale_index = idx
                        break
            frame = fast.compose(m, s, c, scale_index)
            proc.stdin.write(frame.tobytes())
            n_done += 1
            if n_done % (fps * 30) == 0:
                dt = time.time() - t0
                print(f"[part f{args.f0}-{args.f1}] {n_done}/{args.f1 - args.f0} "
                      f"{n_done / dt:.1f} fps display {m:02d}:{s:02d}:{c:02d}", flush=True)
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        rc = proc.wait()
    if rc != 0:
        print(f"ffmpeg failed rc={rc}", file=sys.stderr)
        return rc
    print(f"[part f{args.f0}-{args.f1}] done in {time.time() - t0:.1f}s", flush=True)
    return 0


def plan_parts(total_frames: int, part_frames: int) -> list[tuple[int, int]]:
    if total_frames <= part_frames:
        return [(0, total_frames)]
    starts = list(range(0, total_frames, part_frames))
    while len(starts) > 1 and total_frames - starts[-1] < part_frames * 0.5:
        starts.pop()
    bounds = starts + [total_frames]
    return list(zip(bounds[:-1], bounds[1:]))


def coordinator_main(args) -> int:
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    start_cs = mc.parse_start(args.start)
    if start_cs != 359999:
        print("NOTE: parallel full renderer is tuned for --start 59:59:99", file=sys.stderr)
    if args.test_frames:
        total_frames = args.test_frames
    else:
        total_frames = 3600 * args.fps + 1
    parts = plan_parts(total_frames, args.part_frames)
    # Fixed parts directory by default, so an interrupted run can be resumed by
    # re-running the same command.  A part is reused only if both seg_xxx.mov and
    # seg_xxx.done exist; incomplete parts are discarded and re-rendered.
    parts_dir = Path(args.parts_dir).resolve() if args.parts_dir else out_path.parent / (out_path.stem + "_parts")
    parts_dir.mkdir(parents=True, exist_ok=True)
    print(f"parallel render: {args.width}x{args.height}@{args.fps}fps frames={total_frames:,} "
          f"parts={len(parts)} workers={args.workers} part_frames={args.part_frames} dir={parts_dir}", flush=True)
    t_start = time.time()
    pending: list[tuple[int, tuple[int, int]]] = []
    skipped = 0
    for idx, (f0, f1) in enumerate(parts):
        part_out = parts_dir / f"seg_{idx:03d}.mov"
        done_marker = parts_dir / f"seg_{idx:03d}.done"
        if part_out.exists() and done_marker.exists() and part_out.stat().st_size > 0:
            skipped += 1
            continue
        for stale in (part_out, done_marker):
            if stale.exists():
                stale.unlink()
        pending.append((idx, (f0, f1)))
    print(f"resume check: reusing {skipped} completed part(s), {len(pending)} part(s) to render", flush=True)
    running: dict[int, tuple[subprocess.Popen, object, int]] = {}
    completed = skipped
    new_done = 0
    failed = False
    while pending or running:
        while pending and len(running) < args.workers:
            idx, (f0, f1) = pending.pop(0)
            part_out = parts_dir / f"seg_{idx:03d}.mov"
            log_path = parts_dir / f"worker_{idx:03d}.log"
            log = open(log_path, "w", encoding="utf-8", errors="replace")
            ns = argparse.Namespace(
                worker=idx, part_out=str(part_out), f0=f0, f1=f1,
                total_frames=total_frames, width=args.width, height=args.height,
                fps=args.fps, start=args.start, codec=args.codec, qscale=args.qscale,
                ffmpeg=args.ffmpeg, threads=args.threads_per_worker,
            )
            cmd = build_worker_cmd(ns)
            p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
            running[idx] = (p, log, f0)
        time.sleep(0.5)
        for idx in list(running.keys()):
            p, log, f0 = running[idx]
            rc = p.poll()
            if rc is None:
                continue
            log.close()
            del running[idx]
            if rc != 0:
                print(f"worker {idx} (part f{f0}) failed rc={rc}; see {parts_dir / f'worker_{idx:03d}.log'}", flush=True)
                failed = True
                break
            (parts_dir / f"seg_{idx:03d}.done").write_text("ok\n", encoding="utf-8")
            completed += 1
            new_done += 1
            rate = (new_done / max(1e-6, time.time() - t_start))
            print(f"  part {completed}/{len(parts)} done  elapsed {time.time() - t_start:.0f}s  "
                  f"parts ETA ~{(len(parts) - completed) / max(rate, 1e-9):.0f}s", flush=True)
        if failed:
            for p, log, _ in running.values():
                p.kill()
                log.close()
            return 2
    print(f"all {len(parts)} parts rendered in {time.time() - t_start:.0f}s; concatenating...", flush=True)
    concat_file = parts_dir / "concat.txt"
    with open(concat_file, "w", encoding="utf-8") as f:
        for idx, _ in enumerate(parts):
            path = (parts_dir / f"seg_{idx:03d}.mov").as_posix().replace("'", "'\\''")
            f.write(f"file '{path}'\n")
    ffmpeg = mc.find_ffmpeg(args.ffmpeg or None)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-stats", "-f", "concat", "-safe", "0",
           "-i", str(concat_file), "-c", "copy", "-movflags", "+faststart", "-f", "mov", str(out_path)]
    print("concat:", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd).returncode
    if rc != 0:
        print("concat failed rc=", rc, file=sys.stderr)
        return rc
    print(f"DONE: {out_path}  {out_path.stat().st_size:,} bytes "
          f"({out_path.stat().st_size / 1024**2:.1f} MiB)  total {time.time() - t_start:.0f}s", flush=True)
    if not args.keep_parts:
        shutil.rmtree(parts_dir, ignore_errors=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "output" / "gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov"))
    ap.add_argument("--width", type=int, default=1600)
    ap.add_argument("--height", type=int, default=360)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--start", default="59:59:99")
    ap.add_argument("--codec", choices=["prores", "qtrle"], default="prores")
    ap.add_argument("--qscale", type=int, default=9)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--threads-per-worker", type=int, default=1)
    ap.add_argument("--part-frames", type=int, default=9000)
    ap.add_argument("--parts-dir", default=None)
    ap.add_argument("--keep-parts", action="store_true")
    ap.add_argument("--ffmpeg", default=None)
    ap.add_argument("--test-frames", type=int, default=0, help="debug: only render N frames")
    # internal worker args
    ap.add_argument("--worker", type=int, default=None)
    ap.add_argument("--part-out", default=None)
    ap.add_argument("--f0", type=int, default=0)
    ap.add_argument("--f1", type=int, default=0)
    ap.add_argument("--total-frames", type=int, default=0)
    ap.add_argument("--threads", type=int, default=1)
    args = ap.parse_args()
    if args.worker is not None:
        if not args.part_out:
            raise SystemExit("worker requires --part-out")
        return worker_main(args)
    return coordinator_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
