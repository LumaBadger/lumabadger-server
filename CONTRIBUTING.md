# Contributing to LumaBadger Server

Thanks for helping. This project targets macOS on Apple Silicon; the server
depends on `ffmpeg`/`ffprobe` and VideoToolbox at runtime, so keep that platform
constraint in mind when proposing features.

## Development setup

Requirements: Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv venv
uv sync
uv run lumabadger-server --config config.yaml
```

`config.yaml` is ignored by Git. Start from `example.yaml` or let
`lumabadger-server setup` write a default file.

## Before opening a pull request

Run the same checks CI runs:

```bash
uv lock --check
uv run ruff format --check .
uv run ruff check .
uv run ty check
uv run pytest tests/unit -q
```

Integration tests need a real `ffmpeg` and are not part of pull-request CI:

```bash
uv run pytest tests/integration -v
```

The docs site builds with Zensical:

```bash
pip install -r docs/requirements.txt
zensical build --strict
```

For a local preview, run `zensical serve`.

## Guidelines

- **Unit tests are offline.** Mock `asyncio.create_subprocess_exec` instead of
  calling `ffmpeg`, and use in-memory SQLite (`:memory:`).
- **Raw SQL only.** Use parameterized queries through `aiosqlite`; do not add an
  ORM.
- **No task queues.** Background work uses `asyncio` primitives.
- **Sandboxed paths.** Every filesystem request is contained under a configured
  source root; never expose absolute Mac paths or accept `..` traversal.
- **Opaque IDs.** Clients address media through deterministic opaque hashes, not
  filesystem paths.
- **Typed code.** Annotate every function and route signature, and prefer
  Pydantic models over untyped dictionaries.
- Follow the existing layout and conventions in `AGENTS.md`. Internal design
  rules there apply to human contributors too.

## Tests for new behavior

Add a unit test for every new endpoint or service method, covering both success
and failure cases (invalid token, missing file, unreadable media, and so on).
Bug fixes should include a regression test that fails before the fix.

## Commits and pull requests

- Keep each pull request focused; unrelated refactors belong in their own PR.
- Write imperative commit subjects, for example
  `api: reject expired playback sessions`.
- Update `README.md`, the relevant `docs/` page, and `capability_version` when a
  client-facing contract changes.
- Document configuration changes in `docs/configuration.md` and keep the admin
  window hints in sync.

## Code of conduct

Be respectful and constructive. Participation in this project is governed by
the [Code of Conduct](CODE_OF_CONDUCT.md).

## Reporting security issues

Do not open a public issue. Follow [SECURITY.md](SECURITY.md) and use GitHub's
private vulnerability reporting.

## Developer Certificate of Origin (DCO)

Every new contribution commit requires a sign-off under the
[Developer Certificate of Origin 1.1](https://developercertificate.org/).
This applies to maintainers and contributors, including documentation changes
and new RC2 fixes. By signing off, you certify that you have the right to
submit the contribution under the [Apache License 2.0](LICENSE). No separate
contributor agreement or copyright assignment is required.

**Existing history is exempt.** The RC2 history through
`3c15adbb1fab8cdd5868e6cc7a9faede6a69facf` (inclusive) may be merged
and released as-is. Do not rewrite existing commits to add retroactive
sign-offs. Review only new commits for compliance.

```bash
git commit -s -m "Update the installation guide"
```

Git adds a public trailer using your configured name and email address:

```text
Signed-off-by: Your Name <you@example.com>
```

Check the identity before committing. Sign off only for yourself. Reviewers
should check new commits before merging. Preserve sign-offs when squashing
and sign off the resulting commit. The full certificate appears below.

## Server release checklist

Every user-visible change needs an entry under **Unreleased** in
[CHANGELOG.md](CHANGELOG.md). Call out breaking changes and migration steps.
Before rehearsal, move the release entries under one heading such as
`## [1.0.0rc2] - YYYY-MM-DD` for `v1.0.0-rc.2` or `## [1.0.0] - YYYY-MM-DD`
for `v1.0.0`. Leave a fresh Unreleased heading. Do not edit the generated
package version.

### One-time hosted setup

- Require pull requests and green CI on `master`, allow squash merges, protect
  `v*` against deletion or movement and restrict tag creation to maintainers.
  Enable private vulnerability reporting and verify the Pages deployment.
- Require Lockfile, Workflow lint, Lint, Types and all six Unit tests jobs
  after they pass on GitHub. Leave path-filtered Docs and release-only jobs
  out of the required PR checks.
- Configure trusted publishers for `release.yml` separately on TestPyPI
  (GitHub environment `testpypi`) and PyPI (`pypi`). Restrict the former to
  protected release branches and the latter to protected version tags.
  Production requires a successful rehearsal on the exact commit. No separate
  environment approval or stored registry token is needed.
- Verify both environments and the rules before creating real tags. A local
  wheel test cannot establish that the registries accept the workflow identity.

### Rebrand cutover

The maintainer must verify both GitHub repositories, Pages and protected
branches after transfer. Configure GitHub OIDC under owner `LumaBadger`,
repository `lumabadger-server`, workflow `release.yml`, project
`lumabadger-server` on each registry. Restrict `testpypi` to `master` for RC2
and `pypi` to protected `v*` tags. Review obsolete publisher authorizations.
Keep historical OpenVideo artifacts available. Do not publish a replacement
under the old package name.

### RC2 on master

Merge the preparation PR from `release/1.0.0-rc.2` into `master` first.
Record the merged SHA after CI passes and run **Release** on `master`
with `release_tag` set to `v1.0.0-rc.2`.
Check the successful TestPyPI run's SHA against the commit you intend to tag.
The annotated `v1.0.0-rc.2` tag on that SHA publishes `1.0.0rc2` to PyPI
and uses the `[1.0.0rc2]` section of [CHANGELOG.md](CHANGELOG.md).
Check the clean installation before tagging the matching iOS candidate.

### Each release

1. Check new commits against the [DCO policy](#developer-certificate-of-origin-dco).
   Merge the changelog and fixes. Run **Release** manually on the intended
   `master` commit or the head of a `release/X.Y.x` maintenance branch.
   Enter the intended production tag as `release_tag`. The workflow validates
   the matching changelog entry before building. TestPyPI gets the production
   version plus `.dev`, the run ID and a six-digit attempt number. For example,
   run 42, attempt 1 for `v1.0.0-rc.2` produces `1.0.0rc2.dev42000001`.
   Check the intended tag, production version, TestPyPI link and tested SHA
   in the job summary. A changed commit needs another rehearsal.
2. Verify the tested SHA, then create a signed annotated tag on that commit
   and push only that tag. The production run checks ancestry, the successful
   dispatch, the actual hatch-vcs filenames and the matching changelog heading.
3. Check the macOS wheel smoke result, PyPI upload, GitHub release assets,
   SHA256SUMS and the fresh PyPI installation job. The smoke test uses its own
   runtime directory and loopback port 18751. It checks the installed version,
   managed tools, server identity and socket permissions and renders a plist
   without loading it. Announce only after the final check succeeds.
4. If a release is broken, yank it with a reason on PyPI. Never delete or move
   a published tag. Document the prior working version, direct users to
   [rollback instructions](docs/install.md#pinning-and-rollback), and release
   a new patch. If only post-publication verification failed, check the
   published artifacts and rerun the failed job before attempting any upload.

## Developer Certificate of Origin 1.1

```
By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```
