# Security Policy

## Supported Versions

Security fixes target the latest published release and the active release
candidate. While `1.0.0` is in release-candidate testing, `1.0.0-rc.1` and the
latest stable `0.9.x` release receive fixes. Older development snapshots are
unsupported.

| Version    | Supported |
| ---------- | --------- |
| 1.0.0-rc.1 | Yes       |
| 0.9.4      | Yes       |
| < 0.9.4    | No        |

## Deployment assumptions

OpenVideo Server is meant for a trusted local network. It does not terminate
TLS; put a TLS reverse proxy or private VPN overlay in front for remote access,
and do not expose the API directly to the internet.

When requesting a PIN through a reverse proxy, configure
`network.trusted_proxies` so loopback checks trust only the proxy. See
[Access & Security](docs/access.md) for the remote-access model.

## Reporting a Vulnerability

Do not open a public issue for a suspected vulnerability. Use the repository's
**Security** tab and choose **Report a vulnerability** to start a private
GitHub Security Advisory. If private reporting is unavailable, contact the
maintainer through the repository owner's GitHub profile.

Please include:

- The affected `openvideo-server --version` output.
- macOS version and architecture (`arm64` or `x86_64`).
- Steps to reproduce, including whether pairing or remote access is enabled.
- The expected and actual behavior, with logs or a proof of concept where safe.

Do not include device tokens, pairing PINs, private media paths, or other
secrets. Redact them before sharing logs. The shareable fenced block from
`openvideo-server status --doctor` omits paths and names and is safe to include.
The maintainer will acknowledge the report, investigate privately, and
coordinate disclosure and a fix.
