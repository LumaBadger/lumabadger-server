# ROADMAP — Path to v1.0

How OpenVideo Server reaches a shippable **v1.0**. This file is the single
prioritized checklist; `README.md` stays user-facing, `AGENTS.md` stays the
rules for coding agents, and `docs/` stays the published documentation.

Priority bands:

- **P0 — Blockers.** v1.0 cannot ship without these.
- **P1 — Release validation.** Complete before public v1.0.
- **P2 — Post-1.0.** Explicitly out of scope for v1.0.

Legend: `[ ]` todo · `[x]` done · `[~]` decided, not implemented ·
`(ops)` a GitHub/repo setting, not code — verify in the GitHub UI.

---

## 0. Verified current state

Reviewed against the tree on 2026-12-20 at `5c3dfd4`. All 478 unit tests, Ruff checks and ty passed.
The server and iOS copies of OpenAPI v11.5.0 and the TypeScript schemas matched.
Real encoder output, clean installation and physical-device playback still need verification.

- **License and metadata (done).** `LICENSE` (Apache-2.0), `NOTICE`, PEP 639
  `license`/`license-files` in `pyproject.toml`, `SECURITY.md`, and issue
  templates exist. README declares Apple Silicon only.
- **Dynamic versioning (done).** `hatch-vcs` with `dynamic = ["version"]`,
  `fallback-version = "0.0.0"`, generated `openvideo_server/_version.py`,
  `--version` output, and the opt-in wheel packaging test.
- **PR CI (done).** `.github/workflows/ci.yml` runs lockfile check, `actionlint`,
  `ruff`, `ty`, a Linux unit matrix for 3.12–3.15, and macOS 3.12/3.15 on
  `macos-15`. `docs.yml` builds
  the site. `dependabot.yml` covers `uv` and `github-actions`.
- **Release pipeline (partial).** `.github/workflows/release.yml` exists but is
  a **minimal stub**: checkout, unit tests, `uv build`, PyPI publish, and
  `gh release create --generate-notes`. It lacks the version/ancestor/CHANGELOG
  guards, `ruff`/`ty`, `SHA256SUMS`, the macOS smoke job, changelog-sourced
  notes, prerelease marking, and the post-publish install check.
- **Runtime and features (done).** Sandboxed browser, ffprobe cache, thumbnails,
  Direct Play/remux/HLS, subtitles as WebVTT, pairing, advertised endpoints,
  Bonjour, and per-device convert-and-download jobs with explicit video
  renditions (`capability_version = 6`).
- **Admin window (done).** The admin window has a two-part settings form — an
  everyday section and an **Advanced** section behind a "Do not edit these
  values unless you know what you are doing" warning — with a separate save
  button per section. "Restart server" is only offered when the running
  process can actually be restarted (LaunchAgent, or a background server with
  a usable pid), and "Refresh" reloads the window so the "Settings on disk
  differ from the running server" banner clears.
- **Diagnostics (`status --doctor`, done).** The `doctor` command was retired in
  favor of a `status --doctor` flag that prints a paste-ready report:
  versions, configuration validation, binary resolution, database integrity,
  storage sizes, admin socket, LaunchAgent state, and a source read probe.
 `openvideo-server setup`
  now offers to configure the basics: server name (hostname default), bind
  address, port, local network discovery, and one media source folder that can
  be dragged into the terminal and is validated as an existing directory. It
  is skipped when stdin is not a TTY. See section 3 for what remains.
- **HLS today is single-rendition.** `core/session_manager.py` selects one
  `HlsRendition` per session (default or an explicit `480p`, `720p` or `1080p`) and serves a
  one-variant `master.m3u8`; `quality_selection`/`hls_variants` describe the
  client choosing a quality up front, not player-driven ABR. fMP4/CMAF output is
  already supported via the `fmp4` flag.
- **Not present:** `CHANGELOG.md`, nightly workflow, RC prerelease
  marking.

---

## 1. v1.0 target scope

- **Platform:** Apple Silicon (`arm64`) only; Intel is unsupported.
- **macOS:** Sequoia (15) through macOS 27. Apple's numbering jumped
  (15 → 26 → 27), so treat the floor as **macOS 15.0** and the ceiling as
  **macOS 27**. Record the floor in `pyproject.toml` classifiers and the README;
  verify that pywebview and the pinned ffmpeg builds actually support 15.0.
- **Channel:** PyPI (`openvideo-server`), Trusted Publishing (OIDC), no stored
  token. `git+tag` is the secondary channel for pre-release builds.
- **Distribution:** `uv tool install`; no PyInstaller, `.app`, Docker, or App
  Store. FFmpeg is downloaded and verified at runtime, never redistributed.
- **No telemetry.** Support runs through `status --doctor` output pasted into an
  issue.

---

## 2. P0 — Blockers for v1.0

### First priority — Honor the streaming quality ceiling

- [ ] In `api/routes_playback.py` and `core/session_manager.py`, check the
      requested HLS ceiling before selecting stream copy. A compatible codec
      alone cannot justify remuxing. Encode oversized video and handle unknown
      dimensions conservatively. Preserve eligible copies and avoid upscaling.
- [ ] Cover remux and encode decisions with mocked unit tests. Separately
      measure actual HLS output with ffprobe for 4K HEVC/AAC → 480p,
      1080p H.264/AAC → 720p and 720p → 1080p. Verify the first two stay
      within their ceilings and the last stays at 720p. Test automatic quality
      and Direct Play for regressions. Share results with iOS before TestFlight.

### 2.1 Configuration safety

- [x] **Add versioned configuration migrations** to `AppConfig` and generated
      configs while there are no users to migrate. `StrictModel` uses
      `extra="forbid"`, so removed or renamed settings can make older configs
      unreadable. Migration hooks keyed on `config_version` preserve valid older
      configs and document the versioning behavior.

### 2.2 Finish the release pipeline (`release.yml`)

Publishing must be impossible until the pipeline is proven. Build the full
guarded workflow and add a manual rehearsal before the first real tag.

- [ ] **Guard:** version computed by hatch-vcs equals the tag (`v0.2.0` →
      `0.2.0`).
- [ ] **Guard:** the tagged commit is an ancestor of `master`
      (`git merge-base --is-ancestor`) or the head of a `release/X.Y.x` branch.
- [ ] **Guard:** `CHANGELOG.md` has a section for this version.
- [ ] Re-run the full gate on the tag commit: `ruff format --check`, `ruff check`,
      `ty`, and the unit suite. Never promote a PR artifact.
- [ ] `uv build`, then generate `SHA256SUMS` for the wheel and sdist.
- [ ] **macOS smoke job** on `macos-15`: install the built wheel into a
      throwaway `UV_TOOL_DIR`; run `--version`, `setup --config $RUNNER_TEMP/
      config.yaml`, `ffmpeg status`; start `server` on a loopback port; curl
      `/api/v1/server/info`; confirm the admin socket exists with `0600`;
      generate the LaunchAgent plist without loading it; stop the server.
- [ ] Create the GitHub Release with wheel + sdist + `SHA256SUMS`, body taken
      from the CHANGELOG section, `--prerelease` when the version has a
      pre-release segment.
- [ ] Publish to PyPI with OIDC (`id-token: write`, `pypi` environment with
      required reviewers).
- [ ] **Post-publish job:** on a clean runner, `uv tool install
      openvideo-server==<version>` from PyPI, then `--version` and `/health`.
- [ ] **Rehearsal job (`workflow_dispatch`):** run build + smoke + tests and
      publish to **TestPyPI**, never PyPI. Require a green rehearsal before any
      production tag.
- [ ] Document that a bad release is **yanked**, never deleted, and that
      `uv tool install openvideo-server==<previous>` is the rollback.

### 2.3 Repository protections `(ops)`

- [ ] Turn on branch protection for `master`: required checks, require a PR,
      allow only squash merges. `(ops)`
- [ ] Protect `v*` with a ruleset so only maintainers create release tags.
      `(ops)`
- [ ] Enable GitHub private vulnerability reporting. `(ops)`
- [ ] Sign release tags (`git tag -s`). `(ops)`

### 2.4 Supportability and observability

- [~] **`openvideo-server status --doctor`.** The separate `doctor` command is
      retired; the diagnostics live behind `status --doctor`, which prints the
      normal status report and then a fenced block ready to paste into a
      GitHub issue. It reports: package version and the capability version
      read from the running server; config path plus validation result;
      ffmpeg/ffprobe resolution, version, and overrides; database
      `PRAGMA integrity_check`; cache and transcode directory sizes; admin
      socket path plus mode; LaunchAgent installed/loaded state and PID; and
      a read probe of every configured source. The command always exits zero
      so a broken server still produces a report. Remaining: redact local
      paths and source names automatically, or print a "this output contains
      local paths" reminder, before the report is pasted.
- [~] **Source read probe** shared by `status --doctor` and the admin window:
      per-source "readable / permission denied / missing" at save time, not at
      playback. The probe now lives in `openvideo_server/diagnostics.py` and is
      used by `status --doctor`; the admin window still does not call it when
      a source is saved.
- [x] **macOS TCC mapping.** A launchd-started binary cannot raise a consent
      prompt for `~/Desktop`, `~/Documents`, `~/Downloads`, or the Photos
      library; reads fail with `EPERM`. Catch `PermissionError` in the browser
      layer and return a specific message naming the binary path and Full Disk
      Access instead of a generic 500. Verify on a fresh account.
      Done: `openvideo_server/macos/tcc.py` detects protected areas and builds
      the Full Disk Access message, `core/browser.py` raises
      `SourcePermissionError`, and `api/privacy.py` maps it to `403` on the
      source, media, and playback routes. The message names only the server
      binary, never the media path. Fresh-account verification is a manual
      step documented in `docs/install.md`.
- [x] **ffmpeg manifest rot.** On download failure, print the attempted URL and
      the `PATH` fallback result; keep `binaries.ffmpeg` documented as the
      escape hatch.
      Done: `media/binaries.py` reports the attempted URL, the failure class,
      and whether an `ffmpeg` was found on `PATH`, and points at the
      `binaries.ffmpeg` override, which `docs/configuration.md` documents.
- [x] **HLS session logging.** Log session parameters, the resolved ffmpeg
      command, first-segment readiness, and completion; surface a bounded stderr
      tail in the playback error.
      Done: `core/session_manager.py` logs the session parameters, the ffmpeg
      command, the first-segment readiness, and the completion, and stores a
      bounded, path-redacted stderr tail in the session error, which the
      playback status and playlist routes return.

### 2.5 Install and upgrade UX

- [x] README quick start for the real PyPI path, ahead of the from-checkout
      instructions:
      ```bash
      uv tool install "openvideo-server[ui]"
      openvideo-server setup
      openvideo-server agent install
      ```
      with the `git+tag` form as the alternative for unreleased builds.
      Done: `README.md` and `docs/install.md` lead with the PyPI install and
      keep the `git+tag` and checkout forms as the alternatives.
- [x] Add `openvideo-server upgrade`: run `uv tool upgrade`, re-run
      `ffmpeg update` when the pinned version changed, then restart the agent —
      one command, no documentation required.
      Done: `openvideo_server/upgrade.py` and the `upgrade` command upgrade the
      uv tool, refresh the managed binaries with the new code when the pinned
      build changed, and restart the LaunchAgent when it is installed.
- [x] Document the three upgrade mechanics: `uv tool upgrade` replaces the shim;
      the running LaunchAgent keeps the old process; `agent restart` picks up the
      new one.
      Done: `docs/install.md` explains the three steps and the README repeats
      the short version.
- [x] Document pinning and rollback: `openvideo-server==X.Y.Z`, and that the
      `[ui]` extra must be repeated on reinstall or the window dependencies
      disappear.
      Done: `docs/install.md` covers pinning, rollback, and repeating the extra;
      the server also refreshes stale managed binaries on startup.

### 2.6 Changelog discipline

- [ ] Add `CHANGELOG.md` in **Keep a Changelog** format; the release workflow
      reads its section for the version. Rationale: commits are a mix of
      Conventional Commits and plain imperatives, mostly pushed directly to
      `master`, so GitHub generated notes would be a flat, inconsistent list.
- [ ] Document the rule in `CONTRIBUTING.md`: every user-visible change adds a
      CHANGELOG entry; breaking changes are called out.
- [ ] Remove `--generate-notes` from `release.yml` in favor of the changelog
      section.

### 2.7 API and client contract

- [x] **Document the download client contract.** The canonical download contract
      is the download operations in `contracts/openapi.yaml`, with
      `DOWNLOAD_CLIENT.md` as a non-normative companion guide. Together they
      cover `POST /api/v1/downloads` (202 for a new job, 200 for a reused active one,
      with the same `DownloadJobResponse` and a `Location` header), polling
      `GET /api/v1/downloads/{id}`, `GET /api/v1/downloads/{id}/file` (206 on
      range, 416 unsatisfiable, 409 `NOT_READY` with `Retry-After`, 410
      expired), `POST .../acknowledge` (204/409), cancel via `DELETE
      /api/v1/downloads/{id}` (204/404), 429 queue/device limits, 503
      `FFMPEG_UNAVAILABLE`/`DISK_LOW`, 415 not convertible, and 422
      probe/profile errors. Linked from `README.md` and `docs/api.md`.
- [x] **Echo `server_id` from the pairing routes.** Add `server_id` to the
      `POST /api/v1/auth/pin` and `POST /api/v1/auth/pair` responses, computed
      with the same `server_id_for(config.server.name)` used by `/info`,
      `/endpoints`, and Bonjour TXT. Add a test asserting all four agree. The
      client may keep reading `/info`; this only removes the ambiguity.
- [x] **Gate the `download_jobs` capability on conversion readiness.** `/info`
      recomputes readiness on every request from the resolved ffmpeg/ffprobe
      paths and the configured disk buffer, and omits `download_jobs` and
      `download_quality_renditions` when conversion cannot start. The direct
      `download` capability stays unconditional. Runtime failures still surface
      as `503 FFMPEG_UNAVAILABLE`/`DISK_LOW`, and `415`/`422`/`429` remain
      expected create responses. Covered by a capabilities test for both states
      and by contract 11.4.0.
- [x] **Document PIN rotation.** One paragraph in `docs/access.md`: issuing a new
      PIN replaces any active PIN, PINs are single-use and expire after the TTL,
      and failed attempts lock out per requesting source address.

### 2.8 Platform floor

- [ ] Decide and record the minimum macOS (target: 15.0 Sequoia) in
      `pyproject.toml` classifiers and the README after verifying pywebview and
      the pinned ffmpeg builds.

---

## 3. P1 — Required before public v1.0

### Behavior and compatibility

- [ ] Page per-device history in the storage layer before resolving paths.
      Preserve total, stable ordering, unavailable entries and `has_more`.
      With 201+ entries, verify only the requested page incurs filesystem
      checks and iOS shows progress beyond the first page.
- [ ] Document per-device history, revocation and the impact of renaming
      the server or Mac on saved associations. Agree on an identity migration
      policy with iOS before changing how `server_id` is derived.
- [ ] Agree on proxy support with iOS. Prefer a dedicated HTTPS host for
      v1.0. Either reject unsupported path prefixes clearly or verify pairing,
      browsing, Direct Play, HLS segments, subtitles and downloads under a prefix.
      Keep advertised URLs, docs and the public contract consistent.
- [ ] Publish the tested client/server versions, capability flags and known
      limitations. Keep contract changes synchronized per `contracts/README.md`.

### Release candidate testing on Apple Silicon

- [ ] Install the built wheel on a clean Mac, configure a source, install the
      LaunchAgent and reboot. Verify pairing, admin access, protected-folder
      diagnostics and managed FFmpeg download failure recovery. Upgrade from
      the previous release and confirm settings, pairings and overrides survive.
- [ ] Use real media outside the offline unit suite. Exercise MP4 Direct Play,
      MKV remux, DTS audio conversion, AVI/WMV with odd dimensions, FLAC,
      Opus, embedded and sidecar subtitles, corrupt input and long videos.
      Verify early playlist startup, seeking, software fallback and cleanup.
- [ ] With iOS, interrupt a conversion, restart the server, exhaust the disk
      buffer and expire an artifact during a transfer. Verify accurate job
      states, capability recovery and safe handling of active streams.
      Record results against the exact server build and TestFlight build.

### Setup and publication

- [~] **Interactive `setup` wizard.** Partially landed. `openvideo-server setup`
      now ends with "Would you like me to help you configure some basic
      settings?" and, on `y`, prompts for the server name (hostname default),
      bind address, port, local network discovery (default on), and a first
      media source folder that can be dragged into the terminal; the folder is
      validated as an existing absolute directory before it is saved. The
      answers are written through the shared `write_config` path in
      `config.py` (which keeps the `.bak` copy) and revalidated with
      `AppConfig`. The wizard is skipped when stdin is not a TTY. Remaining:
      a `--yes`/`--non-interactive` flag (and keeping current behavior when
      not a TTY) so CI, the release smoke job, and launchd installs stay
      deterministic; reuse of the source read probe so an unreadable folder
      is rejected at prompt time; and support for more than one source folder.
      A fresh default config still has **zero sources**, so this remains the
      difference between install-and-run and install-and-hand-edit-YAML.
- [ ] **Release candidate support.** Tag `vX.Y.0-rc.N` on `master`; the release
      workflow marks it prerelease and PyPI receives a pre-release that users
      opt into with `--prerelease=allow`. Document the RC install line.
- [ ] **Request rate limiting.** Add a bounded per-source (device or client IP)
      token-bucket middleware returning `429` with `Retry-After`, configurable in
      `config.yaml`. Cover at least auth/pairing and download creation. This is
      separate from the existing per-source pairing failed-attempt lockout.
      Decide the v1.0 default (recommended: on with modest limits) and document
      it; if the demo does not need general throttling, record that decision.
- [ ] Docs refresh for the v1.0 flow (install, upgrade, configuration, API).

### 3.1 App Store review demo server

The iOS client needs a publicly reachable server over HTTPS for the App Store
review window, and a reviewer on an unknown network must be able to pair
without the maintainer present. The client needs **no** change: the app's
`Info.plist` allows only local networking, so the demo host must present a
publicly trusted certificate. The server keeps its HTTP listener; TLS
terminates at the tunnel edge.

- [x] **Add `pairing.pin_ttl_seconds`** (default `300`, `ge=30`, `le=2592000`)
      to `AppConfig` as a new `pairing` section, and thread it into
      `PairingManager(pin_ttl_seconds=...)` in `main.py`. `PairingManager`
      already accepts the TTL (`core/security.py`) and already treats a PIN as
      single-use until consumed, so this is configuration plumbing: the new
      section, the admin window fields, `docs/configuration.md`,
      `example.yaml`, and unit tests for the default, an overridden value, and
      out-of-range rejection. `config_version` stays `2`; a new section with
      defaults does not invalidate older configs.
- [x] **Add `pairing.pin_max_uses`** (default `1`). A PIN is currently consumed
      on the first successful pairing. Allow a configured number of successful
      pairings per issued PIN so a reviewer who mistypes once, or pairs a
      second device, is not locked out mid-review. Issuing a new PIN still
      invalidates the previous one. Cover use-count exhaustion with a unit
      test.
- [x] **Document the long-lived-PIN posture** in `docs/access.md`: the PIN
      rotation paragraph must state that a configured TTL extends the window,
      that a multi-use PIN stays valid until its uses are exhausted or a new
      PIN is issued, and that the PIN is a bearer secret for the whole window.
      Correct `docs/configuration.md`, which refers to a browser pairing page
      that does not exist; the PIN is shown in the admin window. Review whether
      the `POST /api/v1/auth/pair` failure text in `contracts/openapi.yaml`
      needs to mention an exhausted PIN. If the contract changes, ship
      `contracts/openapi.yaml`, `contracts/types.ts` if affected, `docs/api.md`,
      and a `contracts/CHANGELOG.md` section with `info.version` bumped in the
      same commit. Done: the contract is unchanged — an exhausted PIN returns
      the existing `401 Invalid or expired pairing PIN`, so no contract version
      bump is needed.
- [ ] **Publish the demo server over HTTPS.** Use an ngrok free static dev
      domain or Tailscale Funnel in front of the server on `127.0.0.1`.
      Funnel needs the open-source Tailscale build on macOS; ngrok free caps
      data transfer at 1 GB/month, so keep the demo library small. Set
      `network.trusted_proxies` to the tunnel's loopback address so the server
      reads `X-Forwarded-For` and the loopback-only PIN endpoint stays
      unreachable from the public internet, and set `network.advertised_urls`
      to the public HTTPS base URL. Confirm the tunnel's long-transfer
      behavior before relying on Direct Play; HLS segments are the safer path.
- [ ] **Put the demo PIN in the App Review notes.** Mint it with a multi-day
      `pairing.pin_ttl_seconds` and a `pairing.pin_max_uses` above `1`, then
      paste it into the review notes alongside the server URL. No browser
      pairing page is needed. Rotate the PIN and revoke the reviewer's device
      after the review window closes.

---

## 4. P2 — Post-1.0

Keep v1.0 filesystem-first. Revisit these independently after release.

- [ ] Evaluate persistent server IDs with migration for bookmarks and downloads.
- [ ] Evaluate shared profiles, cross-device history, offline progress reconciliation
      and batch progress lookups with iOS. Keep v1.0 history device-scoped.
- [ ] Assess identifier-store growth as files move and sources change.
- [ ] Consider richer playback diagnostics and optional track selection.
- [ ] **Subtitles in convert-and-download artifacts.** Sidecar files found by
      `discover_sidecar_subtitles()` are advertised during playback but the
      conversion mux never adds them. Extend `build_conversion_arguments()` to
      mux matching sidecars as a default subtitle track (e.g. `-i <sidecar>` +
      `mov_text` for MP4/M4V), expose selected tracks on the job response, and
      keep audio-only profiles subtitle-free. Update `docs/api.md`, the download
      operations in `contracts/openapi.yaml`, `DOWNLOAD_CLIENT.md`, and
      `capability_version` together.

- [ ] **Adaptive bitrate (ABR).** Today a session encodes one rendition chosen
      up front. True ABR needs a concurrent ladder (one ffmpeg with
      `-var_stream_map`, multiple `#EXT-X-STREAM-INF` variants) so the player
      switches automatically. Encode cost is N×; cap the ladder at 2–3
      renditions for VideoToolbox session limits. Bump `capability_version` and
      update the client.
- [ ] **MPEG-DASH.** Reuse the existing fMP4/CMAF output: encode once, publish an
      HLS master and a DASH `manifest.mpd` with segment routes. Only worth it
      once a non-Apple client exists.
- [ ] **Nightly channel.** Scheduled build attached to a single rolling
      `nightly` GitHub prerelease; never publish nightlies to PyPI.
- [ ] **Homebrew tap** as a thin wrapper around `uv tool install`, with
      `brew services` wiring, once PyPI and upgrades are boring.
- [ ] **Linux/Windows**, if ever: keep macOS imports behind lazy imports.
- [ ] **Reproducible builds** (`SOURCE_DATE_EPOCH`) if a distributor asks.

---

## 5. iOS client handoff

The iOS roadmap owns download isolation by server, HTTP response validation,
offline codec checks, resume behavior and history pagination in the UI.
Verify these against the release candidate. Do not change server media IDs
to compensate for client storage keys.

The handoff source of truth is `contracts/openapi.yaml`. Download behavior is
defined by its download operations: job creation (202 for a new job, 200 for a
reused active one), polling, artifact download, acknowledge, and cancel.
`DOWNLOAD_CLIENT.md` is a non-normative companion guide for lifecycle and retry
guidance, not the contract.

---

## 6. Decisions locked

- **License:** Apache-2.0 (`LICENSE` + `NOTICE`); never GPL/AGPL.
- **Copyright:** Jesse Almanrode, 2026; contributors keep their own copyright, no
  CLA.
- **Branching:** trunk-based on `master`; short-lived `feat/*`, `fix/*`, `ci/*`
  squash-merged; `release/X.Y.x` only to patch an old line. No `develop`.
- **Tags:** annotated, `v`-prefixed semver, created only on a release commit;
  immutable once published. Hyphenated in git (`v0.2.0-rc.1`), PEP 440 in notes
  (`0.2.0rc1`).
- **Python:** `>=3.12`, no ceiling; test every actively supported CPython.
- **Packaging:** dynamic version from git; no hand-edited version string.
- **FFmpeg:** never bundled; download-and-verify per architecture, `PATH`
  fallback documented.
- **Platform:** Apple Silicon only; macOS 15 through 27.

---

## 7. Per-release ritual

- [ ] `master` is green and pushed; `git status` clean.
- [ ] CHANGELOG has the new section; breaking changes called out.
- [ ] Version bump is implied by the tag only — nothing to edit by hand.
- [ ] Manual smoke run on a Mac with real ffmpeg: pair a device and play one file end to end.
- [ ] Green release rehearsal (TestPyPI) for the same commit.
- [ ] Create a signed tag `vX.Y.Z` (or `-rc.N`) on `master` and push it.
- [ ] Watch the release workflow: guards, gate, smoke, Release, PyPI,
      post-publish install.
- [ ] Install from PyPI on a clean Mac (or fresh `UV_TOOL_DIR`), run `setup`,
      `agent install`, open the admin window, pair a device, stream one file.
- [ ] Announce only after the post-publish job is green.

---

## 8. Open questions

- [ ] Verify the macOS 15.0 floor against pywebview and the pinned ffmpeg
      builds; adjust classifiers if either needs a newer minimum.
- [ ] Confirm which macOS versions CI can actually test (runners lag the newest
      release); document the tested matrix even if it is narrower than the
      supported range.
