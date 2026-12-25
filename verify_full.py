#!/usr/bin/env python3
"""Acceptance check for the full 1600x360 / 30fps / one-hour ProRes 4444 MOV.

Decodes every frame sequentially, compares selected frames (start, pulses, all
9000-frame part seams, last second) against the FastComposer reference, and
checks PTS continuity.  Writes a human-readable report next to the MOV.

Usage:
    python verify_full.py
    python verify_full.py output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import av
import numpy as np

from make_countdown import Artwork, FONT_DEFAULT, TOTAL_CS, pulse_scale
from render_full_mov import FastComposer

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "output" / "gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov"


def fmt(cs: int) -> str:
    cs %= TOTAL_CS
    return f"{cs // 6000:02d}:{(cs % 6000) // 100:02d}:{cs % 100:02d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", default=str(DEFAULT_OUT))
    ap.add_argument("--report", default=None)
    args = ap.parse_args()
    path = Path(args.path).resolve()
    report = Path(args.report).resolve() if args.report else path.parent / "verification_report_1600x360_full.txt"
    if not path.exists():
        raise SystemExit(f"MOV not found: {path}")

    t0 = time.time()
    art = Artwork(1600, 360, FONT_DEFAULT)
    fast = FastComposer(art, 30, 1600, 360)
    scale_one = [j for j, k in enumerate(fast.scale_keys) if abs(k - 1.0) < 1e-6][0]
    fps = 30
    total = 3600 * fps + 1

    seam_idx: list[int] = []
    for b in range(9000, 108000, 9000):
        seam_idx += [b - 1, b, b + 1]
    want_idx = sorted(set(
        [0, 1, 2, 3, 4, 5, 6, 30, 31, 32, 35, 36] + seam_idx +
        [107968, 107969, 107970, 107971, 107972, 107999, 108000]
    ))
    want = set(want_idx)

    lines: list[str] = []

    def add(s: str = "") -> None:
        lines.append(s)

    c = av.open(str(path))
    vs = c.streams.video[0]
    cc = vs.codec_context
    meta = dict(
        format=c.format.name, codec=cc.name, tag=cc.codec_tag, profile=cc.profile,
        pix_fmt=cc.pix_fmt, width=vs.width, height=vs.height, fps=float(vs.average_rate),
        header_frames=vs.frames, header_duration=float(vs.duration * vs.time_base),
        time_base=vs.time_base, file_size=path.stat().st_size,
    )
    add("金色透明倒计时 MOV — 1600×360 / 30fps / 1 小时 ProRes 4444 实测报告")
    add("")
    add(f"file             : {path}")
    add(f"file size        : {meta['file_size']:,} bytes ({meta['file_size'] / 1024**2:.2f} MiB, {meta['file_size'] / 1024**3:.2f} GiB)")
    add(f"container/codec  : {meta['format']} / {meta['codec']} ({meta['tag']}) profile={meta['profile']} pix_fmt={meta['pix_fmt']}")
    add(f"dimensions/fps   : {meta['width']}x{meta['height']} @ {meta['fps']:.3f} fps")
    add(f"stream header    : frames={meta['header_frames']}, duration={meta['header_duration']:.3f}s, time_base={meta['time_base']}")
    add("")

    got: dict[int, np.ndarray] = {}
    pts: dict[int, int | None] = {}
    n = 0
    for i, fr in enumerate(c.decode(vs)):
        n += 1
        if i in want:
            got[i] = fr.to_ndarray(format="rgba")
            pts[i] = fr.pts
    c.close()
    add(f"actually decoded : {n} frames, all decoded sequentially without error ({time.time() - t0:.1f}s)")
    pts_samples = [0, 1, 8999, 9000, 9001, 17999, 18000, 18001, 107999, 108000]
    add("selected PTS     : " + ", ".join(f"f{i}={pts.get(i)}" for i in pts_samples))
    add("")
    add("frame(0-based)   time(s)   display    expected scale  alphaMAE   transparent  bbox(x0,y0,x1,y1)")

    max_mae = 0.0
    amin, amax = 255, 0
    for i in want_idx:
        arr = got[i]
        elapsed = min(TOTAL_CS - 1, (i * 100) // fps)
        rem = (359999 - elapsed) % TOTAL_CS
        sc = pulse_scale((i % fps) / fps) if i != total - 1 else 1.0
        si = fast.set_for_phase[i % fps] if i != total - 1 else scale_one
        exp = np.asarray(fast.compose(rem // 6000, (rem % 6000) // 100, rem % 100, si)).astype(int)
        mae = float(np.abs(arr.astype(int)[..., 3] - exp[..., 3]).mean())
        max_mae = max(max_mae, mae)
        a = arr[..., 3]
        amin = min(amin, int(a.min()))
        amax = max(amax, int(a.max()))
        ys, xs = np.where(a > 8)
        add(f"f{i:7d}      {i / fps:9.3f}  {fmt(rem)}   {sc:5.3f}         {mae:7.3f}    {(a == 0).mean():.3f}        "
            f"({xs.min()},{ys.min()},{xs.max()},{ys.max()})")
    add("")

    # PTS continuity at part seams
    pts_ok = True
    step = None
    if pts.get(0) is not None and pts.get(1) is not None:
        step = pts[1] - pts[0]
        for b in range(9000, 108000, 9000):
            if pts.get(b) is None or pts.get(b - 1) is None or pts.get(b + 1) is None:
                pts_ok = False
                break
            if pts[b] - pts[b - 1] != step or pts[b + 1] - pts[b] != step:
                pts_ok = False
                break
        if pts.get(107999) is not None and pts.get(108000) is not None:
            if pts[108000] - pts[107999] != step:
                pts_ok = False
        else:
            pts_ok = False
    else:
        pts_ok = False

    checks: list[tuple[str, bool, str]] = []
    checks.append(("decoded frames == 108001", n == total, f"{n}"))
    checks.append(("duration ≈ 3600.033s", abs(meta["header_duration"] - total / fps) < 0.02, f"{meta['header_duration']:.3f}s"))
    checks.append(("codec prores 4444 + alpha pix_fmt", meta["codec"] == "prores" and meta["profile"] == 4444 and "yuva" in (meta["pix_fmt"] or ""),
                   f"{meta['codec']} {meta['profile']} {meta['pix_fmt']}"))
    checks.append(("1600x360 @ 30fps", meta["width"] == 1600 and meta["height"] == 360 and abs(meta["fps"] - 30) < 0.01,
                   f"{meta['width']}x{meta['height']} @ {meta['fps']:.3f}"))
    checks.append(("alpha range 0..255 on sampled frames", amin == 0 and amax == 255, f"{amin}..{amax}"))
    checks.append(("alpha matches expected render (MAE < 2/255)", max_mae < 2.0, f"max MAE {max_mae:.3f}"))
    checks.append(("PTS step continuous across all 9000-frame seams", pts_ok, f"step={step} ticks, time_base={meta['time_base']}"))
    add(f"frames in file: {n} (expected {total})")
    add(f"duration      : {meta['header_duration']:.3f}s (expected {total / fps:.3f}s)")
    add(f"alpha range   : {amin}..{amax} (sampled frames)")
    add(f"max alpha MAE vs fast-composer expected render: {max_mae:.3f} / 255")
    add(f"PTS seam check: {'PASS' if pts_ok else 'FAIL'} (frame step {step} ticks of {meta['time_base']})")
    add("")
    add("验收结果 / ACCEPTANCE:")
    all_ok = True
    for name, ok, detail in checks:
        all_ok = all_ok and ok
        add(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    add(f"RESULT: {'PASS' if all_ok else 'FAIL'}")
    add("")
    add("解读：")
    add("- f0 = 59:59:99（1.090× 起胀）；f1 = 59:59:96（峰值 1.200×）；f2 1.102×；f3 1.037×；f4 1.004×；f5 回到 1.000×。")
    add("- f30–f36 在下一秒 59:58:99 → 59:58:79 重复同一曲线；每 30 帧（1.000s）触发一次。")
    add("- f107970 = 00:00:99 是最后一秒的起胀帧；f107971 = 00:00:96 为最后峰值 1.200×；f107999 = 00:00:03。")
    add("- f108000 = 00:00:00：末尾保留 1 帧（33ms），不再触发新膨胀；文件结束。循环播放时回到首帧 59:59:99 并起胀。")

    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[-25:]))
    print(f"report: {report}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
