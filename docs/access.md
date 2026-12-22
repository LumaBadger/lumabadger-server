# Access & Security

LumaBadger is built for a trusted home network and does not terminate TLS itself.
Pairing is mandatory, and the admin surface never listens on TCP.

## Pairing

Run `lumabadger-server pair` on the Mac to issue a PIN. The command uses the
admin socket when it serves the selected configuration, so it also works
when the server listens only on a specific LAN address. If the socket is
unavailable or belongs to another configuration, the HTTP fallback requires
a loopback connection.

Source browsing, media metadata, thumbnails, streaming, HLS, subtitles, and
playback-history routes require a bearer token. Pairing is mandatory: request a
six-digit PIN from the server host itself via `POST /api/v1/auth/pin`, then
exchange it at the public `POST /api/v1/auth/pair` endpoint for a device bearer
token. Only one PIN is active at a time; requesting a new one immediately
replaces the previous PIN. A PIN expires after five minutes by default
(`pairing.pin_ttl_seconds`) and is single-use by default
(`pairing.pin_max_uses`). When a PIN is configured with more than one use, it
stays valid until its uses are exhausted, it expires, or a newer PIN replaces
it. A longer lifetime turns the PIN into a bearer secret for the whole window,
so widen both settings only for a short, intentional pairing session. After
five failed guesses, the requesting client address is locked out for five
minutes; other clients are unaffected. Both responses include the server's
`server_id`, so clients can associate the PIN and token with the intended server.

From the server host, `lumabadger-server pair` requests the same PIN and prints
it, so the admin window is not required. Only the token's SHA-256 digest is
persisted.

Clients send the token as `Authorization: Bearer <token>`; missing or invalid
tokens receive `401 Unauthorized`. Paired devices can be listed and revoked via
`GET /api/v1/auth/devices` and `DELETE /api/v1/auth/devices/{device_id}`.
Successful device lookups are cached briefly in memory, and revocation clears the
affected entries immediately.

Pairing is mandatory and cannot be disabled by configuration.
`/api/v1/server/info` remains public and reports that pairing is required and
whether a PIN is available. Request a PIN on the server host with
`POST /api/v1/auth/pin` or `lumabadger-server pair`.

## Discovery

When `network.local_discovery` is enabled and the `zeroconf` dependency is
available, the server advertises `_lumabadger._tcp.local` via Bonjour with
`server_id`, `version`, and `requires_auth` TXT records. Bonjour and the
`GET /api/v1/server/endpoints` route only publish addresses from physical
interfaces (Ethernet, Wi-Fi, Thunderbolt, USB). Virtual adapters such as VMware
Fusion `vmnet*`, VPN `utun*` tunnels, and Docker/bridge devices are skipped;
list a reachable virtual or proxy address in `network.advertised_urls` instead.

## Administration

The server process is the only writer of configuration, the database, and the
caches. Administration is a presentation client: `lumabadger-server admin` opens a
small native window (pywebview) whose JavaScript bridge calls the server over a
private Unix socket at `~/Library/Application Support/LumaBadger/admin.sock`. The
socket is created with `0600` permissions and is never exposed on TCP, so there
is no admin web surface reachable from the LAN and no CSRF or DNS-rebinding
exposure. Closing the window exits the admin process; the server keeps running.

The admin window can:

- Edit and save `config.yaml` (a `.bak` copy is kept). Changes take effect after
  a restart, and the window shows a banner while disk and running settings
  differ. The everyday settings sit in the main section; the tuning knobs
  (pairing PIN lifetime and uses, ffmpeg and ffprobe path overrides, log level,
  network proxy lists, playback, cache, and download limits) sit in an
  "Advanced" section behind a "Do not edit these values unless you know what
  you are doing." warning. Both sections save the whole file.
- Add source folders with a native folder picker, then edit the generated id,
  name, path, or enabled flag before saving.
- List paired devices and revoke them, which also deletes that device's playback
  history.
- Generate a pairing PIN for a new client.
- Clear derived caches, optimize the SQLite database (vacuuming away playback
  history left by devices that are no longer paired), reset it after typing
  `RESET`, and restart the server.
- Restart the server when it can restart itself. The "Restart server" button only
  appears when the server was started by the LaunchAgent or as a detached
  background process with a PID file; a server started in the foreground has no
  way to come back, so the window hides the button and tells you to restart
  from the terminal instead.
- Refresh the whole window on demand. Refreshing reloads the status, settings,
  and devices, and clears the "Settings on disk differ from the running server."
  banner once the running configuration matches the file on disk.

See [Installation](install.md#optional-admin-window) for installing the `ui`
extra.

## Remote access and TLS

LumaBadger Server serves plain HTTP and does not terminate TLS itself. For remote
access, terminate TLS at a reverse proxy (Caddy, nginx, or a similar tool) or
connect over a private VPN overlay such as Tailscale.

When a reverse proxy forwards requests, add its address or CIDR range to
`network.trusted_proxies` so the server reads the first `X-Forwarded-For` (or
`X-Real-IP`) entry for loopback detection; without this setting,
`/api/v1/auth/pin` trusts the direct TCP peer. Set `network.remote_access_enabled`
to `false` to block direct requests from other devices. This setting does not
change which network interfaces the server listens on; use `server.bind_address`
to limit that. Requests passing through a reverse proxy on this Mac are treated
as local by this setting. Pairing remains mandatory, so bearer-token checks
cannot be disabled for remote clients.

If you expose the server through a proxy or VPN, list the client-facing base URLs
in `network.advertised_urls`. Paired clients fetch them from
`GET /api/v1/server/endpoints` and try each in order. The server does not verify
reachability: hairpin NAT often makes a self-check fail even when the address
works for clients. `https` is recommended but not required; the scheme is
whatever the URL actually uses.

!!! tip "Recommended remote setup"
    Put Caddy or nginx in front of the server, use a real certificate, set
    `network.trusted_proxies` to the proxy address, and add the public URL to
    `network.advertised_urls`. Keep pairing enabled.

## Server identity and review access

History belongs to the paired device. Clearing history affects that device
on this server. Revoking the device removes its history. Renaming the Mac
or server changes `server_id`. Pair again and download fresh copies for
linked playback. Existing iOS files remain playable locally.

For a proxy at `https://media.example.com/lumabadger`, advertise that complete
base URL in `network.advertised_urls`. Strip the prefix once upstream and
forward authorization, range requests and partial responses. Verify pairing,
browse, Direct Play, HLS playlists and segments, subtitles and downloads.

Use a dedicated review instance with read-only public-domain media. Keep
administration and PIN issuance private. The server limits failed pairing
attempts, sessions and jobs. Throttle pairing and job creation at the public
proxy and return `429` with `Retry-After` when limited. Test normal playback
and polling through the proxy before sending temporary access privately.
Revoke review access after review.
