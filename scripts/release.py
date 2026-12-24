"""Validate distribution names and extract a single release's notes."""

import os
import re
from pathlib import Path


def package_version(tag: str) -> str:
    number = r"(?:0|[1-9][0-9]*)"
    match = re.fullmatch(rf"v({number}\.{number}\.{number})(?:-rc\.({number}))?", tag)
    if not match:
        raise ValueError(f"Expected vX.Y.Z or vX.Y.Z-rc.N, got {tag!r}")
    base, candidate = match.groups()
    return base if candidate is None else f"{base}rc{candidate}"


def release_notes(changelog: str, version: str) -> str:
    # Comparison links at the end of the changelog are not release notes.
    changelog = re.split(
        r"^\[Unreleased\]:", changelog, maxsplit=1, flags=re.MULTILINE
    )[0]
    sections = re.split(r"^## ", changelog, flags=re.MULTILINE)[1:]
    matches = [
        body.strip()
        for section in sections
        for heading, _, body in [section.partition("\n")]
        if heading.split(" - ", 1)[0] == f"[{version}]"
    ]
    if len(matches) != 1 or not matches[0]:
        raise ValueError(f"Expected one nonempty CHANGELOG section for [{version}]")
    return matches[0]


def check_build(dist: Path, version: str) -> None:
    for suffix in ("-py3-none-any.whl", ".tar.gz"):
        expected = dist / f"lumabadger_server-{version}{suffix}"
        if not expected.is_file():
            raise ValueError(f"Missing expected distribution {expected.name}")
    if len([p for p in dist.iterdir() if not p.name.startswith(".")]) != 2:
        raise ValueError("Unexpected extra distribution")


def main() -> None:
    rehearsal = os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
    tag = os.environ["RELEASE_TAG" if rehearsal else "GITHUB_REF_NAME"]
    version = package_version(tag)
    notes = release_notes(Path("CHANGELOG.md").read_text(), version)
    if rehearsal:
        version = os.environ["SETUPTOOLS_SCM_PRETEND_VERSION"]
    else:
        Path("release-notes.md").write_text(notes + "\n")
    check_build(Path("dist"), version)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        print(f"version={version}", file=output)


if __name__ == "__main__":
    main()
