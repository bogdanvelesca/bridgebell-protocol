#!/usr/bin/env bash
# Install BridgeBell Progress skills (Claude Code, Antigravity, Codex) and the
# dependency-free `bridgebell-progress` CLI into ~/.local/bin.
#
# Usage (from a local clone):
#   ./install-skills.sh
#
# Usage (one-liner from GitHub):
#   curl -fsSL https://raw.githubusercontent.com/bogdanvelesca/bridgebell-protocol/main/install-skills.sh | bash
set -euo pipefail

REPO_RAW_BASE="${BRIDGEBELL_RAW_BASE:-https://raw.githubusercontent.com/bogdanvelesca/bridgebell-protocol/main}"
BIN_DIR="${BRIDGEBELL_BIN_DIR:-$HOME/.local/bin}"
SKILLS=(bridgebell-progress-setup bridgebell-progress-sync)

SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

fetch_file() {
  local rel="$1"
  local dest="$2"
  mkdir -p "$(dirname "$dest")"
  if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/$rel" ]]; then
    cp "$SCRIPT_DIR/$rel" "$dest"
  elif [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/../$rel" ]]; then
    cp "$SCRIPT_DIR/../$rel" "$dest"
  else
    curl -fsSL "$REPO_RAW_BASE/$rel" -o "$dest"
  fi
}

echo "==> Installing bridgebell-progress CLI to $BIN_DIR/bridgebell-progress"
fetch_file "adapters/bridgebell_progress.py" "$BIN_DIR/bridgebell-progress"
chmod +x "$BIN_DIR/bridgebell-progress"

# Install into both ~/.claude/skills (Claude Code) and ~/.agents/skills (Antigravity / Codex / shared)
TARGETS=("$HOME/.claude/skills" "$HOME/.agents/skills")
for skill in "${SKILLS[@]}"; do
  for base in "${TARGETS[@]}"; do
    dest="$base/$skill/SKILL.md"
    fetch_file "skills/$skill/SKILL.md" "$dest"
    echo "  installed $dest"
  done
done

echo ""
echo "Done! Installed:"
echo "  - CLI:    $BIN_DIR/bridgebell-progress"
echo "  - Skills: /bridgebell-progress-setup, /bridgebell-progress-sync"
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo ""
  echo "Note: add $BIN_DIR to your PATH:"
  echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
echo ""
echo "Next step: in any project folder, tell your coding agent:"
echo "  /bridgebell-progress-setup"
