# Security Policy

## Supported Versions

Only the latest 1.0.0-rc.1 release receives security updates. The project has not
published a production release yet, so older development snapshots are
unsupported.

| Version | Supported |
| ------- | --------- |
| 1.0.0   | Yes       |
| 0.9.x   | No        |
| < 0.9   | No        |

## Deployment assumptions

OpenVideo Server is meant for a trusted local network. It does not terminate
TLS; put a TLS reverse proxy or private VPN overlay in front for remote access,
and do not expose the API directly to the internet.

## Reporting a Vulnerability

Do not open a public issue for a suspected vulnerability. Use the repository's
**Security** tab and choose **Report a vulnerability** to start a private
GitHub Security Advisory. If private reporting is unavailable, contact the
maintainer directly through the repository owner's GitHub profile.

Please include:

- The affected `openvideo-server --version` output.
- macOS version and architecture (`arm64` or `x86_64`).
- Steps to reproduce, including whether pairing or remote access is enabled.
- The expected and actual behavior, with logs or a proof of concept where safe.

Do not include device tokens, pairing PINs, private media paths, or other
secrets. Redact them before sharing logs. The maintainer will acknowledge the
report, investigate privately, and coordinate disclosure and a fix.
