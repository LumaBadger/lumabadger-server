"""Check tag, changelog and artifact guards without contacting any registries."""

from pathlib import Path

import pytest

from scripts.release import (
    check_build,
    main,
    package_version,
    prepare_rehearsal,
    rehearsal_version,
    release_notes,
)


@pytest.mark.parametrize(
    "tag",
    ["1.0.0", "v01.2.3", "v1.0", "v1.0.0-rc", "v1.0.0-rc1", "v1.2.3+local", "v1.2.3\n"],
)
def test_reject_invalid_release_tag(tag: str) -> None:
    with pytest.raises(ValueError):
        package_version(tag)


def test_candidate_notes_exclude_comparison_links() -> None:
    version = package_version("v1.0.0-rc.1")
    assert version == "1.0.0rc1"
    footer = "\n[Unreleased]: https://example.org/compare\n[1.0.0rc1]: https://example.org/rc"
    header = "## [1.0.0rc1] - 2026-12-21\n"
    assert release_notes(header + "- Fix" + footer, version) == "- Fix"
    with pytest.raises(ValueError):
        release_notes(header + footer, version)


def test_extract_release_notes() -> None:
    assert package_version("v1.2.3") == "1.2.3"
    assert package_version("v1.2.3-rc.2") == "1.2.3rc2"
    changelog = (
        "## [Unreleased]\nNext\n## [1.2.3rc2] - 2026-12-20\n### Fixed\n"
        "- Bug\n## [1.2.2]\nOlder"
    )
    assert release_notes(changelog, "1.2.3rc2") == "### Fixed\n- Bug"
    for invalid in (changelog, "## [1.2.3]\n", "## [1.2.3]\na\n## [1.2.3]\nb"):
        with pytest.raises(ValueError):
            release_notes(invalid, "1.2.3")


@pytest.mark.parametrize("rehearsal", [True, False])
def test_validate_distribution_for_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rehearsal: bool
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_OUTPUT", "output")
    monkeypatch.setenv("GITHUB_REF_NAME", "master" if rehearsal else "v1.0.0")
    monkeypatch.setenv("RELEASE_TAG", "v1.0.0-rc.2")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_ENV", "env")
    monkeypatch.setenv(
        "GITHUB_EVENT_NAME", "workflow_dispatch" if rehearsal else "push"
    )
    version = "1.0.0rc2.dev42000001" if rehearsal else "1.0.0"
    dist = Path("dist")
    dist.mkdir()
    with pytest.raises(ValueError, match="CHANGELOG"):
        Path("CHANGELOG.md").write_text("## [Unreleased]\n")
        main()
    heading = "1.0.0rc2" if rehearsal else "1.0.0"
    Path("CHANGELOG.md").write_text(f"## [{heading}]\nRelease notes")
    if rehearsal:
        prepare_rehearsal()
        assert Path("env").read_text() == f"SETUPTOOLS_SCM_PRETEND_VERSION={version}\n"
    (dist / f"lumabadger_server-{version}.tar.gz").touch()
    with pytest.raises(ValueError, match="Missing"):
        main()
    (dist / f"lumabadger_server-{version}-py3-none-any.whl").touch()
    main()
    expected = f"version={version}\n"
    if rehearsal:
        expected += "production_version=1.0.0rc2\n"
    assert Path("output").read_text() == expected
    assert Path("release-notes.md").exists() != rehearsal
    (dist / "stale.whl").touch()
    with pytest.raises(ValueError, match="extra"):
        check_build(dist, version)


def test_rehearsal_version_preserves_tag_and_distinguishes_attempts() -> None:
    assert (
        rehearsal_version("v1.0.0-rc.2", 51645794603, 1)
        == "1.0.0rc2.dev51645794603000001"
    )
    assert rehearsal_version("v1.0.0", 42, 2) == "1.0.0.dev42000002"
    with pytest.raises(ValueError):
        rehearsal_version("v1.0.0", 42, 0)
    with pytest.raises(ValueError):
        rehearsal_version("v1.0.0-rc.2\nBAD=value", 42, 1)
