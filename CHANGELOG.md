# Changelog

User-visible server changes follow Keep a Changelog. Tagged headings use the
PEP 440 package version. API revisions are tracked in [the contract changelog](contracts/CHANGELOG.md).

## [Unreleased]

## [1.0.0rc1] - YYYY-MM-DD

### Changed

- Page device history before checking files, reducing disk access for large histories.
- Accept multiple readable folders during setup and support `setup --non-interactive`.
- Retry an early VideoToolbox download encoding failure once in software.

### Fixed

- Enforce an explicit HLS height ceiling when compatible streams would otherwise
  bypass scaling. Smaller sources keep their original resolution.
- Keep the local `info/` virtual environment out of source distributions.

### Added

- Show a warning for each unavailable source after saving admin settings.
  The save succeeds even when a drive is disconnected.

### Changed

- Omit paths, names and raw errors from the shareable diagnostics block.
  Match source numbers to configuration order.

- Rehearse releases on TestPyPI before publishing the same commit to PyPI.
  Verify the wheel on macOS and publish checksums alongside the release notes.
