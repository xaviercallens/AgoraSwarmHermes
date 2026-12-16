#!/usr/bin/env bash
# Disk-2 Safe Installer for Optional Phase-0 Cockpits & Second-Brain Tools
# Installs zero heavy data onto /dev/root; targets /mnt/disks/disk-socrateai-local-1/agora_control/
set -euo pipefail

BASE="/mnt/disks/disk-socrateai-local-1/agora_control"
export HERMES_HOME="$BASE/hermes_home"
export UV_CACHE_DIR="$BASE/.uv-cache"
mkdir -p "$HERMES_HOME" "$UV_CACHE_DIR" "$HOME/.local/bin"

echo "Disk-2 Agora Control Root: $BASE"
echo "Run the steps you want interactively:"
echo "  1) Hermes Agent : curl -fsSL https://hermes-agent.nousresearch.com/install.sh | HERMES_HOME=$HERMES_HOME bash"
echo "  2) Claude Squad : curl -fsSL https://raw.githubusercontent.com/smtg-ai/claude-squad/main/install.sh | bash"
echo "  3) CAS (Rust)   : curl -fsSL https://cas.dev/install.sh | sh"
echo "  4) OpenCode     : curl -fsSL https://opencode.ai/install | bash"
echo "  5) qmd (Wiki)   : npm install -g @tobilu/qmd"
echo "  6) Second-Brain : npx skills add NicholasSpisak/second-brain"
echo "  7) ChromaDB     : uv pip install --python $BASE/repo/.venv/bin/python chromadb redis neo4j"
