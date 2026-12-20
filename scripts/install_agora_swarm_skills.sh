#!/usr/bin/env bash
# Cross-harness installer for AgoraSwarmHermes Control Center skills.
# Installs all available skills under `.claude/skills/*` into user-level skill directories for:
#   - Claude Code:            $TARGET_HOME/.claude/skills/
#   - Antigravity / Gemini:   $TARGET_HOME/.gemini/config/skills/
#   - Agents / Codex / OpenCode: $TARGET_HOME/.agents/skills/
#   - Hermes (optional):      $HERMES_HOME/skills/ (when --install-hermes is set or $HERMES_HOME exists)
#
# Safety: non-destructive (zero `rm -rf`), idempotent copy, supports `--dry-run` and `--home DIR`.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_SKILLS_DIR="${REPO_ROOT}/.claude/skills"
TARGET_HOME="${HOME}"
HERMES_HOME_DIR="${HERMES_HOME:-}"
DRY_RUN="0"

usage() {
  cat <<'EOF'
Usage: install_agora_swarm_skills.sh [options]

Options:
  --home DIR          Override target user home directory (default: $HOME)
  --hermes-home DIR   Explicit HERMES_HOME directory to install skills into ($DIR/skills/)
  --dry-run           Print planned copy actions without modifying any files
  -h, --help          Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --home) TARGET_HOME="$2"; shift 2 ;;
    --hermes-home) HERMES_HOME_DIR="$2"; shift 2 ;;
    --dry-run) DRY_RUN="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ ! -d "${SRC_SKILLS_DIR}" ]]; then
  echo "ERROR: source skills directory not found: ${SRC_SKILLS_DIR}" >&2
  exit 2
fi

DEST_DIRS=(
  "${TARGET_HOME}/.claude/skills"
  "${TARGET_HOME}/.gemini/config/skills"
  "${TARGET_HOME}/.agents/skills"
)
if [[ -n "${HERMES_HOME_DIR}" ]]; then
  DEST_DIRS+=("${HERMES_HOME_DIR}/skills")
fi

installed=0
for skill_path in "${SRC_SKILLS_DIR}"/*; do
  if [[ ! -d "${skill_path}" || ! -f "${skill_path}/SKILL.md" ]]; then
    continue
  fi
  skill_name="$(basename "${skill_path}")"
  for dest_root in "${DEST_DIRS[@]}"; do
    dest_skill="${dest_root}/${skill_name}"
    if [[ "${DRY_RUN}" == "1" ]]; then
      echo "[dry-run] install ${skill_name} -> ${dest_skill}"
    else
      mkdir -p "${dest_skill}"
      cp -R "${skill_path}/." "${dest_skill}/"
      echo "[installed] ${skill_name} -> ${dest_skill}"
    fi
    installed=$((installed + 1))
  done
done

if (( installed == 0 )); then
  echo "ERROR: no skills with SKILL.md found under ${SRC_SKILLS_DIR}" >&2
  exit 2
fi
echo "Done: processed ${installed} skill target(s)."
