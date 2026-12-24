![LumaBadger](assets/lumabadger.png)

# LumaBadger Server

An open-source, lightweight personal media streaming server designed as a modern
alternative to Air Video HD. Tailored specifically for macOS (Apple Silicon
first), LumaBadger Server indexes local media directories on demand, orchestrates
FFmpeg/VideoToolbox transcoding, serves HLS and Direct Play streams, extracts
thumbnails, and maintains playback state for client apps.

!!! warning "macOS on Apple Silicon only"
    LumaBadger Server supports macOS on Apple Silicon (`arm64`). The managed
    FFmpeg builds are pinned for that architecture; Intel Macs, Linux, and
    Windows are not supported.

## LumaBadger Player for iPhone and iPad

[Get help with LumaBadger Player](support.md) or read the
[Player Privacy Policy](privacy.md).

## Product philosophy

- **No media center bloat.** Not an all-in-one catalog manager like Plex or
  Jellyfin. No forced web scrapers, TVDB/TMDB dependencies, or complex
  user-management tiers.
- **File-system first.** A specialized virtual file server. Directory contents
  are browsed live on demand; files are not constantly ingested into a massive
  catalog database.
- **Direct Play first.** Stream original files whenever compatible. Remux
  containers when codecs match (Direct Stream), and fall back to on-demand
  transcoding only when strictly necessary.
- **Hardware-accelerated.** Leverage Apple Silicon's `VideoToolbox` framework
  via FFmpeg for low-latency, energy-efficient hardware encoding.
- **Local sovereignty.** No mandatory cloud accounts or external relays.
  Operates locally via Bonjour/mDNS, and remotely via direct HTTPS/port
  forwarding or private VPN overlays (e.g., Tailscale).

## What it does

1. **REST API (FastAPI).** Serves REST endpoints, OpenAPI documentation, and
   asynchronous byte-range video streaming.
2. **Virtual file browser.** Traverses configured source directories on demand,
   sandboxing every path against traversal.
3. **Media inspector (`ffprobe`).** Probes duration, container, codecs,
   dimensions, rotation, and subtitle tracks.
4. **Transcoding pipeline (`ffmpeg`).** Direct Play, remuxing, or HLS with
   `h264_videotoolbox` (falling back to `libx264`).
5. **Thumbnail generator.** Captures a keyframe near 10% of the duration and
   caches a scaled JPEG.
6. **Subtitle processor.** Extracts embedded or sidecar subtitles as WebVTT.
7. **Discovery service.** Advertises `_lumabadger._tcp.local` over Bonjour.

## Quick start

After RC1 is published, install it as shown below. For a source checkout or a fresh start from OpenVideo, see [Installation](install.md).

```bash
uv tool install --prerelease=allow "lumabadger-server[ui]==1.0.0rc1"
lumabadger-server setup
lumabadger-server agent install
```

`setup` ends by offering a short wizard for the server name, bind address and
port, local network discovery, and one or more readable media folders.

Then pair a client from the server host:

```bash
lumabadger-server pair
```

See [Installation](install.md) for the full flow, [Configuration](configuration.md)
for `config.yaml`, and [API](api.md) for the REST contract.

## Documentation

| Page | Contents |
|---|---|
| [Installation](install.md) | Install, run, update, and develop |
| [Architecture](architecture.md) | Components, runtime layout, database schema |
| [Configuration](configuration.md) | `config.yaml` sample and full reference |
| [API](api.md) | REST endpoints, playback sessions, downloads |
| [Access & Security](access.md) | Pairing, admin window, TLS and remote access |
| [License](license.md) | Apache License 2.0 and notices |

## Support

If LumaBadger Server is useful to you, you can support its development:

<a href="https://www.buymeacoffee.com/JesseAlmanrode" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" style="height: 60px !important;width: 217px !important;" ></a>

