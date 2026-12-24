"""Optional native window that presents the admin API to a local user."""

import base64
import importlib
from importlib.resources import files
from typing import Any

from lumabadger_server.admin.bridge import AdminBridge
from lumabadger_server.admin.client import AdminClient


class AdminUiUnavailable(Exception):
    """Raised when the optional window dependencies are not installed."""


ADMIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LumaBadger Admin</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #f5f6f8;
    --card: #ffffff;
    --text: #1c1f24;
    --muted: #6a7280;
    --line: #dfe3e9;
    --accent: #b64112;
    --danger: #b3362f;
    --warn-bg: #fff4d6;
    --warn-text: #6b4c00;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #171a1f;
      --card: #1f2329;
      --text: #e8eaed;
      --muted: #9aa3af;
      --line: #323842;
      --accent: #ff9e4e;
      --danger: #e0736c;
      --warn-bg: #40350f;
      --warn-text: #f0d18a;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 18px 24px;
    border-bottom: 1px solid var(--line);
    background: var(--card);
  }
  h1 { margin: 0; font-size: 20px; }
  h2 { margin: 0 0 4px; font-size: 16px; }
  h3 { margin: 18px 0 6px; font-size: 14px; }
  p { margin: 6px 0; }
  .muted { color: var(--muted); font-size: 13px; }
  .hidden { display: none; }
  main { padding: 20px 24px 48px; display: grid; gap: 18px; max-width: 920px; }
  section {
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 18px;
  }
  .banner { margin: 0; padding: 10px 24px; font-size: 13px; }
  .banner.info { background: var(--card); color: var(--muted); }
  .banner.warn { background: var(--warn-bg); color: var(--warn-text); }
  .banner.error { background: #fbe3e1; color: #7a1f19; }
  .warning {
    background: var(--warn-bg);
    color: var(--warn-text);
    padding: 10px 12px;
    border-radius: 8px;
    font-size: 13px;
    margin: 8px 0 14px;
  }
  button {
    font: inherit;
    border: 1px solid var(--line);
    background: var(--card);
    color: var(--text);
    border-radius: 7px;
    padding: 7px 13px;
    cursor: pointer;
  }
  button:hover:not(:disabled) { border-color: var(--accent); }
  button:disabled { opacity: 0.55; cursor: default; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button.danger { color: var(--danger); border-color: var(--danger); }
  button.small { padding: 3px 9px; font-size: 12px; }
  .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .row.end { justify-content: flex-end; }
  .actions { display: flex; gap: 8px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px 18px; }
  .field { display: grid; gap: 4px; }
  .field span { font-size: 12px; color: var(--muted); }
  input[type="text"], input[type="number"], textarea {
    font: inherit;
    width: 100%;
    padding: 7px 9px;
    border-radius: 7px;
    border: 1px solid var(--line);
    background: var(--bg);
    color: var(--text);
  }
  input[type="checkbox"] { justify-self: start; width: 17px; height: 17px; }
  textarea { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
  dl { display: grid; grid-template-columns: 130px 1fr; gap: 6px 14px; margin: 12px 0 0; }
  dt { color: var(--muted); }
  dd { margin: 0; overflow-wrap: anywhere; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
  table { width: 100%; border-collapse: collapse; margin-top: 12px; }
  th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--line); }
  th { font-size: 12px; color: var(--muted); font-weight: 600; }
  table.sources td { vertical-align: top; }
  table.sources td:nth-child(3) input { min-width: 200px; }
  .hint {
    display: inline-block;
    margin-left: 5px;
    width: 15px; height: 15px;
    line-height: 15px;
    text-align: center;
    border-radius: 50%;
    border: 1px solid var(--line);
    color: var(--muted);
    font-size: 10px;
    cursor: help;
  }
  .pin {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 34px;
    letter-spacing: 6px;
    margin-top: 10px;
  }
  .overlay {
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.35);
    display: flex; align-items: center; justify-content: center; padding: 24px;
  }
  .dialog { background: var(--card); border-radius: 10px; padding: 20px; max-width: 420px; }
</style>
</head>
<body>
<header>
  <img src="data:image/png;base64,__MASCOT__" width="48" height="48" alt=""
       style="border-radius: 11px">
  <div style="flex: 1">
    <h1 id="server-name">LumaBadger</h1>
    <p id="server-meta" class="muted">Connecting to the server...</p>
  </div>
  <div class="actions">
    <button id="refresh">Refresh</button>
    <button id="restart" class="danger hidden" title="Restart the LumaBadger server so it picks up new settings.">Restart server</button>
  </div>
</header>
<div id="banner" class="banner hidden"></div>
<main>
  <section>
    <h2>Server</h2>
    <p class="muted">This window talks to the server over a private local socket. Closing it does not stop the server.</p>
    <dl>
      <dt>Configuration</dt><dd id="status-config">-</dd>
      <dt>Database</dt><dd id="status-database">-</dd>
      <dt>ffmpeg</dt><dd id="status-ffmpeg">-</dd>
      <dt>ffprobe</dt><dd id="status-ffprobe">-</dd>
    </dl>
  </section>

  <section>
    <h2>Paired devices</h2>
    <p class="muted">Revoking a device forces it to pair again before it can stream.</p>
    <table>
      <thead>
        <tr><th>Name</th><th>Device ID</th><th>Paired</th><th>Last seen</th><th></th></tr>
      </thead>
      <tbody id="devices-body"></tbody>
    </table>
    <p id="devices-empty" class="muted">No devices are paired.</p>
    <div class="row" style="margin-top: 12px">
      <button id="pair" class="primary">Generate pairing PIN</button>
    </div>
    <div id="pin"></div>
  </section>

  <section>
    <h2>Settings</h2>
    <p class="muted">Saving writes config.yaml. The running server keeps its current settings until it restarts.</p>
    <div id="settings-form" class="grid"></div>
    <h3>Sources</h3>
    <p class="muted">Folders the server may stream from. Pick a folder, then edit the id, name, path, or enabled flag before saving.</p>
    <table class="sources">
      <thead>
        <tr>
          <th title="Unique prefix used in client paths and media IDs.">ID</th>
          <th title="Display name shown to clients.">Name</th>
          <th title="Absolute folder path. Streams stay inside it.">Path</th>
          <th title="Disabled sources are not listed or browsable.">Enabled</th>
          <th></th>
        </tr>
      </thead>
      <tbody id="sources-body"></tbody>
    </table>
    <p id="sources-empty" class="muted">No sources are configured.</p>
    <div class="row" style="margin-top: 10px">
      <button id="add-source">Add folder…</button>
      <span id="sources-message" class="muted"></span>
    </div>
    <div class="row" style="margin-top: 12px">
      <button id="save-settings" class="primary">Save settings</button>
      <span id="settings-message" class="muted"></span>
    </div>
  </section>

  <section>
    <h2>Advanced</h2>
    <p class="warning">Do not edit these values unless you know what you are doing.</p>
    <div id="advanced-form" class="grid"></div>
    <div class="row" style="margin-top: 12px">
      <button id="save-advanced" class="primary">Save advanced settings</button>
      <span id="advanced-message" class="muted"></span>
    </div>
  </section>

  <section>
    <h2>Maintenance</h2>
    <p class="muted">Cache clearing removes derived thumbnails, subtitles, and transcodes. The database holds paired devices and playback history.</p>
    <div class="row" style="margin-top: 12px">
      <button id="clear-cache">Clear cache</button>
      <button id="optimize-db">Optimize database</button>
    </div>
    <div class="row" style="margin-top: 14px">
      <input id="reset-confirm" type="text" placeholder="Type RESET to confirm" style="max-width: 220px">
      <button id="reset-db" class="danger">Reset database</button>
    </div>
    <p id="maintenance-message" class="muted"></p>
  </section>
</main>
<script>
const FIELDS = [
  { path: "config_version", label: "Configuration schema version", type: "number", min: 1, locked: true, hint: "Managed by the server to identify and migrate the configuration schema." },
  { path: "server.name", label: "Server name", type: "text", hint: "Shown to clients and used for the Bonjour service name; anything after the first dot is ignored." },
  { path: "server.port", label: "Port", type: "number", min: 1, max: 65535, hint: "TCP port for the API and streams. Restart after changing it." },
  { path: "server.bind_address", label: "Bind address", type: "text", hint: "0.0.0.0 listens everywhere; 127.0.0.1 only on this Mac." },
  { path: "network.local_discovery", label: "Advertise on the local network", type: "checkbox", hint: "Advertise the server over Bonjour so local clients can find it." },
  { path: "network.remote_access_enabled", label: "Allow connections from other devices", type: "checkbox", hint: "When off, direct connections from other devices are blocked; the bind address controls which network connections the server can receive." },
  { path: "network.trusted_proxies", label: "Trusted proxies (comma separated)", type: "list", hint: "Proxy IPs or CIDRs whose forwarded client address is trusted." },
  { path: "network.advertised_urls", label: "Advertised URLs (comma separated)", type: "list", hint: "Client-facing http/https base URLs for a proxy, VPN, or DDNS; HTTPS recommended." },
  { path: "pairing.pin_ttl_seconds", label: "Pairing PIN lifetime (seconds)", type: "number", min: 30, max: 2592000, hint: "How long an issued pairing PIN stays valid before it expires." },
  { path: "pairing.pin_max_uses", label: "Pairing PIN uses", type: "number", min: 1, max: 100, hint: "How many devices one issued PIN can pair before it stops working." },
  { path: "playback.max_simultaneous_transcodes", label: "Max simultaneous transcodes", type: "number", min: 1, hint: "Concurrent HLS sessions; extra requests get 429." },
  { path: "playback.hardware_acceleration", label: "Hardware acceleration", type: "checkbox", hint: "Use VideoToolbox encoders when available." },
  { path: "playback.preferred_video_codec", label: "Preferred video codec", type: "text", hint: "h264 or hevc; anything else falls back to h264." },
  { path: "playback.preferred_audio_codec", label: "Preferred audio codec", type: "text", hint: "aac or mp3; anything else falls back to aac." },
  { path: "playback.session_idle_timeout_seconds", label: "Session idle timeout (seconds)", type: "number", min: 30, hint: "Stop idle HLS sessions and delete their files after this." },
  { path: "playback.hls_segment_seconds", label: "HLS segment length (seconds)", type: "number", min: 1, max: 30, hint: "Segment length in seconds (1-30)." },
  { path: "playback.disk_buffer_percent", label: "Playback disk free buffer (% of volume)", type: "number", min: 0, max: 50, hint: "Refuse new HLS sessions while free space is at or below this percent of the transcode volume." },
  { path: "playback.transcode_cache_quota_gb", label: "HLS transcode cache quota (GB)", type: "number", min: 0, hint: "Stop least recently accessed HLS sessions when scratch usage exceeds this. 0 disables." },
  { path: "cache.thumbnail_max_dimension", label: "Thumbnail max dimension", type: "number", min: 1, hint: "Longest edge of generated thumbnails in pixels." },
  { path: "cache.cache_retention_days", label: "Cache retention (days)", type: "number", min: 0, hint: "Delete cache files older than this at startup. 0 disables." },
  { path: "download.ttl_hours", label: "Download artifact retention (hours)", type: "number", min: 1, hint: "Delete finished conversion artifacts this many hours after they become ready." },
  { path: "download.ack_grace_seconds", label: "Download delete-after-ack grace (seconds)", type: "number", min: 0, hint: "Keep an artifact this long after a client acknowledges it, so interrupted clients can retry." },
  { path: "download.conversion_sessions", label: "Conversion sessions", type: "number", min: 1, hint: "Concurrent ffmpeg conversions for downloads, separate from playback transcodes." },
  { path: "download.disk_buffer_percent", label: "Disk free buffer (% of volume)", type: "number", min: 0, max: 50, hint: "Refuse new conversions while free space is at or below this percent of the volume." },
  { path: "download.max_active_jobs_per_device", label: "Max active download jobs per device", type: "number", min: 1, hint: "Maximum queued or converting download jobs a single device may have." },
  { path: "download.queue_depth", label: "Download queue depth", type: "number", min: 0, hint: "Maximum jobs waiting for a conversion slot; extra requests get 429." },
  { path: "binaries.ffmpeg", label: "ffmpeg path override", type: "text", optional: true, hint: "Absolute ffmpeg path. Blank uses the managed copy, then PATH." },
  { path: "binaries.ffprobe", label: "ffprobe path override", type: "text", optional: true, hint: "Absolute ffprobe path. Blank uses the managed copy, then PATH." },
  { path: "logging.level", label: "Log level", type: "text", hint: "DEBUG, INFO, WARNING, ERROR, or CRITICAL. DEBUG adds probe results, ffmpeg commands, and cache detail." }
];

// Settings listed here move to the Advanced section. They are tuning knobs:
// a wrong value can lock clients out, break playback, or fill the disk.
const ADVANCED_PATHS = [
  "network.trusted_proxies",
  "network.advertised_urls",
  "pairing.pin_ttl_seconds",
  "pairing.pin_max_uses",
  "playback.max_simultaneous_transcodes",
  "playback.hardware_acceleration",
  "playback.preferred_video_codec",
  "playback.preferred_audio_codec",
  "playback.session_idle_timeout_seconds",
  "playback.hls_segment_seconds",
  "playback.disk_buffer_percent",
  "playback.transcode_cache_quota_gb",
  "cache.thumbnail_max_dimension",
  "cache.cache_retention_days",
  "download.ttl_hours",
  "download.ack_grace_seconds",
  "download.conversion_sessions",
  "download.disk_buffer_percent",
  "download.max_active_jobs_per_device",
  "download.queue_depth",
  "binaries.ffmpeg",
  "binaries.ffprobe",
  "logging.level"
];

function isAdvanced(field) {
  return ADVANCED_PATHS.indexOf(field.path) !== -1;
}

let settingsState = null;
let booted = false;
let bannerMessage = "";
let bannerKind = "";

const RESTART_BANNER = "Settings on disk differ from the running server. Restart to apply them.";
const MANUAL_RESTART_BANNER = "Settings on disk differ from the running server. Restart the server from the terminal to apply them.";

function el(id) {
  return document.getElementById(id);
}

function getPath(object, path) {
  return path.split(".").reduce(function (value, key) {
    return value == null ? undefined : value[key];
  }, object);
}

function setPath(object, path, value) {
  const keys = path.split(".");
  let target = object;
  for (let index = 0; index < keys.length - 1; index += 1) {
    if (target[keys[index]] == null || typeof target[keys[index]] !== "object") {
      target[keys[index]] = {};
    }
    target = target[keys[index]];
  }
  target[keys[keys.length - 1]] = value;
}

async function call(method) {
  const args = Array.prototype.slice.call(arguments, 1);
  if (!window.pywebview || !window.pywebview.api) {
    throw new Error("The admin bridge is not ready yet.");
  }
  const result = await window.pywebview.api[method].apply(window.pywebview.api, args);
  if (!result || result.ok !== true) {
    throw new Error((result && result.error) || "The request failed.");
  }
  return result.data;
}

function showBanner(message, kind) {
  const banner = el("banner");
  bannerMessage = message || "";
  bannerKind = kind || "";
  if (!message) {
    banner.className = "banner hidden";
    banner.textContent = "";
    return;
  }
  banner.textContent = message;
  banner.className = "banner " + (kind || "info");
}

function clearBanner() {
  showBanner("", "");
}

function bannerIs(message) {
  return bannerMessage === message;
}

function formatTime(seconds) {
  if (!seconds) return "-";
  return new Date(seconds * 1000).toLocaleString();
}

function busy(button, task) {
  button.disabled = true;
  return Promise.resolve().then(task).finally(function () {
    button.disabled = false;
  });
}

function ask(message) {
  return new Promise(function (resolve) {
    const overlay = document.createElement("div");
    overlay.className = "overlay";
    const dialog = document.createElement("div");
    dialog.className = "dialog";
    const text = document.createElement("p");
    text.textContent = message;
    const actions = document.createElement("div");
    actions.className = "row end";
    const cancel = document.createElement("button");
    cancel.textContent = "Cancel";
    const confirm = document.createElement("button");
    confirm.textContent = "Confirm";
    confirm.className = "danger";
    function close(result) {
      overlay.remove();
      resolve(result);
    }
    cancel.addEventListener("click", function () { close(false); });
    confirm.addEventListener("click", function () { close(true); });
    actions.appendChild(cancel);
    actions.appendChild(confirm);
    dialog.appendChild(text);
    dialog.appendChild(actions);
    overlay.appendChild(dialog);
    document.body.appendChild(overlay);
  });
}

async function loadStatus() {
  const status = await call("get_status");
  el("server-name").textContent = status.name;
  el("server-meta").textContent = "Version " + status.version + " - listening on " +
    status.bind_address + ":" + status.port + " - " + status.paired_devices +
    (status.paired_devices === 1 ? " paired device" : " paired devices");
  el("status-config").textContent = status.config_path;
  el("status-database").textContent = status.database_path;
  el("status-ffmpeg").textContent = status.ffmpeg;
  el("status-ffprobe").textContent = status.ffprobe;
  updateRestartButton(status);
  updateRestartBanner(status);
}

function updateRestartButton(status) {
  const button = el("restart");
  const available = Boolean(status.restart_available);
  button.className = available ? "danger" : "danger hidden";
  button.title = available
    ? "Restart the LumaBadger server."
    : (status.restart_detail || "This server cannot restart itself.");
}

function updateRestartBanner(status) {
  if (status.restart_required) {
    showBanner(
      status.restart_available ? RESTART_BANNER : MANUAL_RESTART_BANNER,
      "warn"
    );
    return;
  }
  if (bannerIs(RESTART_BANNER) || bannerIs(MANUAL_RESTART_BANNER)) {
    clearBanner();
  }
}

function renderSettings() {
  const form = el("settings-form");
  const advancedForm = el("advanced-form");
  form.textContent = "";
  advancedForm.textContent = "";
  FIELDS.forEach(function (field) {
    const label = document.createElement("label");
    label.className = "field";
    const caption = document.createElement("span");
    caption.textContent = field.label;
    if (field.hint) {
      caption.title = field.hint;
      const hint = document.createElement("span");
      hint.className = "hint";
      hint.textContent = "?";
      hint.title = field.hint;
      caption.appendChild(hint);
    }
    const input = document.createElement("input");
    if (field.hint) input.title = field.hint;
    const value = getPath(settingsState, field.path);
    if (field.type === "checkbox") {
      input.type = "checkbox";
      input.checked = Boolean(value);
    } else if (field.type === "number") {
      input.type = "number";
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
      input.value = value == null ? "" : String(value);
    } else {
      input.type = "text";
      input.value = Array.isArray(value) ? value.join(", ") : (value == null ? "" : String(value));
    }
    input.dataset.path = field.path;
    input.dataset.kind = field.type;
    input.dataset.optional = field.optional ? "true" : "false";
    if (field.locked) input.disabled = true;
    label.appendChild(caption);
    label.appendChild(input);
    (isAdvanced(field) ? advancedForm : form).appendChild(label);
  });
  renderSources(settingsState.sources || []);
}

function sourceRow(source) {
  const row = document.createElement("tr");
  row._source = Object.assign({}, source);
  ["id", "name", "path"].forEach(function (key) {
    const cell = document.createElement("td");
    const input = document.createElement("input");
    input.type = "text";
    input.spellcheck = false;
    input.dataset.key = key;
    input.value = source[key] == null ? "" : String(source[key]);
    cell.appendChild(input);
    row.appendChild(cell);
  });
  const enabledCell = document.createElement("td");
  const enabled = document.createElement("input");
  enabled.type = "checkbox";
  enabled.dataset.key = "enabled";
  enabled.checked = source.enabled !== false;
  enabledCell.appendChild(enabled);
  row.appendChild(enabledCell);
  const actions = document.createElement("td");
  const remove = document.createElement("button");
  remove.className = "danger small";
  remove.textContent = "Remove";
  remove.addEventListener("click", function () {
    row.remove();
    updateSourcesEmpty();
  });
  actions.appendChild(remove);
  row.appendChild(actions);
  return row;
}

function renderSources(sources) {
  const body = el("sources-body");
  body.textContent = "";
  sources.forEach(function (source) {
    body.appendChild(sourceRow(source));
  });
  updateSourcesEmpty();
}

function updateSourcesEmpty() {
  el("sources-empty").className = el("sources-body").children.length ? "hidden" : "muted";
}

function collectSources() {
  const sources = [];
  const rows = el("sources-body").querySelectorAll("tr");
  for (let index = 0; index < rows.length; index += 1) {
    const source = Object.assign({}, rows[index]._source || {});
    const inputs = rows[index].querySelectorAll("[data-key]");
    for (let field = 0; field < inputs.length; field += 1) {
      const input = inputs[field];
      const key = input.dataset.key;
      source[key] = key === "enabled" ? input.checked : input.value.trim();
    }
    if (!source.id || !source.name || !source.path) {
      throw new Error("Every source needs an id, name, and path.");
    }
    sources.push(source);
  }
  return sources;
}

async function addSource() {
  const message = el("sources-message");
  message.textContent = "";
  const picked = await call("choose_source_folder");
  if (!picked) {
    message.textContent = "No folder was selected.";
    return;
  }
  el("sources-body").appendChild(sourceRow({
    id: picked.id,
    name: picked.name,
    path: picked.path,
    enabled: true
  }));
  updateSourcesEmpty();
}

async function loadSettings() {
  const snapshot = await call("get_settings");
  if (snapshot.values) {
    settingsState = snapshot.values;
    renderSettings();
  }
  el("settings-message").textContent = snapshot.error || "";
}

function collectSettings() {
  const values = JSON.parse(JSON.stringify(settingsState));
  const inputs = document.querySelectorAll("input[data-path]");
  for (let index = 0; index < inputs.length; index += 1) {
    const input = inputs[index];
    const kind = input.dataset.kind;
    let value;
    if (kind === "checkbox") {
      value = input.checked;
    } else if (kind === "number") {
      value = input.value === "" ? null : Number(input.value);
    } else if (kind === "list") {
      value = input.value.split(",").map(function (item) {
        return item.trim();
      }).filter(Boolean);
    } else if (input.dataset.optional === "true" && input.value.trim() === "") {
      value = null;
    } else {
      value = input.value;
    }
    setPath(values, input.dataset.path, value);
  }
  values.sources = collectSources();
  return values;
}

async function saveSettings(message) {
  message.textContent = "";
  let values;
  try {
    values = collectSettings();
  } catch (error) {
    message.textContent = error.message;
    return;
  }
  try {
    const snapshot = await call("save_settings", values);
    settingsState = snapshot.values;
    renderSettings();
    message.textContent = snapshot.restart_required
      ? "Saved. Restart the server to apply the new settings."
      : "Saved.";
    for (const warning of snapshot.source_warnings || []) {
      message.textContent += " Source warning: " + warning + ".";
    }
    loadStatus().catch(function () {});
  } catch (error) {
    message.textContent = error.message;
  }
}

async function loadDevices() {
  const devices = await call("list_devices");
  const body = el("devices-body");
  body.textContent = "";
  el("devices-empty").className = devices.length ? "hidden" : "muted";
  devices.forEach(function (device) {
    const row = document.createElement("tr");
    const cells = [device.name, device.id, formatTime(device.paired_at), formatTime(device.last_seen_at)];
    cells.forEach(function (value) {
      const cell = document.createElement("td");
      cell.textContent = value == null ? "-" : value;
      row.appendChild(cell);
    });
    const actions = document.createElement("td");
    const button = document.createElement("button");
    button.textContent = "Revoke";
    button.className = "danger small";
    button.addEventListener("click", function () {
      ask("Remove " + device.name + "? The device must pair again and its playback history is deleted.").then(function (confirmed) {
        if (!confirmed) return;
        busy(button, function () {
          return call("revoke_device", device.id).then(loadDevices).then(loadStatus).catch(function (error) {
            showBanner(error.message, "error");
          });
        });
      });
    });
    actions.appendChild(button);
    row.appendChild(actions);
    body.appendChild(row);
  });
}

async function createPin() {
  const target = el("pin");
  try {
    const data = await call("create_pin");
    target.textContent = "";
    const code = document.createElement("div");
    code.className = "pin";
    code.textContent = data.pin;
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = "Enter this PIN on the client before " +
      new Date(data.expires_at * 1000).toLocaleTimeString() + ".";
    target.appendChild(code);
    target.appendChild(note);
  } catch (error) {
    target.textContent = error.message;
  }
}

function maintenanceMessage(message) {
  el("maintenance-message").textContent = message;
}

function boot() {
  if (booted) return;
  booted = true;
  el("refresh").addEventListener("click", function (event) {
    busy(event.target, refreshAll);
  });
  el("save-settings").addEventListener("click", function (event) {
    busy(event.target, function () { return saveSettings(el("settings-message")); });
  });
  el("save-advanced").addEventListener("click", function (event) {
    busy(event.target, function () { return saveSettings(el("advanced-message")); });
  });
  el("add-source").addEventListener("click", function (event) {
    busy(event.target, addSource).catch(function (error) {
      el("sources-message").textContent = error.message;
    });
  });
  el("pair").addEventListener("click", function (event) {
    busy(event.target, createPin);
  });
  el("clear-cache").addEventListener("click", function (event) {
    busy(event.target, async function () {
      const result = await call("clear_cache");
      maintenanceMessage(result.message + " (" + result.removed_files + " files removed)");
    }).catch(function (error) { maintenanceMessage(error.message); });
  });
  el("optimize-db").addEventListener("click", function (event) {
    busy(event.target, async function () {
      const result = await call("optimize_database");
      maintenanceMessage(result.message + " (" + result.removed_records + " playback records for unpaired devices removed).");
    }).catch(function (error) { maintenanceMessage(error.message); });
  });
  el("reset-db").addEventListener("click", async function () {
    const confirmation = el("reset-confirm").value.trim();
    if (confirmation !== "RESET") {
      maintenanceMessage("Type RESET to enable the database reset.");
      return;
    }
    if (!(await ask("Delete all paired devices and playback history? This cannot be undone."))) return;
    try {
      const result = await call("reset_database", confirmation);
      maintenanceMessage(result.message + ".");
      el("reset-confirm").value = "";
      loadDevices().catch(function () {});
      loadStatus().catch(function () {});
    } catch (error) {
      maintenanceMessage(error.message);
    }
  });
  el("restart").addEventListener("click", async function () {
    if (!(await ask("Restart the LumaBadger server now?"))) return;
    try {
      await call("restart");
      showBanner("Restart requested. The connection may drop for a few seconds.", "info");
    } catch (error) {
      showBanner(error.message, "error");
    }
  });
  refreshAll();
}

function refreshAll() {
  return Promise.all([loadStatus(), loadSettings(), loadDevices()]).then(function () {
    if (bannerKind === "error") {
      clearBanner();
    }
  }).catch(function (error) {
    showBanner(error.message, "error");
    el("server-meta").textContent = "Could not reach the LumaBadger server.";
  });
}

window.addEventListener("pywebviewready", boot);
if (window.pywebview) {
  boot();
}
</script>
</body>
</html>
""".replace(
    "__MASCOT__",
    base64.b64encode(files(__package__).joinpath("icon.png").read_bytes()).decode(
        "ascii"
    ),
)


def run_admin_ui(client: AdminClient | None = None) -> None:
    """Open the admin window and block until the user closes it."""
    try:
        webview: Any = importlib.import_module("webview")
    except ImportError as exc:
        raise AdminUiUnavailable(
            "The admin window needs the optional ui dependencies. "
            'Install them with: uv tool install "lumabadger-server[ui]"',
        ) from exc
    bridge = AdminBridge(client, webview=webview)
    window = webview.create_window(
        "LumaBadger Admin",
        html=ADMIN_HTML,
        width=980,
        height=780,
        min_size=(760, 560),
        js_api=bridge,
    )
    bridge.attach_window(window)
    webview.start()
