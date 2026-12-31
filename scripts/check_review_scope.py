#!/usr/bin/env python3
"""Refuse a verifier's change that leaves the directory written in the verification request (rule 6).

  check_review_scope.py --base REF --head REF --request FILE [--repo DIR]

Exit 0 in scope, 1 out of scope (paths listed), 2 invalid request, arguments or repository.
"""

from __future__ import annotations

from agora_control.ladder.scope import main

if __name__ == "__main__":
    raise SystemExit(main())
