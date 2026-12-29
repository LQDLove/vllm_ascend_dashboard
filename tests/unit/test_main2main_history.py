"""Exercise the actual Git output used by the Main2Main collector."""

import subprocess
from pathlib import Path

import pytest

from project_dashboard.main2main_history import (
    BaselineChange,
    local_commits,
    scan_history,
    subject_pr,
)

COMMIT = ".github/vllm-main-verified.commit"
TAG = ".github/vllm-release-tag.commit"
LEGACY = "docs/source/conf.py"
A, B, C = "a" * 40, "b" * 40, "c" * 40


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        cwd=repo,
        text=True,
    ).strip()


def record(repo: Path, subject: str, files: dict[str, str]) -> str:
    for name, value in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", subject)
    return git(repo, "rev-parse", "HEAD")


def test_legacy_migration_and_two_pin_update(tmp_path: Path) -> None:
    git(tmp_path, "init", "-qb", "main")
    initial = (
        "raise RuntimeError('must never execute')\n"
        f"myst_substitutions = {{'main_vllm_commit': '{A}', 'main_vllm_tag': 'v0.20.0'}}"
    )
    record(tmp_path, "Initialize", {LEGACY: initial})
    old = record(tmp_path, "Upgrade (#11)", {LEGACY: initial.replace("0.20", "0.21")})
    record(
        tmp_path, "Migrate (#9801)", {COMMIT: A, TAG: "v0.21.0", LEGACY: "other = {}"}
    )
    record(tmp_path, "Whitespace (#12)", {COMMIT: A + "\n"})
    new = record(tmp_path, "Both (#13)", {COMMIT: B, TAG: "v0.22.0rc1"})
    assert scan_history(tmp_path) == [
        BaselineChange("tag", old, "v0.20.0", "v0.21.0", 11),
        BaselineChange("commit", new, A, B, 13),
        BaselineChange("tag", new, "v0.21.0", "v0.22.0rc1", 13),
    ]
    assert scan_history(tmp_path, old) == [
        BaselineChange("tag", old, "v0.20.0", "v0.21.0", 11)
    ]


def test_merge_records_only_the_landed_transition(tmp_path: Path) -> None:
    git(tmp_path, "init", "-qb", "main")
    record(tmp_path, "Initial", {COMMIT: A})
    git(tmp_path, "checkout", "-qb", "candidate")
    record(tmp_path, "Intermediate (#1)", {COMMIT: B})
    record(tmp_path, "Final", {COMMIT: C})
    git(tmp_path, "checkout", "-q", "main")
    assert scan_history(tmp_path) == []
    git(
        tmp_path,
        "merge",
        "--no-ff",
        "-qm",
        "Merge pull request #23 from dev/candidate",
        "candidate",
    )
    merge = git(tmp_path, "rev-parse", "HEAD")
    rollback = record(tmp_path, "Revert #23", {COMMIT: A})
    record(tmp_path, "Malformed pin (#24)", {COMMIT: "not-a-commit"})
    assert scan_history(tmp_path) == [
        BaselineChange("commit", merge, A, C, 23),
        BaselineChange("commit", rollback, C, A, None),
    ]


def test_partial_mirror_requires_explicit_fetch(tmp_path: Path) -> None:
    source, mirror = tmp_path / "source", tmp_path / "mirror"
    git(tmp_path, "init", "-qb", "main", "source")
    git(source, "config", "uploadpack.allowFilter", "true")
    record(source, "Initial", {COMMIT: A})
    sha = record(source, "Upgrade (#14)", {COMMIT: B})
    git(
        tmp_path,
        "clone",
        "-q",
        "--filter=blob:none",
        "--no-checkout",
        source.as_uri(),
        "mirror",
    )
    with pytest.raises(RuntimeError, match="Missing baseline blob"):
        scan_history(mirror)
    expected = [BaselineChange("commit", sha, A, B, 14)]
    assert scan_history(mirror, allow_lazy_fetch=True) == expected
    assert scan_history(mirror) == expected


def test_local_commits_peels_tags_and_skips_missing_objects(tmp_path: Path) -> None:
    git(tmp_path, "init", "-qb", "main")
    first = record(tmp_path, "Add parser (#123)\n\nCloses #321", {COMMIT: A})
    git(tmp_path, "tag", "-a", "v0.34.0", "-m", "Release notes (#999)")
    second = record(tmp_path, "Backport #421", {COMMIT: B})
    git(tmp_path, "tag", "v0.35.0")
    refs = {first[:12], "v0.34.0", "v0.35.0", "v0.36.0", C}
    metadata = local_commits(tmp_path, refs)
    assert metadata == {
        first[:12]: {"sha": first, "title": "Add parser (#123)"},
        "v0.34.0": {"sha": first, "title": "Add parser (#123)"},
        "v0.35.0": {"sha": second, "title": "Backport #421"},
    }
    assert subject_pr(metadata["v0.34.0"]["title"]) == 123
    assert subject_pr(metadata["v0.35.0"]["title"]) is None
    assert subject_pr("Merge pull request #456 from dev/branch") == 456
