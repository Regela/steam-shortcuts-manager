import glob
import os
import secrets
import shutil
import subprocess
from pathlib import Path

import vdf
import uvicorn
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

app = FastAPI(title="Steam Shortcuts Manager")
security = HTTPBasic()

AUTH_USER = os.environ.get("SSM_USER", "deck")
AUTH_PASS = os.environ.get("SSM_PASS", "deck")

STEAM_ROOT = Path.home() / ".steam" / "steam"


def find_shortcuts_vdf() -> Path:
    pattern = str(STEAM_ROOT / "userdata" / "*" / "config" / "shortcuts.vdf")
    matches = glob.glob(pattern)
    if not matches:
        raise RuntimeError(f"shortcuts.vdf not found matching {pattern}")
    return Path(matches[0])


def config_vdf_path() -> Path:
    return STEAM_ROOT / "config" / "config.vdf"


VDF_PATH = find_shortcuts_vdf()
CONFIG_VDF_PATH = config_vdf_path()


def check_auth(creds: HTTPBasicCredentials = Depends(security)):
    if not (
        secrets.compare_digest(creds.username.encode(), AUTH_USER.encode())
        and secrets.compare_digest(creds.password.encode(), AUTH_PASS.encode())
    ):
        raise HTTPException(status_code=401, detail="Unauthorized",
                            headers={"WWW-Authenticate": "Basic"})
    return creds


def read_shortcuts() -> dict:
    with open(VDF_PATH, "rb") as f:
        data = vdf.binary_loads(f.read())
    return data.get("shortcuts", {})


def write_shortcuts(shortcuts: dict):
    shutil.copy2(VDF_PATH, VDF_PATH.with_suffix(".vdf.bak"))
    data = {"shortcuts": shortcuts}
    with open(VDF_PATH, "wb") as f:
        f.write(vdf.binary_dumps(data))


def read_config_vdf() -> dict:
    with open(CONFIG_VDF_PATH, "r") as f:
        return vdf.load(f)


def write_config_vdf(data: dict):
    shutil.copy2(CONFIG_VDF_PATH, CONFIG_VDF_PATH.with_suffix(".vdf.bak"))
    with open(CONFIG_VDF_PATH, "w") as f:
        vdf.dump(data, f, pretty=True)


def get_compat_mapping(config: dict) -> dict:
    return (config
            .get("InstallConfigStore", {})
            .get("Software", {})
            .get("Valve", {})
            .get("Steam", {})
            .get("CompatToolMapping", {}))


def ensure_compat_mapping(config: dict) -> dict:
    return (config
            .setdefault("InstallConfigStore", {})
            .setdefault("Software", {})
            .setdefault("Valve", {})
            .setdefault("Steam", {})
            .setdefault("CompatToolMapping", {}))


def get_shortcut_appid(shortcut: dict) -> str:
    """Get unsigned appid as string for compat mapping lookup."""
    appid = shortcut.get("appid", 0)
    return str(appid & 0xFFFFFFFF)


def list_proton_versions() -> list[dict]:
    """Find all installed Proton versions with their internal tool names."""
    results = []

    # Official Proton from appmanifest files
    steamapps = STEAM_ROOT / "steamapps"
    if steamapps.exists():
        for acf in sorted(steamapps.glob("appmanifest_*.acf")):
            try:
                with open(acf, "r") as f:
                    data = vdf.load(f)
                state = data.get("AppState", {})
                name = state.get("name", "")
                if "Proton" not in name:
                    continue
                # Internal tool name: Steam convention from appmanifest name
                # "Proton Hotfix" -> "proton_hotfix", "Proton 9.0" -> "proton_9", etc.
                tool_name = name.lower().replace(" ", "_").replace(".0", "")
                results.append({"display": name, "tool_name": tool_name})
            except Exception:
                pass

    # Custom tools from compatibilitytools.d (GE-Proton, etc.)
    custom = STEAM_ROOT / "compatibilitytools.d"
    if custom.exists():
        for d in sorted(custom.iterdir()):
            compat_manifest = d / "compatibilitytool.vdf"
            if compat_manifest.exists():
                try:
                    with open(compat_manifest, "r") as f:
                        data = vdf.load(f)
                    ct = data.get("compatibilitytools", {}).get("compat_tools", {})
                    for tool_name, info in ct.items():
                        display = info.get("display_name", d.name)
                        results.append({"display": display, "tool_name": tool_name})
                except Exception:
                    pass

    return results


def _build_tool_display_map() -> dict[str, str]:
    """Build tool_name -> display_name mapping."""
    return {v["tool_name"]: v["display"] for v in list_proton_versions()}


# --- REST API ---

@app.get("/api/shortcuts")
def api_list(creds=Depends(check_auth)):
    shortcuts = read_shortcuts()
    config = read_config_vdf()
    compat = get_compat_mapping(config)
    display_map = _build_tool_display_map()

    result = []
    for k, v in shortcuts.items():
        appid = get_shortcut_appid(v)
        compat_entry = compat.get(appid, {})
        compat_tool = compat_entry.get("name", "")
        entry = {
            "id": k,
            "appname": v.get("AppName", v.get("appname", "")),
            "exe": v.get("Exe", v.get("exe", "")),
            "StartDir": v.get("StartDir", ""),
            "LaunchOptions": v.get("LaunchOptions", ""),
            "icon": v.get("icon", ""),
            "appid": appid,
            "compat_tool": compat_tool,
            "compat_display": display_map.get(compat_tool, compat_tool) if compat_tool else "",
        }
        result.append(entry)
    return result


@app.get("/api/proton-versions")
def api_proton_versions(creds=Depends(check_auth)):
    return list_proton_versions()


@app.post("/api/shortcuts")
def api_add(req: dict, creds=Depends(check_auth)):
    if not req.get("appname") or not req.get("exe"):
        raise HTTPException(400, "appname and exe are required")
    shortcuts = read_shortcuts()
    next_id = str(max((int(k) for k in shortcuts), default=-1) + 1)
    shortcuts[next_id] = {
        "AppName": req["appname"],
        "Exe": req["exe"],
        "StartDir": req.get("StartDir", str(Path(req["exe"]).parent)),
        "LaunchOptions": req.get("LaunchOptions", ""),
        "icon": req.get("icon", ""),
        "IsHidden": 0,
        "AllowDesktopConfig": 1,
        "AllowOverlay": 1,
        "OpenVR": 0,
        "tags": {},
    }
    write_shortcuts(shortcuts)
    return {"id": next_id, **shortcuts[next_id]}


@app.post("/api/shortcuts/{shortcut_id}/copy")
def api_copy(shortcut_id: str, creds=Depends(check_auth)):
    shortcuts = read_shortcuts()
    if shortcut_id not in shortcuts:
        raise HTTPException(404, "Shortcut not found")
    source = dict(shortcuts[shortcut_id])
    # Update name to indicate copy
    name_key = "AppName" if "AppName" in source else "appname"
    source[name_key] = source.get(name_key, "") + " (copy)"
    # Remove appid so Steam generates a new one
    source.pop("appid", None)
    next_id = str(max((int(k) for k in shortcuts), default=-1) + 1)
    shortcuts[next_id] = source
    write_shortcuts(shortcuts)
    return {"id": next_id}


@app.put("/api/shortcuts/{shortcut_id}")
def api_edit(shortcut_id: str, req: dict, creds=Depends(check_auth)):
    shortcuts = read_shortcuts()
    if shortcut_id not in shortcuts:
        raise HTTPException(404, "Shortcut not found")
    field_map = {"appname": "AppName", "exe": "Exe", "StartDir": "StartDir",
                  "LaunchOptions": "LaunchOptions", "icon": "icon"}
    for api_field, vdf_field in field_map.items():
        if api_field in req:
            shortcuts[shortcut_id][vdf_field] = req[api_field]
    write_shortcuts(shortcuts)
    return {"id": shortcut_id, **shortcuts[shortcut_id]}


@app.delete("/api/shortcuts/{shortcut_id}")
def api_delete(shortcut_id: str, creds=Depends(check_auth)):
    shortcuts = read_shortcuts()
    if shortcut_id not in shortcuts:
        raise HTTPException(404, "Shortcut not found")
    del shortcuts[shortcut_id]
    reindexed = {}
    for i, (_, v) in enumerate(shortcuts.items()):
        reindexed[str(i)] = v
    write_shortcuts(reindexed)
    return {"ok": True}


@app.put("/api/shortcuts/{shortcut_id}/compat")
def api_set_compat(shortcut_id: str, req: dict, creds=Depends(check_auth)):
    """Set or disable Proton compatibility for a shortcut."""
    shortcuts = read_shortcuts()
    if shortcut_id not in shortcuts:
        raise HTTPException(404, "Shortcut not found")

    appid = get_shortcut_appid(shortcuts[shortcut_id])
    if appid == "0":
        raise HTTPException(400, "Shortcut has no appid — launch it once in Steam first")

    config = read_config_vdf()
    compat = ensure_compat_mapping(config)

    tool_name = req.get("tool_name", "")
    if tool_name:
        compat[appid] = {
            "name": tool_name,
            "config": req.get("config", ""),
            "priority": "250",
        }
    else:
        compat.pop(appid, None)

    write_config_vdf(config)
    return {"ok": True, "appid": appid, "tool_name": tool_name}


@app.post("/api/steam/restart")
def api_restart_steam(creds=Depends(check_auth)):
    try:
        subprocess.run(
            ["systemctl", "--user", "restart", "steam-launcher.service"],
            check=True, capture_output=True, text=True, timeout=30,
        )
        return {"ok": True, "message": "Steam restarted"}
    except subprocess.CalledProcessError as e:
        raise HTTPException(500, f"Failed to restart Steam: {e.stderr}")


# --- HTML UI ---

@app.get("/", response_class=HTMLResponse)
def index(creds=Depends(check_auth)):
    return HTML_PAGE


HTML_PAGE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Steam Shortcuts Manager</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: system-ui, sans-serif; background: #1b2838; color: #c7d5e0; padding: 20px; }
  h1 { color: #66c0f4; margin-bottom: 20px; font-size: 1.5em; }
  h2 { color: #66c0f4; margin: 20px 0 10px; font-size: 1.1em; }
  table { width: 100%; border-collapse: collapse; margin-bottom: 20px; }
  th, td { padding: 8px 12px; text-align: left; border-bottom: 1px solid #2a475e; }
  th { background: #2a475e; color: #66c0f4; }
  tr:hover { background: #2a475e40; }
  input, select, button { font-size: 14px; padding: 6px 12px; border-radius: 3px; border: 1px solid #2a475e; }
  input, select { background: #1b2838; color: #c7d5e0; width: 100%; }
  input:focus, select:focus { outline: 1px solid #66c0f4; }
  select { cursor: pointer; }
  select option { background: #1b2838; }
  button { cursor: pointer; border: none; color: #fff; white-space: nowrap; }
  .btn-add { background: #4c6b22; }
  .btn-add:hover { background: #5c8a2a; }
  .btn-edit { background: #4a6fa5; font-size: 12px; padding: 4px 8px; }
  .btn-edit:hover { background: #5a8fcf; }
  .btn-copy { background: #6b5b22; font-size: 12px; padding: 4px 8px; }
  .btn-copy:hover { background: #8a7a2a; }
  .btn-del { background: #8b1a1a; font-size: 12px; padding: 4px 8px; }
  .btn-del:hover { background: #b22222; }
  .btn-steam { background: #1a9fff; margin-top: 10px; padding: 8px 20px; font-size: 15px; }
  .btn-steam:hover { background: #47bfff; }
  .btn-compat { background: #7b5ea7; font-size: 12px; padding: 4px 8px; }
  .btn-compat:hover { background: #9b7ec7; }
  .form-row { display: flex; gap: 8px; margin-bottom: 8px; }
  .form-row input { flex: 1; }
  .msg { padding: 8px 12px; margin: 10px 0; border-radius: 3px; display: none; }
  .msg.ok { display: block; background: #4c6b2244; border: 1px solid #4c6b22; }
  .msg.err { display: block; background: #8b1a1a44; border: 1px solid #8b1a1a; }
  .mono { font-family: monospace; font-size: 13px; }
  .compat-badge { font-size: 11px; padding: 2px 6px; border-radius: 3px; background: #7b5ea7; color: #fff; }
  .compat-none { background: #2a475e; }
  .actions { display: flex; gap: 4px; flex-wrap: wrap; }
  /* modal */
  .modal-bg { display: none; position: fixed; inset: 0; background: #000a; z-index: 10; justify-content: center; align-items: center; }
  .modal-bg.active { display: flex; }
  .modal { background: #1b2838; border: 1px solid #2a475e; padding: 20px; border-radius: 6px; width: 500px; max-width: 95vw; }
  .modal h2 { margin-top: 0; }
</style>
</head>
<body>
<h1>Steam Shortcuts Manager</h1>
<div id="msg" class="msg"></div>

<table>
<thead><tr><th>#</th><th>Name</th><th>Exe</th><th>Compat</th><th>Actions</th></tr></thead>
<tbody id="tbody"></tbody>
</table>

<h2>Add Game</h2>
<div class="form-row">
  <input id="add-name" placeholder="Name (e.g. Factorio)">
  <input id="add-exe" placeholder="Exe path (e.g. /home/deck/Games/factorio/bin/x64/factorio)">
</div>
<div class="form-row">
  <input id="add-dir" placeholder="Start dir (auto from exe)">
  <input id="add-opts" placeholder="Launch options (optional)">
</div>
<button class="btn-add" onclick="addShortcut()">Add</button>

<br>
<button class="btn-steam" onclick="restartSteam()">Restart Steam</button>

<!-- Edit modal -->
<div class="modal-bg" id="edit-modal">
<div class="modal">
  <h2>Edit Shortcut</h2>
  <input type="hidden" id="edit-id">
  <div class="form-row"><input id="edit-name" placeholder="Name"></div>
  <div class="form-row"><input id="edit-exe" placeholder="Exe"></div>
  <div class="form-row"><input id="edit-dir" placeholder="Start dir"></div>
  <div class="form-row"><input id="edit-opts" placeholder="Launch options"></div>
  <div style="display:flex;gap:8px;margin-top:10px">
    <button class="btn-add" onclick="saveEdit()">Save</button>
    <button class="btn-del" onclick="closeModal('edit-modal')">Cancel</button>
  </div>
</div>
</div>

<!-- Compat modal -->
<div class="modal-bg" id="compat-modal">
<div class="modal">
  <h2>Compatibility</h2>
  <input type="hidden" id="compat-id">
  <p id="compat-name" style="margin-bottom:12px;color:#66c0f4"></p>
  <div class="form-row">
    <select id="compat-select">
      <option value="">Disabled (no Proton)</option>
    </select>
  </div>
  <div style="display:flex;gap:8px;margin-top:10px">
    <button class="btn-add" onclick="saveCompat()">Save</button>
    <button class="btn-del" onclick="closeModal('compat-modal')">Cancel</button>
  </div>
</div>
</div>

<script>
const $ = id => document.getElementById(id);
let protonVersions = [];

function showMsg(text, ok) {
  const el = $('msg');
  el.textContent = text;
  el.className = 'msg ' + (ok ? 'ok' : 'err');
  setTimeout(() => el.className = 'msg', 3000);
}

async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  if (!r.ok) { const e = await r.text(); throw new Error(e); }
  return r.json();
}

async function loadProtonVersions() {
  protonVersions = await api('GET', '/api/proton-versions');
}

async function load() {
  try {
    if (!protonVersions.length) await loadProtonVersions();
    const list = await api('GET', '/api/shortcuts');
    const tbody = $('tbody');
    tbody.innerHTML = '';
    list.forEach(s => {
      const tr = document.createElement('tr');
      const compatBadge = s.compat_tool
        ? `<span class="compat-badge">${esc(s.compat_display || s.compat_tool)}</span>`
        : `<span class="compat-badge compat-none">none</span>`;
      tr.innerHTML = `
        <td>${s.id}</td>
        <td>${esc(s.appname)}</td>
        <td class="mono">${esc(s.exe)}</td>
        <td>${compatBadge}</td>
        <td class="actions">
          <button class="btn-edit" onclick='openEdit(${JSON.stringify(s).replace(/'/g,"&#39;")})'>Edit</button>
          <button class="btn-compat" onclick='openCompat(${JSON.stringify(s).replace(/'/g,"&#39;")})'>Compat</button>
          <button class="btn-copy" onclick="copyShortcut('${s.id}')">Copy</button>
          <button class="btn-del" onclick="del('${s.id}')">Del</button>
        </td>`;
      tbody.appendChild(tr);
    });
  } catch(e) { showMsg('Failed to load: ' + e.message, false); }
}

function esc(s) { const d = document.createElement('div'); d.textContent = s || ''; return d.innerHTML; }

async function addShortcut() {
  const name = $('add-name').value.trim();
  const exe = $('add-exe').value.trim();
  if (!name || !exe) return showMsg('Name and exe required', false);
  try {
    const body = { appname: name, exe };
    const dir = $('add-dir').value.trim();
    const opts = $('add-opts').value.trim();
    if (dir) body.StartDir = dir;
    if (opts) body.LaunchOptions = opts;
    await api('POST', '/api/shortcuts', body);
    $('add-name').value = ''; $('add-exe').value = ''; $('add-dir').value = ''; $('add-opts').value = '';
    showMsg('Added!', true);
    load();
  } catch(e) { showMsg('Error: ' + e.message, false); }
}

function openEdit(s) {
  $('edit-id').value = s.id;
  $('edit-name').value = s.appname;
  $('edit-exe').value = s.exe;
  $('edit-dir').value = s.StartDir || '';
  $('edit-opts').value = s.LaunchOptions || '';
  $('edit-modal').classList.add('active');
}

function openCompat(s) {
  $('compat-id').value = s.id;
  $('compat-name').textContent = s.appname;
  const sel = $('compat-select');
  sel.innerHTML = '<option value="">Disabled (no Proton)</option>';
  protonVersions.forEach(v => {
    const opt = document.createElement('option');
    opt.value = v.tool_name;
    opt.textContent = v.display;
    if (v.tool_name === s.compat_tool) opt.selected = true;
    sel.appendChild(opt);
  });
  $('compat-modal').classList.add('active');
}

function closeModal(id) { $(id).classList.remove('active'); }

async function saveEdit() {
  const id = $('edit-id').value;
  try {
    await api('PUT', '/api/shortcuts/' + id, {
      appname: $('edit-name').value,
      exe: $('edit-exe').value,
      StartDir: $('edit-dir').value,
      LaunchOptions: $('edit-opts').value,
    });
    closeModal('edit-modal');
    showMsg('Saved!', true);
    load();
  } catch(e) { showMsg('Error: ' + e.message, false); }
}

async function saveCompat() {
  const id = $('compat-id').value;
  const tool = $('compat-select').value;
  try {
    await api('PUT', '/api/shortcuts/' + id + '/compat', { tool_name: tool });
    closeModal('compat-modal');
    showMsg('Compatibility updated!', true);
    load();
  } catch(e) { showMsg('Error: ' + e.message, false); }
}

async function copyShortcut(id) {
  try {
    await api('POST', '/api/shortcuts/' + id + '/copy');
    showMsg('Copied!', true);
    load();
  } catch(e) { showMsg('Error: ' + e.message, false); }
}

async function del(id) {
  if (!confirm('Delete this shortcut?')) return;
  try {
    await api('DELETE', '/api/shortcuts/' + id);
    showMsg('Deleted!', true);
    load();
  } catch(e) { showMsg('Error: ' + e.message, false); }
}

async function restartSteam() {
  if (!confirm('Restart Steam?')) return;
  try {
    await api('POST', '/api/steam/restart');
    showMsg('Steam restarted!', true);
  } catch(e) { showMsg('Error: ' + e.message, false); }
}

load();
</script>
</body>
</html>
"""


def main():
    uvicorn.run(app, host="0.0.0.0", port=9898)


if __name__ == "__main__":
    main()
