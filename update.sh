#!/usr/bin/env bash
# ==============================================================================
# update.sh - Automated Git Pull & Service Restart for No-Le-DRL VM
# ==============================================================================
set -euo pipefail

# 1. Resolve project directory (script location)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Prevent root-owned .git/objects or .venv files if invoked via `sudo` or root's crontab
if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    REPO_OWNER="${SUDO_USER:-$(stat -c '%U' "$SCRIPT_DIR" 2>/dev/null || echo '')}"
    if [ -n "$REPO_OWNER" ] && [ "$REPO_OWNER" != "root" ]; then
        chown -R "$REPO_OWNER:$REPO_OWNER" "$SCRIPT_DIR/.git" 2>/dev/null || true
        echo ">> Dropping root privileges to '$REPO_OWNER' to keep .git and .venv permissions clean..."
        exec sudo -u "$REPO_OWNER" \
            FORCE_UPDATE="${FORCE_UPDATE:-0}" \
            SERVICE_NAME="${SERVICE_NAME:-nole-drl-server}" \
            HOST="${HOST:-0.0.0.0}" \
            PORT="${PORT:-8000}" \
            "$0" "$@"
    fi
fi

SERVICE_NAME="${SERVICE_NAME:-nole-drl-server}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
FORCE_UPDATE="${FORCE_UPDATE:-0}"

TARGET_BRANCH="${1:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)}"
if [ -z "$TARGET_BRANCH" ] || [ "$TARGET_BRANCH" = "HEAD" ]; then
    TARGET_BRANCH="main"
fi

echo "=================================================="
echo " [$(date '+%Y-%m-%d %H:%M:%S')] Checking VM Auto-Update ($TARGET_BRANCH)"
echo " Working directory: $SCRIPT_DIR"
echo "=================================================="

# 2. Check remote first to avoid unnecessary server restarts
git fetch origin "$TARGET_BRANCH"
LOCAL_SHA=$(git rev-parse HEAD)
REMOTE_SHA=$(git rev-parse "origin/$TARGET_BRANCH")

if [ "$LOCAL_SHA" = "$REMOTE_SHA" ] && [ "$FORCE_UPDATE" != "1" ]; then
    echo ">> Already up to date ($LOCAL_SHA). No restart needed."
    exit 0
fi

# 3. Stop running server so SQLite WAL files and feeds are cleanly released
echo ">> Stopping any running server to unlock database files..."
if systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
    sudo systemctl stop "$SERVICE_NAME" || true
fi
SERVER_PID=$(pgrep -f "python.*(main\.py\s+serve|server\.py|uvicorn.*server:app)" || true)
if [ -n "$SERVER_PID" ]; then
    echo ">> Terminating background server process (PID: $SERVER_PID)..."
    kill -15 $SERVER_PID 2>/dev/null || kill -9 $SERVER_PID 2>/dev/null || true
    sleep 2
fi

# 4. Preserve live SQLite database files locally on VM (drl_database.db is tracked in Git)
TMP_BACKUP_DIR=$(mktemp -d)
for db_file in drl_database.db drl_database.db-wal drl_database.db-shm; do
    if [ -f "$SCRIPT_DIR/$db_file" ]; then
        cp -p "$SCRIPT_DIR/$db_file" "$TMP_BACKUP_DIR/$db_file"
    fi
done

echo ">> Updating $LOCAL_SHA -> $REMOTE_SHA (preserving VM database files)..."
git reset --hard "origin/$TARGET_BRANCH"
chmod +x "$SCRIPT_DIR/update.sh" 2>/dev/null || true

for db_file in drl_database.db drl_database.db-wal drl_database.db-shm; do
    if [ -f "$TMP_BACKUP_DIR/$db_file" ]; then
        cp -p "$TMP_BACKUP_DIR/$db_file" "$SCRIPT_DIR/$db_file"
    fi
done
rm -rf "$TMP_BACKUP_DIR"

# 5. Activate Python virtual environment
VENV_DIR=""
for venv_path in "$SCRIPT_DIR/.venv" "$SCRIPT_DIR/venv" "$HOME/.venv" "$HOME/venv"; do
    if [ -f "$venv_path/bin/activate" ]; then
        VENV_DIR="$venv_path"
        break
    fi
done

if [ -n "$VENV_DIR" ]; then
    echo ">> Activating virtual environment: $VENV_DIR"
    # shellcheck disable=SC1090
    source "$VENV_DIR/bin/activate"
else
    echo ">> [WARNING] Virtual environment not found. Using system python3."
fi

# 6. Upgrade Python dependencies
if [ -f "requirements.txt" ]; then
    echo ">> Checking and installing updated dependencies (requirements.txt)..."
    pip install -q -r requirements.txt
fi
if [ -f "pyproject.toml" ]; then
    echo ">> Ensuring package & [ml] extras are up to date..."
    pip install -q --no-build-isolation -e ".[ml]" || pip install -q -e ".[ml]"
fi
if python -c "import playwright" >/dev/null 2>&1; then
    echo ">> Ensuring Playwright Chromium browser matches installed Playwright version..."
    python -m playwright install chromium || echo ">> [WARNING] playwright install chromium failed; continuing startup."
fi

# 7. Start / Restart the FastAPI web server service
echo ">> Starting service..."
if systemctl cat "${SERVICE_NAME}.service" >/dev/null 2>&1; then
    echo ">> Starting systemd service: $SERVICE_NAME"
    sudo systemctl start "$SERVICE_NAME"
    sudo systemctl status "$SERVICE_NAME" --no-pager -l | head -n 15 || true
else
    echo ">> systemd unit '$SERVICE_NAME' not found; starting in background (nohup)..."
    nohup python main.py serve --host "$HOST" --port "$PORT" >> "$SCRIPT_DIR/server.log" 2>&1 &
    sleep 2
    NEW_PID=$(pgrep -f "python.*(main\.py\s+serve|uvicorn.*server:app)" || true)
    echo ">> Server started with PID: $NEW_PID"
fi

echo "=================================================="
echo " [$(date '+%Y-%m-%d %H:%M:%S')] VM Update Completed Successfully"
echo "=================================================="
