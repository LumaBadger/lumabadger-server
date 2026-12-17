# Installation

OpenVideo is distributed as a `uv` tool rather than a bundled `.app`. `uv` pins
the interpreter, installs the dependencies into an isolated tool environment,
and exposes the `openvideo-server` shim on `PATH`. Nothing is quarantined, so no
notarization step is required.

## Install

```bash
uv tool install --from /path/to/openvideo-server openvideo-server
openvideo-server setup
openvideo-server agent install
```

`setup` creates the Application Support directories, downloads the pinned
`ffmpeg` and `ffprobe` builds for the current architecture into
`~/Library/Application Support/OpenVideo/bin/` (verified against recorded
SHA-256 digests), and writes a default `config.yaml`.

At the end of `setup` it offers to configure the basic settings. Answer
`y` and the wizard walks through the server name (defaulting to your
machine's hostname), the bind address and port, whether the server should
advertise itself on the local network (on by default), and your first media
source folder. For the media source, drag the folder into the terminal window
so the path is pasted for you; the path is checked to be an existing
directory before it is saved. Answer `n` to skip the wizard and edit
`config.yaml` yourself.

`agent install` registers `com.openvideo.server` as a LaunchAgent, so the server
starts at login and is restarted if it exits. Launchd does not inherit a login
shell `PATH`, so the plist invokes the absolute shim path and passes `--config`
explicitly. Application logs go to `~/Library/Application Support/OpenVideo/logs/server.log`,
which rotates at 5 MiB and keeps five backups. The LaunchAgent sends unexpected
interpreter-level startup output and crashes to `server.error.log`; ordinary
application logs never go there. The former top-level `install-agent`,
`uninstall-agent`, and `restart` commands remain as hidden deprecated aliases.

## Check server state

```bash
openvideo-server status
```

It reports the configuration path and validity, whether the configured address
answers `/api/v1/server/info` (name, version, pairing state), the source count,
paired-device and playback-history totals in the database, whether the
LaunchAgent is installed, and the background server PID file state. It exits
zero even when the server is stopped; only an unreadable configuration file
fails. Pass `--config PATH` to inspect a non-default configuration.

## Run in the foreground or background

To run the server from the terminal without launchd:

```bash
openvideo-server server
```

Add `--background` to detach it when the command exits. Application logs are
written to `~/Library/Application Support/OpenVideo/logs/server.log`, rotating
at 5 MiB with five backups; a foreground run on a terminal also prints them. The
detached process discards stdout and appends only interpreter-level startup
failures and crashes to `server.error.log` in the same directory. The command
prints the new PID, the application log path, and the startup-error log path. It
refuses to start if the configured address already answers.

Background starts record their PID in
`~/Library/Application Support/OpenVideo/server.pid`. Use
`openvideo-server server stop` to send SIGTERM (escalating to SIGKILL after ten
seconds) and remove the file, or `openvideo-server server restart` to stop and
start a fresh background process. A stale PID file is removed automatically; a
PID that belongs to another program is never signaled. A PID the command cannot
verify (for example when the process table cannot be read) is never signaled
either: the command reports the problem, keeps the PID file, and
`server restart` aborts instead of starting a second server. Foreground servers
and the LaunchAgent are not tracked by this file: use ++ctrl+c++ or
`openvideo-server agent restart` for those.

## Manage the media binaries

```bash
openvideo-server ffmpeg status
openvideo-server ffmpeg install --force
openvideo-server ffmpeg update
```

## Grant access to protected folders

macOS protects `~/Desktop`, `~/Documents`, `~/Downloads`, and the Photos
library. A server started by launchd runs without a login session, so it can
never raise the consent prompt macOS shows for a foreground app: reads there
fail with `EPERM` until the server binary is granted Full Disk Access.

1. Open **System Settings > Privacy & Security > Full Disk Access**.
2. Unlock the pane with the lock button.
3. Press **+** and select the server binary. `uv tool install` puts the shim
   in `~/.local/bin/openvideo-server`; the LaunchAgent runs that same absolute
   shim path, so one entry authorizes both the agent and a foreground run.
4. Turn on the toggle next to the entry and restart the server with
   `openvideo-server agent restart`.

While the permission is missing, the API answers `403` with a message that
names the binary to authorize instead of a generic failure, and
`openvideo-server status --doctor` lists the affected source as
`permission denied`.

To confirm the setup on a fresh macOS account, sign in to a new user, install
the server there, point a source at that account's `Documents` folder, and
check that browsing fails with `403` before the permission is granted and
succeeds after it is.

## Update

Reinstall the tool and restart the agent:

```bash
uv tool install --reinstall --from /path/to/openvideo-server openvideo-server
openvideo-server agent restart
```

## Uninstall

```bash
openvideo-server agent uninstall
uv tool uninstall openvideo-server
```

The Application Support directory is left in place so configuration and history
survive a reinstall.

## Optional admin window

Install the optional window dependencies with the `ui` extra. The extra is
macOS-only; do not install it in Linux CI or on a headless server. It belongs to
the `--from` requirement; the install request stays a bare package name, because
`uv` rejects `--from . "openvideo-server[ui]"` as a conflict.

```bash
cd /path/to/openvideo-server
uv tool install --from ".[ui]" openvideo-server
```

Reinstalling later drops the window dependencies unless the extra is repeated:

```bash
uv tool install --reinstall --from "/path/to/openvideo-server[ui]" openvideo-server
```

Without the extra, `admin` explains how to install it. The window needs a
logged-in macOS GUI session; use the HTTP API for headless setups.

## Versioning

The package version is derived from Git tags by `hatch-vcs`; do not edit a
version literal. A `v0.2.0` tag produces `0.2.0`, commits after the tag produce
the guessed next patch version such as `0.2.1.dev3+gabc1234`, and a release
candidate tag `v0.2.0-rc.1` produces `0.2.0rc1`. A source archive without `.git`
falls back to `0.0.0`. The generated `openvideo_server/_version.py` is ignored
and is not committed.

`openvideo-server --version` prints the package version, the resolved
configuration path and whether it exists, and the managed FFmpeg version and
path. That is the minimum information to include in a bug report. The package
version is separate from the API `capability_version` that clients use for
feature negotiation.

## Reporting a problem

`openvideo-server status --doctor` prints the normal status report followed
by a diagnostics block ready to paste into a GitHub issue. It covers the
package and capability versions, the configuration and its validation
result, the resolved ffmpeg and ffprobe paths, the database integrity check,
cache and transcode directory sizes, the admin socket and its mode, the
LaunchAgent state, and a read probe of every configured source
(`readable`, `permission denied`, `missing`, or `not a directory`). The
command always exits zero so the report can be copied even when something is
broken. Review the output before pasting: it contains local paths and source
names.

## Development

```bash
uv venv
uv sync
uv run openvideo-server --config config.yaml
```

`server` is the default command, so `uv run openvideo-server --config
config.yaml server` is equivalent. `serve` remains as a hidden alias so
LaunchAgents installed earlier keep working. Run `uv lock` after changing
dependencies.

CI checks the lockfile, Ruff format and lint, `ty`, and unit tests. Linux runs
Python 3.12 through 3.15; `macos-15` runs the floor and newest Python. CI never
installs the `ui` extra, because pywebview needs macOS GUI libraries. The wheel
packaging test is opt-in with `OPENVIDEO_PACKAGING_TEST=1` and runs locally;
CI does not build wheels.

On startup, the server initializes its SQLite schema at
`~/Library/Application Support/OpenVideo/database/openvideo.db`. Configuration
fields may be omitted to use the documented defaults; configured source paths
must be absolute.
