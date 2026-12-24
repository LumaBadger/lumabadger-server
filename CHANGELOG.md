# Changelog

User-visible server changes follow Keep a Changelog. Tagged headings use the
PEP 440 package version. API revisions are tracked in [the contract changelog](contracts/CHANGELOG.md).

## [Unreleased]

## [1.0.0rc2] - 2026-12-24

### Fixed

- Issue pairing PINs through the matching private admin socket when the server
  listens on a specific LAN address. Report errors without issuing a second PIN.
- Drain SQLite workers and canceled download jobs before shutdown.

### Changed

- Show paired devices directly below server status in the admin window.
- Include media identifier file health, size, version and count in `status --doctor`
  without exposing media names or identifiers.
- Move documentation to [lumabadger.org](https://lumabadger.org/) and publish
  Player support and privacy information there.
- Validate the intended production changelog during TestPyPI rehearsal.

RC1 configuration and pairings carry over. The public API and capability version are unchanged.

## [1.0.0rc1] - 2026-12-21

### New installation required

- OpenVideo Server is now LumaBadger Server. Install `lumabadger-server`
  separately and run setup. Storage, Bonjour and pairing identities are new.
  Old releases and local files remain separate. Use LumaBadger Player.

### Added

- Show a warning for each unavailable source after saving admin settings.
  The save succeeds even when a drive is disconnected.

### Changed

- Page device history before checking files, reducing disk access for large
  histories.
- Accept multiple readable folders during setup and support
  `setup --non-interactive`.
- Retry an early VideoToolbox download encoding failure once in software.
- Omit paths, names, and raw errors from the shareable diagnostics block.
  Match source numbers to configuration order.
- Rehearse releases on TestPyPI before publishing the same commit to PyPI.
  Verify the wheel on macOS and publish checksums alongside the release notes.

### Fixed

- Enforce an explicit HLS height ceiling when compatible streams would otherwise
  bypass scaling. Smaller sources keep their original resolution.
- Keep the local `info/` virtual environment out of source distributions.

[Unreleased]: https://github.com/LumaBadger/lumabadger-server/compare/v1.0.0-rc.2...HEAD
[1.0.0rc2]: https://github.com/LumaBadger/lumabadger-server/compare/v1.0.0-rc.1...v1.0.0-rc.2
[1.0.0rc1]: https://github.com/LumaBadger/lumabadger-server/compare/v0.9.4...v1.0.0-rc.1
