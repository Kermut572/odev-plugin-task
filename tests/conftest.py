"""Make the pure logic modules (`common.*`) importable without odev, and provide throwaway git repositories."""

import subprocess
import sys
from pathlib import Path

import pytest


sys.path.insert(0, Path(__file__).resolve().parents[1].as_posix())


def git(path: Path, *args: str) -> str:
    """Run any git command, used by tests to set up scenarios (not subject to the read-only policy)."""
    return subprocess.run(
        ["git", "-C", path.as_posix(), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def commit(path: Path, filename: str, content: str, message: str) -> str:
    (path / filename).write_text(content)
    git(path, "add", filename)
    git(path, "commit", "--quiet", "-m", message)
    return git(path, "rev-parse", "HEAD")


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """A bare remote with a `17.0-acme` staging branch, a clone of it (the local repo) and a second clone
    (a colleague who can rewrite the remote history).
    """
    for key, value in {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(key, value)

    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", remote.as_posix()], check=True)
    subprocess.run(["git", "init", "--quiet", "-b", "17.0-acme", seed.as_posix()], check=True)
    commit(seed, "a.txt", "a", "first")
    commit(seed, "b.txt", "b", "second")
    git(seed, "remote", "add", "origin", remote.as_posix())
    git(seed, "push", "--quiet", "origin", "17.0-acme")

    local = tmp_path / "local"
    subprocess.run(["git", "clone", "--quiet", "-b", "17.0-acme", remote.as_posix(), local.as_posix()], check=True)

    return {"remote": remote, "colleague": seed, "local": local}
