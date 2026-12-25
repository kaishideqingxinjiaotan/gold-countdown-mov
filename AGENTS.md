# Agent instructions

Read `README.md`, especially the first section **“给另一台电脑的 Agent：下一步任务”**, before doing anything.

- The deliverable to generate and verify is the full **1600×360 @ 30fps, one-hour, transparent ProRes 4444 MOV** (`output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov`).
- This repository is code-only. **Do not commit generated media / `output/`**; `.gitignore` already excludes it.
- Run `verify_full.py` after rendering and report the actual file size and the `RESULT: PASS/FAIL` line to the user.
