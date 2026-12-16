#!/bin/sh
# Install the research director skill for Claude Code and/or Codex after checking every file against SHA256SUMS.
#   sh install.sh            both
#   sh install.sh claude     ~/.claude/skills/research-director
#   sh install.sh codex      ${CODEX_HOME:-~/.codex}/skills/research-director
set -eu
here=$(cd "$(dirname "$0")" && pwd)
if [ ! -f "$here/SKILL.md" ]; then   # run from curl ... | sh: fetch the published copy
  base=${LC_DIRECTOR_BASE:-https://longevidence.org/challenge/director}
  here=$(mktemp -d)
  mkdir -p "$here/scripts"
  for f in SHA256SUMS SKILL.md scripts/director.py; do curl -fsSL "$base/$f" -o "$here/$f"; done
fi
cd "$here"
if command -v shasum >/dev/null 2>&1; then sum="shasum -a 256"; else sum="sha256sum"; fi
$sum -c SHA256SUMS >/dev/null || { echo "Checksums don't match SHA256SUMS. Get a fresh copy of the skill." >&2; exit 1; }
targets=${1:-both}
install_to() {
  dest="$1/research-director"
  mkdir -p "$dest/scripts"
  cp SKILL.md "$dest/SKILL.md"
  cp scripts/director.py "$dest/scripts/director.py"
  chmod 755 "$dest/scripts/director.py"
  echo "Installed to $dest"
}
case "$targets" in
  claude) install_to "$HOME/.claude/skills" ;;
  codex) install_to "${CODEX_HOME:-$HOME/.codex}/skills" ;;
  both) install_to "$HOME/.claude/skills"; install_to "${CODEX_HOME:-$HOME/.codex}/skills" ;;
  *) echo "Use: sh install.sh [claude|codex|both]" >&2; exit 2 ;;
esac
echo "Next: python3 <skill folder>/scripts/director.py login"
