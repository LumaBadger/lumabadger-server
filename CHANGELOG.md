# Changelog

User-visible server changes follow Keep a Changelog. Tagged headings use the
PEP 440 package version. API revisions are tracked in [the contract changelog](contracts/CHANGELOG.md).

## [Unreleased]

### Fixed

- Enforce an explicit HLS height ceiling when compatible streams would otherwise
  bypass scaling. Smaller sources keep their original resolution.
- Keep the local `info/` virtual environment out of source distributions.

### Changed

- Rehearse releases on TestPyPI before publishing the same commit to PyPI.
  Verify the wheel on macOS and publish checksums alongside the release notes.
