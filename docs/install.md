# Installation

LumaBadger is distributed as a `uv` tool rather than a bundled `.app`. `uv` pins
the interpreter, installs the dependencies into an isolated tool environment,
and exposes the `lumabadger-server` shim on `PATH`. Nothing is quarantined, so no
notarization step is required.

## Install

**RC1 is a fresh installation.** Stop any OpenVideo server using the same
port before starting LumaBadger. Leave its data in place. LumaBadger uses
`~/Library/Application Support/LumaBadger`, `LUMABADGER_HOME` and the
`com.lumabadger.server` agent. Add your folders again and pair
[LumaBadger Player](https://github.com/LumaBadger/lumabadger-ios) with a new PIN.
Configuration, history, downloads and pairings are not imported.

Use the checkout instructions below until RC1 is published. After publication:

```bash
uv tool install --prerelease=allow "lumabadger-server[ui]==1.0.0rc1"
lumabadger-server setup
lumabadger-server agent install
```

The `[ui]` extra pulls in the window dependencies the local admin window needs.
It is macOS-only; leave it off in Linux CI or on a headless server.

To install a specific release from its Git tag:

```bash
uv tool install --from "lumabadger-server[ui] @ git+https://github.com/LumaBadger/lumabadger-server@v1.0.0-rc.1" lumabadger-server
```

To install from a checkout instead:

```bash
cd /path/to/lumabadger-server
uv tool install --from ".[ui]" lumabadger-server
```

`setup` creates the Application Support directories, downloads the pinned
`ffmpeg` and `ffprobe` builds for the current architecture into
`~/Library/Application Support/LumaBadger/bin/` (verified against recorded
SHA-256 digests), and writes a default `config.yaml`.

At the end of `setup` it offers to configure the basic settings. Answer
`y` and the wizard walks through the server name (defaulting to your
machine's hostname), the bind address and port, whether the server should
advertise itself on the local network (on by default), and your first media
source folder. For the media source, drag the folder into the terminal window
so the path is pasted for you; the path is checked to be an existing
readable directory before it is saved. Add more folders one at a time,
then press Return to finish. Duplicate folders are ignored. Use
`lumabadger-server setup --non-interactive` for scripted installs. Setup also
skips the wizard without a terminal. New unattended installs have no sources. Answer `n` to skip the wizard and edit
`config.yaml` yourself.

`agent install` registers `com.lumabadger.server` as a LaunchAgent, so the server
starts at login and is restarted if it exits. Launchd does not inherit a login
shell `PATH`, so the plist invokes the absolute shim path and passes `--config`
explicitly. Application logs go to `~/Library/Application Support/LumaBadger/logs/server.log`,
which rotates at 5 MiB and keeps five backups. The LaunchAgent sends unexpected
interpreter-level startup output and crashes to `server.error.log`; ordinary
application logs never go there. The former top-level `install-agent`,
`uninstall-agent`, and `restart` commands remain as hidden deprecated aliases.

## Check server state

```bash
lumabadger-server status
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
lumabadger-server server
```

Add `--background` to detach it when the command exits. Application logs are
written to `~/Library/Application Support/LumaBadger/logs/server.log`, rotating
at 5 MiB with five backups; a foreground run on a terminal also prints them. The
detached process discards stdout and appends only interpreter-level startup
failures and crashes to `server.error.log` in the same directory. The command
prints the new PID, the application log path, and the startup-error log path. It
refuses to start if the configured address already answers.

Background starts record their PID in
`~/Library/Application Support/LumaBadger/server.pid`. Use
`lumabadger-server server stop` to send SIGTERM (escalating to SIGKILL after ten
seconds) and remove the file, or `lumabadger-server server restart` to stop and
start a fresh background process. A stale PID file is removed automatically; a
PID that belongs to another program is never signaled. A PID the command cannot
verify (for example when the process table cannot be read) is never signaled
either: the command reports the problem, keeps the PID file, and
`server restart` aborts instead of starting a second server. Foreground servers
and the LaunchAgent are not tracked by this file: use ++ctrl+c++ or
`lumabadger-server agent restart` for those.

## Manage the media binaries

```bash
lumabadger-server ffmpeg status
lumabadger-server ffmpeg install --force
lumabadger-server ffmpeg update
```

The server also refreshes the managed binaries on startup: it compares the
installed `ffmpeg` build against the pinned version and updates it when the
installed build is older. Binaries configured explicitly in `config.yaml` as
`binaries.ffmpeg` or `binaries.ffprobe` are never replaced, and the refresh
only ever touches the managed copies in
`~/Library/Application Support/LumaBadger/bin/`.

## Grant access to protected folders

macOS protects `~/Desktop`, `~/Documents`, `~/Downloads`, and the Photos
library. A server started by launchd runs without a login session, so it can
never raise the consent prompt macOS shows for a foreground app: reads there
fail with `EPERM` until the server binary is granted Full Disk Access.

1. Open **System Settings > Privacy & Security > Full Disk Access**.
2. Unlock the pane with the lock button.
3. Press **+** and select the server binary. `uv tool install` puts the shim
   in `~/.local/bin/lumabadger-server`; the LaunchAgent runs that same absolute
   shim path, so one entry authorizes both the agent and a foreground run.
4. Turn on the toggle next to the entry and restart the server with
   `lumabadger-server agent restart`.

While the permission is missing, the API answers `403` with a message that
names the binary to authorize instead of a generic failure, and
`lumabadger-server status --doctor` lists the affected source as
`permission denied`.

To confirm the setup on a fresh macOS account, sign in to a new user, install
the server there, point a source at that account's `Documents` folder, and
check that browsing fails with `403` before the permission is granted and
succeeds after it is.

## Update

```bash
lumabadger-server upgrade
```

One command does the whole update: it upgrades the installed package, refreshes
the pinned media binaries when the pinned build changed, and restarts the
LaunchAgent so the new code is what serves your clients.

The command only works when LumaBadger is installed as a `uv` tool. If it is
not, it stops with a message that explains how to install it that way instead.

### Upgrade mechanics

Three separate things happen when you upgrade, and they are worth knowing
about:

1. `uv tool upgrade lumabadger-server` replaces the package inside the tool
   environment and the shim in `~/.local/bin`. Nothing that is already
   running changes: the running LaunchAgent keeps the old process and the old
   code until it is restarted.
2. The managed media binaries are refreshed by the *new* code, so the pinned
   `ffmpeg` build matches the release you just installed.
3. `lumabadger-server agent restart` stops the old LaunchAgent process and
   starts a new one. That restart is the moment the new code takes effect.

Upgrading without restarting the agent leaves the old version serving. The
`lumabadger-server upgrade` command performs the restart for you.

### Release candidates

To opt into a published candidate, run
`uv tool install --reinstall --prerelease=allow "lumabadger-server[ui]==X.Y.ZrcN"`,
substituting the published version. Restart an installed agent. Use a stable
version to leave the candidate channel.

### Pinning and rollback

Pin a release to stay on it:

```bash
uv tool install --reinstall --prerelease=allow "lumabadger-server[ui]==1.0.0rc1"
lumabadger-server agent restart
```

Repeat the `[ui]` extra on every reinstall. A reinstall without it drops the
window dependencies, and `lumabadger-server admin` then explains how to put
them back.

Roll back the same way: install the older version with `--reinstall` and
restart the agent.

## Uninstall

```bash
lumabadger-server agent uninstall
uv tool uninstall lumabadger-server
```

The Application Support directory is left in place so configuration and history
survive a reinstall.

## Optional admin window

Install the optional window dependencies with the `ui` extra. The extra is
macOS-only; do not install it in Linux CI or on a headless server. From PyPI
the extra belongs to the package request itself:

```bash
uv tool install --prerelease=allow "lumabadger-server[ui]==1.0.0rc1"
```

From a checkout it belongs to the `--from` requirement:

```bash
cd /path/to/lumabadger-server
uv tool install --from ".[ui]" lumabadger-server
```

Reinstalling later drops the window dependencies unless the extra is repeated:

```bash
uv tool install --reinstall "lumabadger-server[ui]"
```

Without the extra, `admin` explains how to install it. The window needs a
logged-in macOS GUI session; use the HTTP API for headless setups.

## Versioning

The package version is derived from Git tags by `hatch-vcs`; do not edit a
version literal. A `v1.0.0` tag produces `1.0.0`. Untagged commits produce
development versions based on the nearest Git tag. The release
candidate tag `v1.0.0-rc.1` produces `1.0.0rc1`. When version metadata is
unavailable, Hatch uses the fallback version configured in `pyproject.toml`. The generated `lumabadger_server/_version.py` is ignored
and is not committed.

`lumabadger-server --version` prints the package version, the resolved
configuration path and whether it exists, and the managed FFmpeg version and
path. Copy only the first line into a public bug report. The package
version is separate from the API `capability_version` that clients use for
feature negotiation.

## Reporting a problem

`lumabadger-server status --doctor` prints the normal status report followed
by a diagnostics block ready to paste into a GitHub issue. It covers the
package and capability versions, the configuration and its validation
result, ffmpeg and ffprobe availability, the database integrity check,
the state, size, format version and entry count of `media_identifiers.json`,
cache and transcode directory sizes, the admin socket and its mode, the
LaunchAgent state, and a read probe of every configured source
(`readable`, `permission denied`, `missing`, or `not a directory`). The
command always exits zero so the report can be copied even when something is
broken. Share only the fenced report. It omits paths, server and source
names, source IDs, addresses and raw configuration errors. Source numbers
follow configuration order. The normal status output above it is for local
use and can include identifying details.

## Development

```bash
uv venv
uv sync
uv run lumabadger-server --config config.yaml
```

`server` is the default command, so `uv run lumabadger-server --config
config.yaml server` is equivalent. `serve` remains as a hidden alias so
LaunchAgents installed earlier keep working. Run `uv lock` after changing
dependencies.

CI checks the lockfile, Ruff format and lint, `ty`, and unit tests. Linux runs
Python 3.12 through 3.15; `macos-15` runs the floor and newest Python. CI never
installs the `ui` extra, because pywebview needs macOS GUI libraries. The wheel
packaging test is opt-in with `LUMABADGER_PACKAGING_TEST=1` and runs locally;
CI does not build wheels.

On startup, the server initializes its SQLite schema at
`~/Library/Application Support/LumaBadger/database/lumabadger.db`. Configuration
fields may be omitted to use the documented defaults; configured source paths
must be absolute.
