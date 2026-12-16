# Install the research director skill

You need Python 3 and a Longevidence account with the steward or admin role (an admin sets it on the People page).

```
sh .agents/skills/research-director/install.sh          # Claude Code and Codex
sh .agents/skills/research-director/install.sh claude   # only ~/.claude/skills
sh .agents/skills/research-director/install.sh codex    # only ~/.codex/skills
```

The script checks every file against `SHA256SUMS` before copying.

Then sign in once:

```
python3 ~/.claude/skills/research-director/scripts/director.py login
```

It shows a code. Open the GitHub link, enter the code and approve. The sign-in is stored in the macOS Keychain, or in a file only you can read under `~/.config/longevidence/`. It never goes into the conversation, the project folder or a donor's machine.

**Claude Code** picks the skill up from `~/.claude/skills/research-director`. Ask things like "what changed in cryopreservation this week?" or "make the simulation question our flagship".

**Codex** picks it up from `~/.codex/skills/research-director`. Ask the same way, or mention `research-director` to start it.

Revoke a sign-in from your account page or with `director.py logout`. Admins can revoke anyone's from the People page. A role change applies to the next request.

For a local service, add `--base http://127.0.0.1:8790` to every command; it keeps a separate sign-in per address.
