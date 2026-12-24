## Summary

<!-- What changed, and why? -->

## Related issue

<!-- Link an issue with "Closes #123" when applicable. -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation
- [ ] Refactor, tests, or maintenance
- [ ] Breaking change or migration required

## Verification

- [ ] `uv lock --check`
- [ ] `uv run ruff format --check .`
- [ ] `uv run ruff check .`
- [ ] `uv run ty check`
- [ ] `uv run pytest tests/unit -q`
- [ ] Relevant tests were added or updated for behavior changes

## Checklist

- [ ] All new commits have DCO sign-offs. Existing history is exempt as described in CONTRIBUTING.md.
- [ ] User-visible changes are listed under **Unreleased** in `CHANGELOG.md`.
- [ ] Documentation and configuration references are updated where needed.
- [ ] Admin window hints stay in sync with configuration changes.
- [ ] API contract changes update `contracts/openapi.yaml`, `contracts/types.ts`,
      the contract changelog, and `capability_version` when needed.
- [ ] No secrets, tokens, PINs, or private media paths are included.
- [ ] I have read the [contributing guide](https://github.com/LumaBadger/lumabadger-server/blob/master/CONTRIBUTING.md) and
      [code of conduct](https://github.com/LumaBadger/lumabadger-server/blob/master/CODE_OF_CONDUCT.md).
