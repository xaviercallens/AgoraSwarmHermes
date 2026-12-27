# Control-center units (templates)

Systemd **user** units for the control-center tools of the guided junior PR loops (`scripts/control_center.py`,
library `src/agora_control/control_center/`). They are templates: no machine path is written here. Replace each
placeholder, check the result, then install; nothing in this repository installs them.

| placeholder | meaning |
|---|---|
| `@CONTROL_DIR@` | the control root (also `AGORA_CONTROL_DIR`): run directories under `verified_runs/`, state under `maintenance/` |
| `@PYTHON@` | the interpreter of the checkout's environment |
| `@CHECKOUT@` | the checkout that holds `scripts/control_center.py` (a frozen copy, not a working tree) |
| `@SUPERVISOR_CHECKOUT@` | the checkout the loop supervisor runs from |
| `@CLAUDE@` | the Claude Code executable (night reviewer) |
| `@LOOPS_DIR@` | the loops' folder: briefs, the night reviewer's start folder |
| `@RUN_DIR@`, `@REFERENCE_DIR@` | a run directory; the validated frontier patches of that run |
| `@STRICT_REPO@` | `owner/name` of a repository that requires up-to-date branches (repeat `--repo` for more) |
| `@OWNER_POLICY@` | the owner policy file (start from `owner_policy.example.json`: every list empty; each entry needs `approved_by`, `approved_at` and `until`) |
| `@AUTHORISED_BY@`, `@AUTHORISED_UNTIL@` | the owner's word the tool acts on and its end (ISO-8601 UTC, `+00:00`) |

```bash
sed -e "s|@CONTROL_DIR@|$CONTROL|g" -e "s|@PYTHON@|$PY|g" ... agora-night-reviewer.service \
  > ~/.config/systemd/user/agora-night-reviewer.service
grep -n '@[A-Z_]*@' ~/.config/systemd/user/agora-*.service   # must print nothing
systemd-analyze --user verify ~/.config/systemd/user/agora-night-reviewer.service
systemctl --user daemon-reload && systemctl --user enable --now agora-night-reviewer.timer
```

Every tool stops by itself after `--authorised-until` (exit 0, "nothing done"); disable its timer then. Off
switches without touching the units: `~/ops/PAUSE` (all), `~/ops/NO_NIGHT_REVIEWER`, `~/ops/NO_BRANCH_UPDATER`,
`~/ops/NO_FRONTIER_ROWS`, `~/ops/NO_KNOWN_FALSE_STOP`, `~/ops/NO_HAND_MERGE`. Details:
`docs/junior_pr_loops/OPERATIONS.md`, section 11 "Control-center automation".
