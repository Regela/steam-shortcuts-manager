#!/bin/bash
# Steam Shortcuts Manager — install script for Steam Deck
# Run on the Deck itself or pipe via SSH:
#   ssh deck@steamdeck "bash -s" < install.sh

set -euo pipefail

APP_DIR="$HOME/steam-shortcuts-manager"
SERVICE_NAME="steam-shortcuts-manager"

echo "==> Installing uv (if needed)..."
if ! command -v uv &>/dev/null; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi

echo "==> Creating project directory..."
mkdir -p "$APP_DIR"

# Copy app files (assumes they are next to this script)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cp "$SCRIPT_DIR/pyproject.toml" "$APP_DIR/"
cp "$SCRIPT_DIR/app.py" "$APP_DIR/"

echo "==> Installing Python dependencies..."
cd "$APP_DIR"
uv sync

echo "==> Creating systemd user service..."
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/${SERVICE_NAME}.service" << EOF
[Unit]
Description=Steam Shortcuts Manager
After=network.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
ExecStart=$HOME/.local/bin/uv run python app.py
Environment=SSM_USER=deck
Environment=SSM_PASS=deck
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

echo "==> Enabling and starting service..."
systemctl --user daemon-reload
systemctl --user enable --now "$SERVICE_NAME"

echo ""
echo "Done! Service is running on http://$(hostname -I | awk '{print $1}'):9898"
echo "Login: deck / deck (change in ~/.config/systemd/user/${SERVICE_NAME}.service)"
