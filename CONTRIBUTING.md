# Contributing to OpenVideo Server

Thanks for helping. This project targets macOS on Apple Silicon; the server
depends on `ffmpeg`/`ffprobe` and VideoToolbox at runtime, so keep that platform
constraint in mind when proposing features.

## Development setup

Requirements: Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv venv
uv sync
uv run openvideo-server --config config.yaml
```

`config.yaml` is ignored by Git. Start from `example.yaml` or let
`openvideo-server setup` write a default file.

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

The docs site builds with MkDocs Material:

```bash
pip install -r docs/requirements.txt
mkdocs build --strict
```

For a local preview, run `mkdocs serve`.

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

## Reporting security issues

Do not open a public issue. Follow [SECURITY.md](SECURITY.md) and use GitHub's
private vulnerability reporting.

## License

Contributions are accepted under the Apache License, Version 2.0 (see
[LICENSE](LICENSE)); no separate CLA is required. By contributing you confirm
you have the right to submit the work under that license.
