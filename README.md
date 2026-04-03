# Steam Shortcuts Manager

Web service for managing non-Steam game shortcuts on Steam Deck remotely. Designed to work over the local network while Steam Deck is in Gaming Mode (Big Picture), where there is no built-in UI for adding non-Steam games.

## Features

- **Add / Edit / Delete** non-Steam shortcuts (`shortcuts.vdf`)
- **Copy** an existing shortcut as a template
- **Proton compatibility** — enable/disable Proton per game, choose version (official + custom like GE-Proton)
- **Restart Steam** remotely to apply changes
- Dark Steam-like web UI + full REST API
- HTTP Basic Auth
- Auto-discovers `shortcuts.vdf` path (no hardcoded user IDs)
- Auto-backup before every write (`shortcuts.vdf.bak`, `config.vdf.bak`)
- Runs as a systemd user service, starts on boot

## Requirements

- Steam Deck (SteamOS) or any Linux with Steam installed
- SSH access to the device
- [uv](https://docs.astral.sh/uv/) — installed automatically by the install script

## Quick Install

From your local machine:

```bash
# Copy the project to the Deck
scp -r . deck@<DECK_IP>:/tmp/steam-shortcuts-manager

# SSH in and run the installer
ssh deck@<DECK_IP> "bash /tmp/steam-shortcuts-manager/install.sh"
```

Or directly on the Deck:

```bash
git clone <repo-url> ~/steam-shortcuts-manager
cd ~/steam-shortcuts-manager
bash install.sh
```

After install, open `http://<DECK_IP>:9898` in your browser.

Default credentials: `deck` / `deck`

## Manual Install

```bash
# 1. Install uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Copy project files to ~/steam-shortcuts-manager on the Deck

# 3. Install dependencies
cd ~/steam-shortcuts-manager
uv sync

# 4. Create systemd service
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/steam-shortcuts-manager.service << 'EOF'
[Unit]
Description=Steam Shortcuts Manager
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/deck/steam-shortcuts-manager
ExecStart=/home/deck/.local/bin/uv run python app.py
Environment=SSM_USER=deck
Environment=SSM_PASS=deck
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

# 5. Enable and start
systemctl --user daemon-reload
systemctl --user enable --now steam-shortcuts-manager
```

## Configuration

Edit the systemd service file to change settings:

```bash
systemctl --user edit steam-shortcuts-manager
```

Available environment variables:

| Variable   | Default | Description            |
|------------|---------|------------------------|
| `SSM_USER` | `deck`  | HTTP Basic Auth login  |
| `SSM_PASS` | `deck`  | HTTP Basic Auth password|

The service binds to `0.0.0.0:9898` by default.

## REST API

All endpoints require HTTP Basic Auth.

### Shortcuts

| Method   | Endpoint                          | Description                    |
|----------|-----------------------------------|--------------------------------|
| `GET`    | `/api/shortcuts`                  | List all shortcuts             |
| `POST`   | `/api/shortcuts`                  | Add a shortcut                 |
| `PUT`    | `/api/shortcuts/{id}`             | Edit a shortcut                |
| `DELETE` | `/api/shortcuts/{id}`             | Delete a shortcut              |
| `POST`   | `/api/shortcuts/{id}/copy`        | Duplicate a shortcut           |
| `PUT`    | `/api/shortcuts/{id}/compat`      | Set Proton compatibility       |

### Other

| Method | Endpoint               | Description                         |
|--------|------------------------|-------------------------------------|
| `GET`  | `/api/proton-versions` | List installed Proton versions      |
| `POST` | `/api/steam/restart`   | Restart Steam (gaming mode safe)    |

### Examples

```bash
DECK=10.1.0.243

# List shortcuts
curl -u deck:deck http://$DECK:9898/api/shortcuts

# Add a game
curl -u deck:deck -X POST -H 'Content-Type: application/json' \
  -d '{"appname": "Factorio", "exe": "/home/deck/Games/factorio/bin/x64/factorio"}' \
  http://$DECK:9898/api/shortcuts

# Set Proton
curl -u deck:deck -X PUT -H 'Content-Type: application/json' \
  -d '{"tool_name": "proton_9"}' \
  http://$DECK:9898/api/shortcuts/0/compat

# Disable Proton
curl -u deck:deck -X PUT -H 'Content-Type: application/json' \
  -d '{"tool_name": ""}' \
  http://$DECK:9898/api/shortcuts/0/compat

# Restart Steam
curl -u deck:deck -X POST http://$DECK:9898/api/steam/restart
```

## Service Management

```bash
# Check status
systemctl --user status steam-shortcuts-manager

# View logs
journalctl --user -u steam-shortcuts-manager -f

# Restart
systemctl --user restart steam-shortcuts-manager

# Stop
systemctl --user stop steam-shortcuts-manager

# Disable autostart
systemctl --user disable steam-shortcuts-manager
```

## How It Works

- Reads/writes Steam's binary `shortcuts.vdf` (via the [vdf](https://github.com/ValvePython/vdf) library)
- Proton settings are stored in `~/.steam/steam/config/config.vdf` under `CompatToolMapping`
- Proton versions are discovered from `steamapps/appmanifest_*.acf` (official) and `compatibilitytools.d/*/compatibilitytool.vdf` (custom)
- After modifying shortcuts or compat settings, Steam needs a restart to pick up changes — use the "Restart Steam" button or API endpoint
- Restarts Steam via `systemctl --user restart steam-launcher.service`, which is safe in Gaming Mode
