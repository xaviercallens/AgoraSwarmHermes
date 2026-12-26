#!/usr/bin/env python3
"""Control-center tools of the guided junior PR loops (thin CLI over ``agora_control.control_center``).

  control_center.py append-reviews --run-dir RUN (--attempt 1|2 | --merge) ROWS.jsonl ...
  control_center.py review-claim take|release|status --holder NAME [--minutes N]
  control_center.py night-reviewer --supervisor SH --claude BIN --workdir DIR --authorised-by WHO --authorised-until T
  control_center.py strict-branch-updater --repo R --run-dir RUN --authorised-by WHO --authorised-until T
  control_center.py frontier-merge-rows --run-dir RUN --reference-dir DIR --authorised-by WHO --authorised-until T
  control_center.py hand-merge-no-ci REPO --run-dir RUN --authorised-by WHO --authorised-until T
  control_center.py known-failure-stop --run-dir RUN --owner-policy F --supervisor SH --authorised-by WHO ...

Paths: options, or the control root in $AGORA_CONTROL_DIR.  Operations: docs/junior_pr_loops/OPERATIONS.md,
section "Control-center automation".  Systemd templates: deploy/control_center/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agora_control.control_center.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
