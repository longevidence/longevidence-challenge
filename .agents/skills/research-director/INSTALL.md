# Install the research director skill

The guide for research directors is at https://longevidence.org/challenge/steer/.

You need Python 3 and a GitHub account. Signing in creates your Longevidence account if you don't have one. Start your own problem area from the skill and you steer everything in it.

```
curl -fsSL https://longevidence.org/challenge/director/install.sh | sh
```

From a checkout of the repository, `sh .agents/skills/research-director/install.sh` does the same. Add `--no-login` to skip signing in.

The installer checks every file against `SHA256SUMS`, puts the script at `~/.longevidence/director.py` and the skill in `~/.agents/skills/research-director`. It also adds the skill to each agent CLI it finds:

| CLI | Skill folder |
|---|---|
| Claude Code | `~/.claude/skills/research-director` |
| Codex | `${CODEX_HOME:-~/.codex}/skills/research-director` |
| OpenCode | `~/.config/opencode/skills/research-director` |
| Antigravity | `~/.gemini/config/skills/research-director` (and `~/.gemini/antigravity/skills` for older versions) |

Then it signs you in, unless you already are. It shows a code: open the GitHub link, enter the code and approve. The sign-in is stored in the macOS Keychain, or in a file only you can read under `~/.config/longevidence/`. It never goes into the conversation, the project folder or a donor's machine. Sign in again any time with `python3 ~/.longevidence/director.py login`.

Ask your agent things like "what changed in cryopreservation this week?" or "make the simulation question our flagship". In Codex you can also mention `research-director` to start it.

Revoke a sign-in from your account page or with `python3 ~/.longevidence/director.py logout`. Admins can revoke anyone's from the People page. A role change applies to the next request.

For a local service, add `--base http://127.0.0.1:8790` to every command; it keeps a separate sign-in per address.
