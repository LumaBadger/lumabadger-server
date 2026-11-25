# ROADMAP — Release Engineering

How OpenVideo Server gets built, versioned, tested, and shipped. This file is
the checklist we work from; `README.md` stays the user-facing documentation and
`AGENTS.md` stays the rules for coding agents.

**Milestones**

| Milestone | Meaning | Exit criteria |
|---|---|---|
| **M1 — Public 0.1.0** | A stranger can install, run, and upgrade it | PyPI package, tagged GitHub Release, green PR CI, LICENSE |
| **M2 — Supportable** | We can debug a stranger's install | `doctor`, TCC errors, `config_version`, `upgrade` |
| **M3 — Convenient** | Lower-friction installs | Homebrew tap, nightly channel |

Legend: `[ ]` todo · `[x]` done · `[~]` decided, not implemented · `(M1)` etc.
= milestone the item must land in.

---

## 0. Where we are today

Already in the tree, nothing to build:

- `uv tool install` from a local path or git URL, with a `ui` extra for the
  window and menu bar (`pyproject.toml`).
- Runtime layout under `~/Library/Application Support/OpenVideo` with
  `OPENVIDEO_HOME` override (`openvideo_server/runtime.py`).
- Managed ffmpeg/ffprobe pinned by URL **and SHA-256 per architecture**
  (`openvideo_server/media/binaries.py`), with `PATH` fallback.
- LaunchAgent install/restart/uninstall (`openvideo_server/macos/launch_agent.py`).
- Admin over a `0600` Unix socket, presentation-only window
  (`openvideo_server/admin/`).
- CLI: `server` (hidden `serve` alias), `setup`, `ffmpeg status|install|update`,
  `install-agent`, `uninstall-agent`, `restart`, `admin`, `menubar`.

Missing, in dependency order: LICENSE, dynamic version, CI, release pipeline,
`--version`, `config_version`, upgrade path, install docs for the PyPI flow.

---

## 1. Decisions locked

- [x] **License: Apache-2.0.** Explicit patent grant, a trademark clause that
  stops a fork from trading on the name, and the license most contributors and
  companies already expect to review. The cost is a longer `LICENSE`, a
  `NOTICE` file to carry, and an obligation to mark modified files. Never
  GPL/AGPL: ffmpeg is downloaded at runtime and never redistributed, so
  copyleft buys nothing and scares users.
- [x] **ffmpeg is never bundled.** Download-and-verify into Application Support
  keeps GPL obligations off the wheel and keeps the artifact small.
- [x] **Trunk-based branching.** `master` plus short-lived feature branches. No
  long-lived `develop`. `release/X.Y.x` exists only to patch an old line.
- [x] **PyPI is the primary channel**, git+tag is the secondary channel for
  nightlies and release candidates. Publishing uses Trusted Publishing (OIDC),
  no stored token.
- [x] **Releases are tag-driven** and semver: `vMAJOR.MINOR.PATCH`, with
  `-rc.N` for candidates. Versions come from git, not from a hand-edited string.
- [x] **No PyInstaller, no `.app`, no Docker, no App Store.** `uv` + `curl`
  downloads need no notarization.
- [x] **No telemetry.** Crash reports and usage data stay opt-in and off by
  default; support runs through `doctor` output pasted into an issue.

---

## 2. Workstream A — License and package metadata (M1)

- [ ] Add `LICENSE` with the full, unmodified Apache License 2.0 text — the
      boilerplate, not a summary — and fill the copyright line in the appendix.
      Decide the holder: your legal name, or `the OpenVideo Server
      contributors`.
- [ ] Add `NOTICE` with exactly two lines, the project name and the copyright
      line. Apache-2.0 requires redistributors to carry it; never put license
      text or a changelog in it.
- [ ] Declare both in `pyproject.toml` so the wheel and PyPI agree:
      `license = "Apache-2.0"` and
      `license-files = ["LICENSE", "NOTICE"]` (PEP 639; drop `license-files` if
      hatchling rejects it and rely on auto-detection).
- [ ] Add a short **License** section to `README.md` linking to `LICENSE` and
      `NOTICE`, noting that modified versions must be marked as modified, and
      that ffmpeg is a separate download under its own license.
- [ ] Add `SECURITY.md` with a disclosure address and enable GitHub private
      vulnerability reporting. Say plainly that the server is meant for a
      trusted LAN and that TLS belongs at a reverse proxy.
- [ ] Confirm the public repo has issue templates that ask for `doctor` output
      (see Workstream G) instead of free-form "it doesn't work".

---

## 3. Workstream B — Dynamic semver (M1)

- [ ] Switch `pyproject.toml` to `dynamic = ["version"]` with `hatch-vcs`:
      `[tool.hatch.version] source = "vcs"` and
      `[tool.hatch.build.hooks.vcs] version-file = "openvideo_server/_version.py"`.
- [ ] Replace the literal in `openvideo_server/__init__.py` with a re-export from
      `_version`, and add `openvideo_server/_version.py` to `.gitignore`.
- [ ] Set `fallback-version` so a build without `.git` (GitHub's auto source
      tarball) still produces a version instead of failing.
- [ ] Add `openvideo-server --version`
      (`@click.version_option(package_name="openvideo-server")`) and print the
      config path and ffmpeg version in the same output — that is the first
      thing a bug report needs.
- [ ] Keep `__version__` (package) and `CAPABILITY_VERSION` (API) separate and
      document the difference in `AGENTS.md`: clients gate on capability
      version, humans and `uv tool upgrade` use the package version.
- [ ] Add a packaging test that installs the built wheel into a temp `uv tool`
      directory and runs `--help` and `--version`. This is the only test that
      catches a missing console script or a wheel that omits the package.

Version behavior to expect and document:

| Git state | Version | Sorts |
|---|---|---|
| tag `v0.2.0` | `0.2.0` | release |
| 3 commits after `v0.2.0` | `0.2.0.dev3+gabc1234` | below `0.2.0` |
| tag `v0.2.0-rc.1` | `0.2.0rc1` | below `0.2.0` |

---

## 4. Workstream C — CI on every PR (M1)

- [ ] Add `.github/workflows/ci.yml` triggered by `pull_request` and `push` to
      `master`. Never `pull_request_target`.
- [ ] Use `astral-sh/setup-uv` with caching, pinned to a commit SHA, and run
      `uv lock --check` first so a stale lockfile fails fast.
- [ ] Jobs:
      - **lint** — `uv run ruff format --check .`, `uv run ruff check .`
      - **types** — `uv run ty check`
      - **test** — `uv run pytest tests/unit -q` on `ubuntu-latest` with Python
        3.12 (the declared floor) and 3.15 (what we develop on)
      - **macos** — the same unit suite on `macos-14` (arm64), because runtime
        paths, plist generation, and binary resolution are macOS-shaped
- [ ] Do **not** install the `ui` extra on Linux: pywebview pulls GTK/Qt and
      fails without system libraries. Keep `[ui]` macOS-only and say so in the
      README.
- [ ] Keep integration tests out of PR CI (they need real ffmpeg). Add a manual
      `workflow_dispatch` job that runs `pytest tests/integration` on
      `macos-14` for pre-release checks.
- [ ] Set `permissions: contents: read` at workflow level and add
      `concurrency` with `cancel-in-progress: true`.
- [ ] Lint the workflows themselves (`actionlint`, optionally `zizmor`).
- [ ] Add `.github/dependabot.yml`: `uv` and `github-actions` ecosystems,
      weekly, grouped into one PR per ecosystem.
- [ ] Turn on branch protection for `master`: required checks above, require a
      PR, and protect `v*` tags so only maintainers can create release tags.

---

## 5. Workstream D — Release pipeline (M1)

Trigger: `push` of a tag matching `v*.*.*`. One workflow, ordered guards:

- [ ] Checkout with `fetch-depth: 0` — without tags, hatch-vcs reports
      `0.1.dev0` and the release is wrong.
- [ ] **Guard:** the version hatch-vcs computed equals the tag (`v0.2.0` →
      `0.2.0`). Catches a tag on the wrong commit.
- [ ] **Guard:** the tagged commit is an ancestor of `master`
      (`git merge-base --is-ancestor`). Never release from a feature branch.
- [ ] **Guard:** `CHANGELOG.md` has a section for this version.
- [ ] Re-run the full M1 gate (ruff, ty, unit tests) on the tag commit. Never
      promote an artifact that a PR built.
- [ ] `uv build`, then `SHA256SUMS` for both artifacts.
- [ ] **Smoke job** on `macos-14`, installing the freshly built wheel into a
      throwaway tool dir with `UV_TOOL_DIR`:
      `--version`, `setup --config $RUNNER_TEMP/config.yaml`,
      `ffmpeg status`, start `server` on a loopback port, curl
      `/api/v1/server/info`, confirm the admin socket exists with `0600`,
      generate the LaunchAgent plist without loading it, stop the server.
- [ ] Create the GitHub Release with wheel + sdist + `SHA256SUMS`, body taken
      from the CHANGELOG section; mark prerelease when the version has a
      pre-release segment.
- [ ] Publish to PyPI with OIDC: `uv publish --trusted-publishing automatic`,
      `id-token: write`, and a `pypi` environment with required reviewers.
- [ ] **Post-publish job:** `uv tool install openvideo-server==<version>` from
      PyPI on a clean runner, then `--version` and `/health`. This catches
      metadata, extras, and `requires-python` mistakes that a local wheel hides.
- [ ] Document that a bad release is **yanked**, never deleted, and that
      `uv tool install openvideo-server==<previous>` is the rollback.

---

## 6. Workstream E — Nightly and release candidates (M2)

- [ ] Nightly: scheduled `cron` on `master`, build a `dev` wheel, attach it to a
      single rolling `nightly` GitHub prerelease (overwrite the asset, do not
      create a release per night). Never publish nightlies to PyPI.
- [ ] Release candidate: tag `vX.Y.0-rc.N` on `master`. The same release
      workflow runs, GitHub marks it prerelease, PyPI receives a pre-release
      that users opt into with `--prerelease=allow`.
- [ ] Publish the RC install line in the release notes:
      `uv tool install --prerelease=allow "openvideo-server[ui]"`.
- [ ] Add a nightly badge or a line in the README that says nightlies exist and
      are unsupported.

---

## 7. Workstream F — Install and upgrade UX (M1)

- [ ] README quick start for the real-world path, ahead of the from-checkout
      instructions:
      ```bash
      uv tool install "openvideo-server[ui]"
      openvideo-server setup
      openvideo-server install-agent
      ```
      with the git+tag form as the alternative for unreleased builds.
- [ ] Document the three upgrade mechanics, because they differ:
      - `uv tool upgrade openvideo-server` replaces the shim,
      - the running LaunchAgent keeps the old process,
      - `openvideo-server restart` (or `launchctl kickstart -k`) picks up the new
        one.
- [ ] Add `openvideo-server upgrade` that does `uv tool upgrade`, re-runs
      `ffmpeg update` when the pinned version changed, and restarts the agent —
      one command, no documentation required.
- [ ] Document pinning and rollback: `openvideo-server==0.1.3`.
- [ ] Note the `[ui]` extra must be repeated on reinstall, or the window
      dependencies disappear.

---

## 8. Workstream G — Hardening for installs we cannot see (M2)

Ordered by expected support pain:

- [ ] **macOS TCC.** A launchd-started binary cannot raise a consent prompt for
      `~/Desktop`, `~/Documents`, `~/Downloads`, or the Photos library; reads
      fail with EPERM. Catch `PermissionError` in the browser layer and return a
      specific message naming the binary path and Full Disk Access, instead of a
      generic 500. Verify on a fresh account with `~/Documents` as a source.
- [ ] **`config_version: 1` in `config.yaml`** while there are no users to
      migrate. `extra="forbid"` means the first schema change would otherwise
      make every existing config unreadable. Add the field, the migration hook,
      and a README note.
- [ ] **ffmpeg manifest rot.** Checksums are already verified; the remaining
      risk is the pinned Martin Riedl URL disappearing. On download failure,
      print the attempted URL and the `PATH` fallback result, and keep
      `binaries.ffmpeg` documented as the escape hatch.
- [ ] **`openvideo-server doctor`.** One command that prints: version and
      capability version, config path plus validation result, ffmpeg/ffprobe
      resolution and version, database `PRAGMA integrity_check`, cache and
      transcode directory sizes, admin socket path plus mode, LaunchAgent state,
      and a read probe of every configured source. This is the bug-report
      template.
- [ ] **Source read probe** shared by `doctor` and the admin window: show a
      per-source "readable / permission denied / missing" state at save time
      instead of failing later during playback.
- [ ] **Version/capability negotiation with the iOS client.** Confirm the client
      reads `version` and `capability_version` from `/api/v1/server/info` and
      degrades on a capability mismatch rather than on a package version.

---

## 9. Workstream H — Later (M3)

- [ ] Homebrew tap (`isaiah1112/tap/openvideo-server`) as a thin formula that
      wraps `uv tool install`, with `brew services` wiring for the LaunchAgent.
      Only worth building once PyPI is green and upgrades are stable.
- [ ] Linux/Windows support, if ever: core imports must stay macOS-free, with
      the platform bits behind lazy imports (already the pattern).
- [ ] Reproducible builds (`SOURCE_DATE_EPOCH`) if a distributor asks.

---

## 10. Per-release ritual

Run through this for every tag:

- [ ] `master` is green and pushed; `git status` clean.
- [ ] CHANGELOG has the new section; breaking changes are called out.
- [ ] Version bump is implied by the tag only — nothing to edit by hand.
- [ ] Manual integration run on a Mac with real ffmpeg (`workflow_dispatch`).
- [ ] Tag `vX.Y.Z` (or `-rc.N`) on `master` and push the tag.
- [ ] Watch the release workflow: guards, gate, smoke, Release, PyPI,
      post-publish install.
- [ ] Install from PyPI on a clean Mac (or fresh `UV_TOOL_DIR`), run `setup`,
      `install-agent`, open the admin window, pair a device, stream one file.
- [ ] Announce only after the post-publish job is green.

---

## 11. Open questions

- [ ] Copyright holder and year for the `LICENSE` appendix and `NOTICE`.
- [ ] Is `openvideo-server` available on PyPI, and is that the name we keep?
      (Renaming after the first publish is painful; check before M1.)
- [ ] Minimum supported macOS. The managed ffmpeg builds and pywebview both
      constrain this; state it in the README and in the wheel metadata
      classifiers.
- [ ] Which Python versions are supported: floor 3.12, and is 3.15 the ceiling
      we test?
- [ ] Do we support Intel Macs for real, or only the `amd64` ffmpeg download?
      The manifest has both, but the smoke job only runs arm64.
- [ ] Branch naming: the release work currently sits on a local `master` that is
      ahead of `origin/master`; confirm the branch we tag from before enabling
      tag-driven releases.

---

## 12. Suggested sequencing

1. **A + B** — LICENSE, metadata, hatch-vcs, `--version`, packaging test.
2. **C** — PR CI, Dependabot, branch protection. Get `master` green first.
3. **D** — release workflow with the smoke and post-publish jobs; tag `v0.1.0`.
4. **F** — README install/upgrade path so the 0.1.0 announcement is usable.
5. **G** — TCC, `config_version`, `doctor`; ship as 0.1.1/0.2.0.
6. **E** — nightly and RC once releases are boring.
7. **H** — Homebrew, only if people ask.
