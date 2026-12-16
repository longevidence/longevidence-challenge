#!/bin/sh
# Install the research director skill for every agent CLI on this machine, then sign in with GitHub.
#   curl -fsSL https://longevidence.org/challenge/director/install.sh | sh
#   sh install.sh [--no-login]
# The script goes to ~/.longevidence/director.py (the same path whatever CLI you use). The skill goes to
# ~/.agents/skills and to the skill folder of each CLI found: Claude Code, Codex, OpenCode and Antigravity.
set -eu
login=yes
[ "${1:-}" = "--no-login" ] && login=no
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

mkdir -p "$HOME/.longevidence"
cp scripts/director.py "$HOME/.longevidence/director.py"
chmod 755 "$HOME/.longevidence/director.py"

install_to() {
  dest="$1/research-director"
  mkdir -p "$dest/scripts"
  cp SKILL.md "$dest/SKILL.md"
  cp scripts/director.py "$dest/scripts/director.py"
  chmod 755 "$dest/scripts/director.py"
  echo "Installed the skill in $dest"
}
install_to "$HOME/.agents/skills"                                              # shared folder several CLIs read
[ -d "$HOME/.claude" ] && install_to "$HOME/.claude/skills"                      # Claude Code
codex_home=${CODEX_HOME:-$HOME/.codex}
[ -d "$codex_home" ] && install_to "$codex_home/skills"                          # Codex
[ -d "$HOME/.config/opencode" ] && install_to "$HOME/.config/opencode/skills"    # OpenCode
[ -d "$HOME/.gemini/config" ] && install_to "$HOME/.gemini/config/skills"        # Antigravity
[ -d "$HOME/.gemini/antigravity" ] && install_to "$HOME/.gemini/antigravity/skills"   # Antigravity, older versions

if [ "$login" = yes ] && ! python3 "$HOME/.longevidence/director.py" status >/dev/null 2>&1; then
  python3 "$HOME/.longevidence/director.py" login
else
  echo "Sign in or out any time: python3 ~/.longevidence/director.py login"
fi
