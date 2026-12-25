#!/usr/bin/env python3
"""Quick inspection of a MOV: metadata + real decoded alpha values.

Usage:
    python verify_mov.py output/gold_countdown_preview_1600x360_30fps_prores4444.mov
    python verify_mov.py output/gold_countdown_FULL_1h_800x180_30fps_qtrle.mov --all
"""
from __future__ import annotations

import argparse
from pathlib import Path

import av
import numpy as np


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--all", action="store_true", help="解码全部帧（小时级文件需要几分钟）")
    args = ap.parse_args()
    p = Path(args.path).resolve()
    if not p.exists():
        raise SystemExit(f"文件不存在: {p}")

    c = av.open(str(p))
    vs = c.streams.video[0]
    cc = vs.codec_context
    print(f"file      : {p}")
    print(f"size      : {p.stat().st_size / (1024 ** 2):.2f} MiB")
    print(f"container : {c.format.name} / {c.format.long_name}")
    print(f"video     : {cc.name} ({cc.codec_tag}) profile={cc.profile} pix_fmt={cc.pix_fmt}")
    print(f"dimensions: {vs.width} x {vs.height}")
    print(f"fps       : {float(vs.average_rate):.3f}   time_base={vs.time_base}")
    print(f"frames    : {vs.frames}   duration={float(vs.duration * vs.time_base):.3f}s (stream header)")
    pix = cc.pix_fmt or ""
    has_alpha_fmt = any(k in pix for k in ("yuva", "argb", "rgba", "bgra", "gbrap", "ya8", "ya16"))
    print(f"alpha fmt : {'YES' if has_alpha_fmt else 'CHECK'}")

    n = 0
    amin, amax = 255, 0
    zero = semi = opaque = total = 0
    bbox = None
    limit = None if args.all else 12
    for frame in c.decode(vs):
        arr = frame.to_ndarray(format="rgba")
        a = arr[..., 3]
        n += 1
        amin = min(amin, int(a.min()))
        amax = max(amax, int(a.max()))
        zero += int((a == 0).sum())
        semi += int(((a > 0) & (a < 255)).sum())
        opaque += int((a == 255).sum())
        total += int(a.size)
        ys, xs = np.where(a > 8)
        if len(xs):
            b = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
            bbox = b if bbox is None else (min(bbox[0], b[0]), min(bbox[1], b[1]),
                                           max(bbox[2], b[2]), max(bbox[3], b[3]))
        if limit is not None and n >= limit:
            break
    c.close()
    print(f"decoded   : {n} frame(s){' (first N only; use --all for every frame)' if args.all is False else ''}")
    print(f"alpha     : min={amin} max={amax}   transparent={zero / total:.1%}  "
          f"semi={semi / total:.1%}  opaque={opaque / total:.1%}")
    print(f"ink bbox  : {bbox}  (x0,y0,x1,y1)")
    if amin == 0 and amax == 255 and zero > 0:
        print("RESULT    : real transparency present (transparent pixels + soft alpha edges + opaque digits)")
    else:
        print("RESULT    : WARNING - no fully transparent pixels found; check codec/pixel format")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
