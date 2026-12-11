import pytest
from common.git import (
    DevBranchOrigin,
    ReadOnlyGit,
    ReadOnlyPolicyError,
    StagingState,
    check_policy,
    checkout_dev_branch,
    inspect_staging,
    is_safe_name,
)

from conftest import commit, git


# --- Read-only policy -----------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ("push", "origin", "main"),
        ("commit", "-m", "x"),
        ("tag", "v1"),
        ("remote", "set-url", "origin", "x"),
        ("rebase", "main"),
        ("cherry-pick", "abc"),
        ("merge", "main"),
        ("update-ref", "refs/heads/x", "abc"),
        ("-c", "alias.x=push", "x"),
        ("branch", "-D", "main"),
        ("branch", "--set-upstream-to", "origin/main"),
        ("config", "user.name", "x"),
        ("stash", "drop"),
        ("stash", "pop"),
        (),
    ],
)
def test_policy_refuses_writes(args):
    with pytest.raises(ReadOnlyPolicyError):
        check_policy(args)


@pytest.mark.parametrize(
    "args",
    [
        ("fetch", "--prune", "origin", "+refs/heads/a:refs/remotes/origin/a"),
        ("ls-remote", "--heads", "origin"),
        ("checkout", "--no-track", "-b", "dev", "origin/main"),
        ("branch", "--force", "--no-track", "main", "origin/main"),
        ("config", "--get", "user.email"),
        ("stash", "push", "--message", "x"),
        ("cherry", "-v", "a", "b"),
    ],
)
def test_policy_allows_reads_and_local_moves(args):
    check_policy(args)


def test_wrapper_enforces_policy(repos):
    with pytest.raises(ReadOnlyPolicyError):
        ReadOnlyGit(repos["local"]).run("push", "origin", "17.0-acme")


# --- Staging branch -------------------------------------------------------------


def fetched(repos) -> ReadOnlyGit:
    rgit = ReadOnlyGit(repos["local"])
    rgit.fetch_branch("origin", "17.0-acme")
    return rgit


def test_up_to_date(repos):
    assert inspect_staging(fetched(repos), "17.0-acme", "origin").state == StagingState.UP_TO_DATE


def test_missing(repos):
    rgit = ReadOnlyGit(repos["local"])
    git(repos["local"], "checkout", "--quiet", "--detach")
    git(repos["local"], "branch", "-D", "17.0-acme")
    assert inspect_staging(rgit, "17.0-acme", "origin").state == StagingState.MISSING


def test_behind_is_fast_forwarded(repos):
    head = commit(repos["colleague"], "c.txt", "c", "third")
    git(repos["colleague"], "push", "--quiet", "origin", "17.0-acme")

    rgit = fetched(repos)
    assert inspect_staging(rgit, "17.0-acme", "origin").state == StagingState.BEHIND

    rgit.move_branch("17.0-acme", "origin/17.0-acme")
    assert rgit.sha("17.0-acme") == head


def test_ahead_keeps_local_commits(repos):
    commit(repos["local"], "mine.txt", "x", "local work")
    report = inspect_staging(fetched(repos), "17.0-acme", "origin")
    assert report.state == StagingState.AHEAD
    assert [c.split(" ", 1)[1] for c in report.unique_commits] == ["local work"]


def test_rewritten_history_without_local_work(repos):
    """Colleague rebased/amended: same changes, different shas. Nothing local would be lost."""
    colleague = repos["colleague"]
    git(colleague, "commit", "--quiet", "--amend", "-m", "second (reworded)")
    git(colleague, "push", "--quiet", "--force", "origin", "17.0-acme")

    rgit = fetched(repos)
    assert inspect_staging(rgit, "17.0-acme", "origin").state == StagingState.REWRITTEN

    rgit.move_branch("17.0-acme", "origin/17.0-acme")
    assert rgit.sha("17.0-acme") == rgit.sha("origin/17.0-acme")


def test_rewritten_history_with_local_work(repos):
    commit(repos["local"], "mine.txt", "x", "local work")
    colleague = repos["colleague"]
    git(colleague, "reset", "--quiet", "--hard", "HEAD~1")
    commit(colleague, "other.txt", "y", "replacement")
    git(colleague, "push", "--quiet", "--force", "origin", "17.0-acme")

    rgit = fetched(repos)
    report = inspect_staging(rgit, "17.0-acme", "origin")
    assert report.state == StagingState.DIVERGED
    assert sorted(c.split(" ", 1)[1] for c in report.unique_commits) == ["local work", "second"]

    before = rgit.sha("17.0-acme")
    backup = rgit.backup_branch("17.0-acme")
    rgit.move_branch("17.0-acme", "origin/17.0-acme")
    assert rgit.sha(backup) == before


def test_move_checked_out_branch_refuses_dirty_tree(repos):
    commit(repos["colleague"], "c.txt", "c", "third")
    git(repos["colleague"], "push", "--quiet", "origin", "17.0-acme")
    (repos["local"] / "a.txt").write_text("changed")

    rgit = fetched(repos)
    assert rgit.is_dirty()
    with pytest.raises(Exception, match="uncommitted"):
        rgit.move_branch("17.0-acme", "origin/17.0-acme")

    rgit.stash("test")
    assert not rgit.is_dirty()
    rgit.move_branch("17.0-acme", "origin/17.0-acme")


# --- Development branch ---------------------------------------------------------


def test_dev_branch_created_without_upstream(repos):
    rgit = fetched(repos)
    origin = checkout_dev_branch(rgit, "17.0-acme-123-jdoe", "17.0-acme", "origin")

    assert origin == DevBranchOrigin.CREATED
    assert rgit.current_branch() == "17.0-acme-123-jdoe"
    assert rgit.sha("HEAD") == rgit.sha("origin/17.0-acme")
    assert rgit.run("config", "--get", "branch.17.0-acme-123-jdoe.remote", check=False).returncode != 0


def test_dev_branch_reused_when_local(repos):
    rgit = fetched(repos)
    checkout_dev_branch(rgit, "17.0-acme-123-jdoe", "17.0-acme", "origin")
    head = commit(repos["local"], "work.txt", "w", "work in progress")
    git(repos["local"], "checkout", "--quiet", "17.0-acme")

    assert checkout_dev_branch(rgit, "17.0-acme-123-jdoe", "17.0-acme", "origin") == DevBranchOrigin.LOCAL
    assert rgit.sha("HEAD") == head


def test_dev_branch_taken_from_remote(repos):
    colleague = repos["colleague"]
    git(colleague, "checkout", "--quiet", "-b", "17.0-acme-123-jdoe")
    head = commit(colleague, "work.txt", "w", "pushed earlier")
    git(colleague, "push", "--quiet", "origin", "17.0-acme-123-jdoe")

    rgit = fetched(repos)
    assert checkout_dev_branch(rgit, "17.0-acme-123-jdoe", "17.0-acme", "origin") == DevBranchOrigin.REMOTE
    assert rgit.sha("HEAD") == head


def test_nothing_reaches_the_remote(repos):
    """Whole flow: the remote refs are exactly the same before and after."""
    before = git(repos["remote"], "for-each-ref")

    rgit = fetched(repos)
    commit(repos["local"], "mine.txt", "x", "local work")
    rgit.backup_branch("17.0-acme")
    rgit.move_branch("17.0-acme", "origin/17.0-acme")
    checkout_dev_branch(rgit, "17.0-acme-123-jdoe", "17.0-acme", "origin")

    assert git(repos["remote"], "for-each-ref") == before


# --- Hardening ------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ("fetch", "--upload-pack=touch /tmp/pwned", "origin"),
        ("fetch", "--upload-pack", "touch /tmp/pwned", "origin"),
        ("ls-remote", "--upload-pack=x", "origin"),
        ("ls-remote", "--exec=x", "origin"),
        ("checkout", "--config=x"),
        ("rev-parse", "--template=x"),
    ],
)
def test_policy_refuses_command_execution_options(args):
    with pytest.raises(ReadOnlyPolicyError):
        check_policy(args)


@pytest.mark.parametrize("name", ["17.0-acme", "saas17.2-acme", "origin", "upstream", "feature/x", "alnav"])
def test_safe_names(name):
    assert is_safe_name(name)


@pytest.mark.parametrize(
    "name", ["--upload-pack=x", "-f", "", "a..b", "HEAD@{1}", "a~1", "a^", "a:b", "a b", "x.lock", "a/", "a//b", "a;rm"]
)
def test_unsafe_names(name):
    assert not is_safe_name(name)


HOOKS = (
    "post-checkout",
    "reference-transaction",
    "pre-auto-gc",
    "post-merge",
    "post-rewrite",
    "pre-push",
    "pre-commit",
    "post-index-change",
)


def test_hooks_never_run(repos, tmp_path):
    """A hook trying to push and leaving a marker must not run during any operation the plugin performs."""
    local, marker = repos["local"], tmp_path / "hook-ran"
    hooks = local / ".git" / "hooks"
    for hook in HOOKS:
        (hooks / hook).write_text(f"#!/bin/sh\ntouch {marker}\ngit -c core.hooksPath=/dev/null push --quiet --force origin HEAD:refs/heads/hacked 2>/dev/null\n")
        (hooks / hook).chmod(0o755)

    commit(repos["colleague"], "c.txt", "c", "third")
    git(repos["colleague"], "push", "--quiet", "origin", "17.0-acme")
    before = git(repos["remote"], "for-each-ref")

    rgit = fetched(repos)
    (local / "a.txt").write_text("dirty")
    rgit.stash("test")
    assert inspect_staging(rgit, "17.0-acme", "origin").state == StagingState.BEHIND
    rgit.backup_branch("17.0-acme")
    rgit.move_branch("17.0-acme", "origin/17.0-acme")  # checked out: reset --hard
    checkout_dev_branch(rgit, "17.0-acme-123-jdoe", "17.0-acme", "origin")
    rgit.move_branch("17.0-acme", "origin/17.0-acme")  # not checked out: branch --force

    assert not marker.exists()
    assert git(repos["remote"], "for-each-ref") == before


def test_fsmonitor_program_never_runs(repos, tmp_path):
    marker = tmp_path / "fsmonitor-ran"
    script = tmp_path / "fsmonitor.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    git(repos["local"], "config", "core.fsmonitor", script.as_posix())

    ReadOnlyGit(repos["local"]).is_dirty()
    assert not marker.exists()
