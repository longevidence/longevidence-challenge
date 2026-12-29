# Longevidence Challenge sandbox image. Built on your machine by https://longevidence.org/challenge/go
#
# Each CLI you pick runs in its own container from this image. Inside, the agent has full use of the
# container (root via sudo, any package, the GPU if passed in). Outside, it sees nothing of your machine:
# the launcher mounts only a Docker volume as its home folder and, for Codex and Claude Code, your
# existing login file.
FROM node:22-bookworm

# Tools a research task commonly needs, plus gnome-keyring and dbus: Antigravity stores its login in a
# Linux keyring, so each container gets its own private one (kept in its volume, never your keychain).
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-requests python3-yaml python3-matplotlib python3-pip python3-venv python3-dev build-essential git curl wget ca-certificates \
      jq unzip sudo ripgrep gnome-keyring dbus-x11 libsecret-1-0 \
 && rm -rf /var/lib/apt/lists/*

# Keep the upstream layout (scripts import packages/bioagent_core) outside the mounted home.
# Update the commit and archive checksum together. Specialist dependencies are task-specific.
RUN set -eu; \
    rev=a1aa5073a1197ceffab2fc7cec6cd96920f98626; \
    sha=f4eb0a0bbdfc26881a49f66f23654165a9128deba0163f63f2d4cf4c86e53467; \
    curl -fsSL --connect-timeout 20 --retry 7 --retry-all-errors "https://codeload.github.com/ssinder/bioinformatics-agent-skills/tar.gz/$rev" -o /tmp/skills.tar.gz; \
    echo "$sha  /tmp/skills.tar.gz" | sha256sum -c -; \
    mkdir -p /opt/research; \
    tar -xzf /tmp/skills.tar.gz --strip-components=1 --no-same-owner -C /opt/research; \
    rm /tmp/skills.tar.gz; \
    cd /opt/research; \
    chmod -R a+rX .; \
    python3 -c 'import requests, yaml, matplotlib'; \
    for skill in literature-search paper-fulltext-extract scientific-figures; do test -r "skills/$skill/SKILL.md"; done; \
    for script in literature-search/scripts/search_literature paper-fulltext-extract/scripts/extract_fulltext scientific-figures/scripts/make_figures; do \
      python3 -B "skills/$script.py" --help >/dev/null; \
    done

# The four agent CLIs: Codex, Claude Code and OpenCode from npm, Antigravity from Google's installer.
RUN npm install -g @openai/codex @anthropic-ai/claude-code opencode-ai \
 && curl -fsSL --connect-timeout 20 --retry 7 --retry-all-errors https://antigravity.google/cli/install.sh -o /tmp/agy.sh \
 && HOME=/opt/agy bash /tmp/agy.sh && rm /tmp/agy.sh \
 && chmod -R a+rX /opt/agy && ln -s /opt/agy/.local/bin/agy /usr/local/bin/agy

# The launcher runs containers as your user id so the shared login file stays yours. Let any id use
# sudo and add itself to /etc/passwd, and let it write the home folder.
RUN echo 'ALL ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/all \
 && chmod 666 /etc/passwd /etc/group \
 && mkdir -p /home/lc/.codex /home/lc/.claude && chmod 1777 /home/lc /home/lc/.codex /home/lc/.claude

# Every command in the container starts here: name your user id, start the private keyring, then run
# the command (the worker, or a CLI's sign-in).
RUN printf '%s\n' \
      '#!/bin/sh' \
      'id -un >/dev/null 2>&1 || echo "lc:x:$(id -u):$(id -g)::/home/lc:/bin/bash" >> /etc/passwd' \
      'mkdir -p "$HOME/.cache" "$HOME/.local/share/keyrings"' \
      'eval "$(dbus-launch --sh-syntax)"' \
      'eval "$(printf "\n" | gnome-keyring-daemon --unlock --components=secrets 2>/dev/null)"' \
      'export DBUS_SESSION_BUS_ADDRESS GNOME_KEYRING_CONTROL' \
      'exec "$@"' > /usr/local/bin/lc-session \
 && chmod 755 /usr/local/bin/lc-session

ENV HOME=/home/lc PIP_BREAK_SYSTEM_PACKAGES=1 PATH=/home/lc/.local/bin:$PATH \
    NVIDIA_VISIBLE_DEVICES=all NVIDIA_DRIVER_CAPABILITIES=compute,utility
WORKDIR /home/lc
ENTRYPOINT ["/usr/local/bin/lc-session"]

# The worker command: read the live release (https://longevidence.org/challenge/releases/current.json), fetch its
# worker.py into the volume, check it against the release's SHA-256 before running it, then run it. The worker fetches
# and checks the rest of that release (its instructions and mission_client.py) the same way, so every file comes from
# one release. It claims a task, runs your agent on it, saves checkpoints, submits and claims the next until stopped.
RUN printf '%s\n' \
      '#!/bin/sh' \
      'set -eu' \
      'B=${LC_BASE:-https://longevidence.org}' \
      'info=$(curl -fsSL --retry 5 --retry-all-errors "$B/challenge/releases/current.json")' \
      'field() { printf "%s" "$info" | python3 -c "import json,sys; print(json.load(sys.stdin)[sys.argv[1]])" "$1"; }' \
      'v=$(field version); sum=$(field worker_sha256); d="$HOME/.longevidence/releases/$v"' \
      'mkdir -p "$d"' \
      'if ! echo "$sum  $d/worker.py" | sha256sum -c - >/dev/null 2>&1; then' \
      '  curl -fsSL --retry 5 --retry-all-errors "$B/challenge/releases/$v/worker.py" -o "$d/worker.py.new"' \
      '  echo "$sum  $d/worker.py.new" | sha256sum -c - >/dev/null || { echo "worker.py does not match release $v" >&2; exit 1; }' \
      '  mv "$d/worker.py.new" "$d/worker.py"' \
      'fi' \
      'exec python3 "$d/worker.py" --base "$B" "$@"' > /usr/local/bin/lc-worker \
 && chmod 755 /usr/local/bin/lc-worker
CMD ["/usr/local/bin/lc-worker"]
