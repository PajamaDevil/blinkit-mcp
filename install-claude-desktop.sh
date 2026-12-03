#!/bin/bash
# Installs this server and registers it with Claude Desktop (macOS).
# Safe config edit: validates the existing file, backs it up, merges the
# "blinkit" entry without touching other servers, validates the result,
# and restores the backup if anything fails.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
CFG_DIR="$HOME/Library/Application Support/Claude"
CFG="$CFG_DIR/claude_desktop_config.json"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$HOME/.homebrew/bin:$PATH"

step() { printf '\n==> %s\n' "$1"; }

step "Checking uv"
if ! command -v uv >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
        brew install uv
    else
        echo "uv and Homebrew are both missing. Install uv first:"
        echo "  https://docs.astral.sh/uv/getting-started/installation/"
        exit 1
    fi
fi
uv --version

step "Installing Python dependencies"
cd "$DIR"
uv sync --frozen

step "Installing the Playwright Firefox browser"
uv run playwright install firefox

step "Registering with Claude Desktop"
mkdir -p "$CFG_DIR"
[ -f "$CFG" ] || echo '{"mcpServers": {}}' > "$CFG"

BACKUP="$CFG.backup-$(date +%Y%m%d-%H%M%S)-$$"
rm -f "$BACKUP"

# The merge runs in uv's Python so it works even without Xcode tools.
if ! uv run --no-project python - "$CFG" "$BACKUP" "$DIR/start.sh" <<'PY'
import json, shutil, sys
cfg, backup, start = sys.argv[1:4]
try:
    with open(cfg) as f:
        data = json.load(f)
except json.JSONDecodeError as e:
    sys.exit(f"Your config is not valid JSON (line {e.lineno}, column {e.colno}: {e.msg}).\n"
             f"Nothing was changed. Fix or restore it, then run this again:\n  {cfg}")
if not isinstance(data, dict):
    sys.exit("Your config's top level is not a JSON object. Nothing was changed.")
shutil.copy2(cfg, backup)
servers = data.setdefault("mcpServers", {})
if not isinstance(servers, dict):
    sys.exit("'mcpServers' in your config is not an object. Nothing was changed.")
existing = servers.get("blinkit", {})
env = dict(existing.get("env", {})) if isinstance(existing, dict) else {}
env.setdefault("HEADLESS", "true")
servers["blinkit"] = {"command": "sh", "args": [start], "env": env}
tmp = cfg + ".tmp"
with open(tmp, "w") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
with open(tmp) as f:
    json.load(f)  # validate before swapping in
import os
os.replace(tmp, cfg)
others = sorted(k for k in servers if k != "blinkit")
print(f"Added 'blinkit'. Other servers kept: {', '.join(others) or 'none'}")
print(f"Backup of your previous config: {backup}")
PY
then
    if [ -f "$BACKUP" ]; then
        cp "$BACKUP" "$CFG"
        echo "Restored your original config from the backup."
    fi
    exit 1
fi

step "Done"
echo "Quit Claude Desktop completely (Cmd+Q) and open it again to load Blinkit."
