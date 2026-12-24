![LumaBadger](docs/assets/lumabadger.png)

# LumaBadger Server (`lumabadger-server`)

An open-source, lightweight personal media streaming server designed as a modern
alternative to Air Video HD. Tailored specifically for macOS (Apple Silicon
first), LumaBadger Server indexes local media directories on demand, orchestrates
FFmpeg/VideoToolbox transcoding, serves HLS and Direct Play streams, extracts
thumbnails, and maintains playback state for client apps.

**Full documentation:** <https://lumabadger.org/> · [Player Support](https://lumabadger.org/support/) · [Privacy](https://lumabadger.org/privacy/) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)

[![CI](https://github.com/LumaBadger/lumabadger-server/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/LumaBadger/lumabadger-server/actions/workflows/ci.yml)
[![Docs](https://github.com/LumaBadger/lumabadger-server/actions/workflows/docs.yml/badge.svg?branch=master)](https://lumabadger.org/)
[![PyPI](https://img.shields.io/pypi/v/lumabadger-server.svg)](https://pypi.org/project/lumabadger-server/)
[![Python](https://img.shields.io/pypi/pyversions/lumabadger-server.svg)](https://pypi.org/project/lumabadger-server/)
[![Platform: macOS arm64](https://img.shields.io/badge/platform-macOS%20arm64-blue.svg)](#requirements)
[![License](https://img.shields.io/github/license/LumaBadger/lumabadger-server.svg)](LICENSE)
[![Contributions welcome](https://img.shields.io/badge/contributions-welcome-brightgreen.svg)](CONTRIBUTING.md)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow.svg)](https://www.buymeacoffee.com/JesseAlmanrode)
[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/LumaBadger/lumabadger-server?utm_source=readme&utm_medium=badge)

## Philosophy

- **No media center bloat.** Not an all-in-one catalog manager like Plex or
  Jellyfin. No forced web scrapers, TVDB/TMDB dependencies, or complex
  user-management tiers.
- **File-system first.** Directory contents are browsed live on demand; files
  are not constantly ingested into a massive catalog database.
- **Direct Play first.** Stream originals when compatible, remux when codecs
  match, and transcode on demand only when necessary.
- **Hardware-accelerated.** Uses Apple Silicon's `VideoToolbox` via FFmpeg.
- **Local sovereignty.** No mandatory cloud accounts or external relays.
  Operates locally via Bonjour/mDNS and remotely via HTTPS or a VPN overlay.

## What it does

- **FastAPI REST API** with OpenAPI docs and async byte-range streaming.
- **Sandboxed virtual file browser** over configured source folders.
- **`ffprobe` metadata**, cached per file size and modification time.
- **HLS quality ceilings.** Choose 480p, 720p or 1080p without upscaling.
- **Direct Play, remux, or HLS** with `h264_videotoolbox` and `libx264` fallback.
- **Thumbnails** captured near 10% of the duration and cached as JPEG.
- **Subtitles** extracted or read from sidecars as WebVTT.
- **Bonjour discovery** on `_lumabadger._tcp.local`.
- **Per-device offline conversion jobs** with deduplication and expiry.

## Requirements

The v1.0 target is macOS 15 through 27 on Apple Silicon (`arm64`) only. The managed FFmpeg builds are pinned for
that architecture; Intel Macs, Linux, and Windows are not supported.

LumaBadger is distributed as a `uv` tool rather than a bundled `.app`, so no
notarization step is required.

## Install

**Migrating from OpenVideo?** Stop any OpenVideo server using the same
port before starting LumaBadger. Leave its data in place. LumaBadger uses
`~/Library/Application Support/LumaBadger`, `LUMABADGER_HOME` and the
`com.lumabadger.server` agent. Add your folders again and pair
[LumaBadger Player](https://github.com/LumaBadger/lumabadger-ios) with a new PIN.
Configuration, history, downloads and pairings are not imported.

Use the checkout instructions below until RC2 is published. After publication:

```bash
uv tool install --prerelease=allow "lumabadger-server[ui]==1.0.0rc2"
lumabadger-server setup
lumabadger-server agent install
lumabadger-server pair
```

The `[ui]` extra pulls in the window dependencies the local admin window needs
(macOS only). To install a specific release from its Git tag instead:

```bash
uv tool install --from "lumabadger-server[ui] @ git+https://github.com/LumaBadger/lumabadger-server@v1.0.0-rc.2" lumabadger-server
```

From a checkout rather than a release:

```bash
uv tool install --from "/path/to/lumabadger-server[ui]" lumabadger-server
```

Interactive setup accepts multiple readable folders. Press Return at the next folder prompt to finish. Use `lumabadger-server setup --non-interactive` for automation.

`setup` creates the Application Support directories, downloads the pinned
`ffmpeg` and `ffprobe` builds, and writes a default `config.yaml`.
`agent install` registers the LaunchAgent so the server starts at login.
The config file includes a managed `config_version` field. Unversioned and
older supported files are migrated in memory when loaded; unsupported future
versions are rejected rather than interpreted as the current format.

Check state without opening the admin window:

```bash
lumabadger-server status
lumabadger-server status --doctor
lumabadger-server --version
```

`status --doctor` adds a diagnostics report — versions, configuration state,
binary and database checks, storage sizes, admin socket, LaunchAgent state,
and a read probe of every source — formatted as a block you can paste into a
GitHub issue. Share only that fenced block. It uses source numbers and
omits paths and source names. Normal status output can contain personal details.

## Upgrade

```bash
lumabadger-server upgrade
```

One command: it upgrades the installed package, refreshes the pinned media
binaries when the pinned build changed, and restarts the LaunchAgent.

Upgrading the package replaces the shim in `~/.local/bin`; the running
LaunchAgent keeps the old process until it is restarted, so the restart is
what puts the new code in front of your clients.

To stay on a specific release, pin it — and repeat the extra on every
reinstall, or the window dependencies disappear:

```bash
uv tool install --reinstall --prerelease=allow "lumabadger-server[ui]==1.0.0rc2"
lumabadger-server agent restart
```

## CLI at a glance

| Command | Purpose |
|---|---|
| `lumabadger-server server [--background]` | Run in the foreground or detach |
| `lumabadger-server server stop\|restart` | Manage the background process |
| `lumabadger-server status [--doctor]` | Configuration, reachability, database, and agent state; `--doctor` adds a paste-ready report |
| `lumabadger-server setup` | Create Application Support, binaries, and default config |
| `lumabadger-server pair` | Issue a pairing PIN from the server host |
| `lumabadger-server ffmpeg status\|install\|update` | Manage the pinned media binaries |
| `lumabadger-server upgrade` | Upgrade the package, refresh the media binaries, and restart the LaunchAgent |
| `lumabadger-server agent install\|uninstall\|restart` | Manage the LaunchAgent |
| `lumabadger-server admin` | Open the local admin window (needs the `ui` extra) |

## Documentation

| Page | Contents |
|---|---|
| [Installation](https://lumabadger.org/install/) | Install, run, update, and develop |
| [Architecture](https://lumabadger.org/architecture/) | Components, runtime layout, database schema |
| [Configuration](https://lumabadger.org/configuration/) | `config.yaml` sample and full reference |
| [API](https://lumabadger.org/api/) | REST endpoints, playback sessions, downloads |
| [Download API contract](contracts/openapi.yaml) | Canonical download operations: job creation, polling, artifact, acknowledge, and cancel |
| [Access & Security](https://lumabadger.org/access/) | Pairing, admin window, TLS and remote access |

## Development

```bash
uv venv
uv sync
uv run lumabadger-server --config config.yaml

uv run ruff format .
uv run ruff check --fix .
uv run ty check
uv run pytest tests/unit -v
```

The docs site is built with Zensical:

```bash
pip install -r docs/requirements.txt
zensical serve
```

## License

Apache License, Version 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

New contributions require a DCO sign-off (`git commit -s`). See the [contributing guide](CONTRIBUTING.md) for the existing-history exemption.
FFmpeg is not distributed with this project; setup downloads a separate build
that remains under its own license.
