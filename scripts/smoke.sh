#!/usr/bin/env bash
# Exercise only the isolated uv tool, including its installed Python modules.
set -euo pipefail
root=$(mktemp -d /tmp/lumabadger-release.XXXXXXXX)
export LUMABADGER_HOME="$root/home" UV_TOOL_DIR="$root/tools" UV_TOOL_BIN_DIR="$root/bin"
uv tool install --python 3.12 "$1"
cd "$root"
cli="$UV_TOOL_BIN_DIR/lumabadger-server"
python="$UV_TOOL_DIR/lumabadger-server/bin/python"
"$cli" --version | grep -Fx "lumabadger-server $2"
"$cli" setup --non-interactive </dev/null
"$cli" ffmpeg status
"$python" - "$cli" <<'PY'
import sys
from pathlib import Path
from lumabadger_server import runtime
from lumabadger_server.macos.launch_agent import build_launch_agent_plist

config = runtime.default_config_path()
assert config.is_file()
Path("agent.plist").write_text(build_launch_agent_plist(
    executable=sys.argv[1], config_path=config
))
Path("smoke.yaml").write_text("""config_version: 2
server:
  bind_address: 127.0.0.1
  port: 18751
network:
  local_discovery: false
""")
PY
plutil -lint agent.plist
"$cli" --config "$root/smoke.yaml" server &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" || true' EXIT
curl --fail --silent --show-error --retry 12 --retry-connrefused --retry-delay 1 \
  --max-time 5 http://127.0.0.1:18751/api/v1/server/info -o info.json
kill -0 "$pid"
"$python" - "$2" <<'PY'
import json
import stat
import sys
from pathlib import Path
from lumabadger_server import runtime
from lumabadger_server.config import AppConfig
from lumabadger_server.discovery.bonjour import server_id_for

info = json.loads(Path("info.json").read_text())
assert info["version"] == sys.argv[1], info
assert info["server_id"] == server_id_for(AppConfig().server.name), info
sock = runtime.admin_socket_path()
assert sock.is_socket() and stat.S_IMODE(sock.stat().st_mode) == 0o600
PY
