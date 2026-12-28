#!/usr/bin/env bash
#
# Xotik one-shot setup script (Linux/macOS; works on Railway, VPS, WSL)
# Installs everything, configures .env, and runs the bot.
#
# Usage:
#   ./setup.sh              # interactive: install + configure + run
#   ./setup.sh --no-run     # install + configure only
#
set -euo pipefail

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
say()  { echo -e "${GREEN}[xotik]${NC} $*"; }
warn() { echo -e "${YELLOW}[xotik]${NC} $*"; }
fail() { echo -e "${RED}[xotik]${NC} $*" >&2; exit 1; }

# Move to the project root (folder of this script)
cd "$(dirname "$0")"

# Pull the latest code from git on every launch. Without this, ./setup.sh
# re-ran the OLD local files and fixes pushed to the repo never loaded.
if [ -d .git ] && command -v git >/dev/null 2>&1; then
    say "Updating code from git..."
    if ! git pull --ff-only; then
        fail "git pull failed - NOT starting old code. Resolve it (e.g. 'git checkout -- .' or 'git stash') and run ./setup.sh again."
    fi
    say "Code version: $(git log --oneline -1 2>/dev/null || echo unknown)"
fi

RUN=true
if [ "${1:-}" = "--no-run" ]; then RUN=false; fi

echo ""
echo "=============================================="
echo "  Xotik setup"
echo "=============================================="
echo ""

############################################
# 1. System dependencies
############################################
say "Checking system dependencies..."

# Detect the package manager (apt/dnf/pacman/apk/brew)
install_pkg() {
    # In containers (e.g. Railway, Docker) we are already root and there is
    # no sudo binary; only prefix with sudo when running as a normal user
    SUDO=""
    if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then
        SUDO="sudo"
    fi
    if command -v apt-get >/dev/null 2>&1; then
        $SUDO apt-get update -y >/dev/null 2>&1 || true
        $SUDO apt-get install -y "$@"
    elif command -v dnf >/dev/null 2>&1; then
        $SUDO dnf install -y "$@"
    elif command -v pacman >/dev/null 2>&1; then
        $SUDO pacman -S --noconfirm "$@"
    elif command -v apk >/dev/null 2>&1; then
        $SUDO apk add --no-progress "$@"
    elif command -v brew >/dev/null 2>&1; then
        brew install "$@"
    else
        warn "No supported package manager found; install manually: $*"
        return 1
    fi
}

# ffmpeg (required by /boost)
if ! command -v ffmpeg >/dev/null 2>&1; then
    say "Installing ffmpeg..."
    install_pkg ffmpeg || warn "ffmpeg install failed; /boost will not work"
else
    say "ffmpeg already installed"
fi

# git and curl (useful utilities)
if ! command -v git >/dev/null 2>&1; then
    say "Installing git..."
    install_pkg git || true
fi

############################################
# 2. Python 3.12+ (via uv if system python is too old)
############################################
PY_OK=false
if command -v python3 >/dev/null 2>&1; then
    PYV=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "0")
    if python3 - <<'EOF' 2>/dev/null
import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)
EOF
    then PY_OK=true; fi
fi

# Install uv (fast python/package manager) - uv can fetch python 3.12 itself
if ! command -v uv >/dev/null 2>&1; then
    say "Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

if [ "$PY_OK" = "false" ]; then
    say "Python 3.12+ not found as system python; uv will provide it"
    uv python install 3.12
fi

############################################
# 3. Python dependencies (uv sync)
############################################
say "Installing Python dependencies (uv sync)..."
uv sync

############################################
# 4. Configuration (.env)
############################################
if [ ! -f .env ]; then
    say "Creating .env from template..."
    cp .env.sample .env
    chmod 600 .env
fi

ask_fill() {
    # $1=key  $2=prompt  $3=optional?
    local key="$1" prompt="$2" optional="${3:-no}"
    local current
    current=$(grep -E "^${key}=" .env | head -n1 | cut -d= -f2-)
    if [ -n "$current" ]; then
        say "$key already set"
        return 0
    fi
    if [ "$optional" = "yes" ]; then
        read -r -p "$prompt [Enter to skip]: " val || val=""
        val=${val:-/}
    else
        while :; do
            read -r -p "$prompt: " val
            [ -n "$val" ] && break
            warn "This value is required."
        done
    fi
    sed -i "s|^${key}=.*|${key}=${val}|" .env
}

echo ""
say "Configuring credentials (stored in .env, never committed)"
ask_fill "api_id"     "Your Telegram api_id (my.telegram.org -> API development tools)"
ask_fill "api_hash"   "Your Telegram api_hash"
ask_fill "bot_token"  "Your bot token (@BotFather -> /newbot)"
ask_fill "owner"      "Your Telegram user id (@userinfobot shows it)"
ask_fill "handler"    "Command prefix (just press Enter for /)" "yes"

############################################
# 5. Directories
############################################
mkdir -p sessions records boosted necessary
chmod 700 sessions
say "Data directories ready (sessions/ is private)"

############################################
# 6. Run
############################################
echo ""
say "Setup complete."
if [ "$RUN" = "true" ]; then
    echo ""
    say "Starting Xotik..."
    echo "  -> Open your bot in Telegram and send /login"
    echo "  -> After login succeeds, restart this script once (Ctrl+C, rerun)"
    echo "  -> Press Ctrl+C here to stop the bot"
    echo ""
    exec uv run xotik
else
    say "Run later with: uv run xotik"
fi
