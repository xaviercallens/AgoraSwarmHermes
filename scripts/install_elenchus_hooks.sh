#!/usr/bin/env bash
# Owner-Executed Script ONLY (Elenchus Rule R-82):
# Agents NEVER edit .claude/settings.json or install their own blocking hooks.
# Run this script yourself after reviewing the 4 pre-install checks from
# SocrateAI-Scientific-Elenchus/harness/hook-ratchet.md.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "=== [1/4] Pre-Install Check: Ratchet Green on Clean Corpus ==="
CUDA_VISIBLE_DEVICES="" "$REPO_ROOT/.venv/bin/agora-ctl" ratchet --all

echo "=== [2/4] Pre-Install Check: E5 Absence Guard (0 files -> exit 2) ==="
set +e
CUDA_VISIBLE_DEVICES="" "$REPO_ROOT/.venv/bin/agora-ctl" gate
RC=$?
set -e
if [ "$RC" -ne 2 ]; then
  echo "FAIL: Expected exit code 2 for 0 scanned subjects, got $RC" >&2
  exit 1
fi
echo "OK: E5 absence guard returned exit code 2."

echo "=== [3/4] Pre-Install Check: Planted Wind-Egg Blocked (exit 1) ==="
set +e
CUDA_VISIBLE_DEVICES="" "$REPO_ROOT/.venv/bin/agora-ctl" gate "$REPO_ROOT/corpus/fixtures/e1_wind_egg.lean"
RC=$?
set -e
if [ "$RC" -ne 1 ]; then
  echo "FAIL: Expected exit code 1 on planted wind-egg, got $RC" >&2
  exit 1
fi
echo "OK: Wind-egg fixture blocked with exit code 1."

echo "=== [4/4] Proposed Claude Code PreToolUse Hook Snippet ==="
cat <<'EOF'
Add manually to your repo .claude/settings.json (owner action per Elenchus Rule R-82):
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "timeout": 300,
            "statusMessage": "Agora-Elenchus Ratchet",
            "command": "jq -r '.tool_input.command' | grep -q 'git commit' && { CUDA_VISIBLE_DEVICES='' agora-ctl ratchet --all > /tmp/agora_ratchet.$$ 2>&1 || { printf '{\"hookSpecificOutput\":{\"hookEventName\":\"PreToolUse\",\"permissionDecision\":\"deny\",\"permissionDecisionReason\":%s}}' \"$(jq -Rs . < /tmp/agora_ratchet.$$)\"; rm -f /tmp/agora_ratchet.$$; exit 0; }; rm -f /tmp/agora_ratchet.$$; }; exit 0"
          }
        ]
      }
    ]
  }
}
EOF
