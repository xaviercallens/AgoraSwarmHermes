#!/usr/bin/env python3
"""Refuse a verifier's change that leaves the directory written in the verification request (rule 6).

  check_review_scope.py --base REF --head REF --request FILE [--repo DIR]

Exit 0 in scope, 1 out of scope (paths listed), 2 invalid request, arguments or repository.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

try:
    from agora_control.ladder.scope import main
except Exception as exc:  # exit 1 means "out of scope": a failed import must not return it
    print(f"invalid: cannot import the scope check: {exc}", file=sys.stderr)
    raise SystemExit(2) from exc

if __name__ == "__main__":
    raise SystemExit(main())
