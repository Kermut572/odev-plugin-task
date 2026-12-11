"""Git operations restricted to reading from remotes and moving local refs.

Every git call made by this plugin goes through `ReadOnlyGit.run`, which refuses any subcommand that could
publish or record anything: no push, no commit, no tag, no remote edition. Only local branches, the index of
the working tree and the stash are ever modified.

This module only depends on the standard library so it can be tested without odev.
"""

import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path


ALLOWED_SUBCOMMANDS = frozenset(
    {
        "branch",
        "checkout",
        "cherry",
        "config",
        "fetch",
        "for-each-ref",
        "log",
        "ls-remote",
        "merge-base",
        "reset",
        "rev-list",
        "rev-parse",
        "show-ref",
        "stash",
        "status",
        "symbolic-ref",
    }
)
"""Subcommands this plugin may run. Anything else (push, commit, tag, remote, rebase...) is refused."""

FORBIDDEN_OPTIONS = {
    "branch": {"-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-u", "--set-upstream-to",
               "--unset-upstream", "--edit-description"},
    "fetch": {"--prune-tags", "--refmap", "--recurse-submodules"},
    "stash": {"drop", "clear", "pop", "apply", "branch"},
    "symbolic-ref": {"-d", "--delete"},
}
"""Options refused even on allowed subcommands, because they delete or rewrite data the user may care about."""

REQUIRED_OPTIONS = {
    "config": ({"--get", "--get-regexp", "--get-all"}, "only reading the configuration is allowed"),
    "symbolic-ref": ({"-q", "--quiet", "--short"}, "only reading HEAD is allowed"),
}
"""Subcommands only allowed with one of the given options."""


FORBIDDEN_OPTION_PREFIXES = ("--upload-pack", "--receive-pack", "--exec", "--config", "--template")
"""Options refused on every subcommand, also in their `--option=value` form: they make git run a program of the
caller's choosing, or change configuration."""

SAFE_CONFIG = (
    # Hooks run on checkout, reset, fetch... (post-checkout, reference-transaction): a hook could push
    "core.hooksPath=/dev/null",
    # A file system monitor is a program run on every `git status`
    "core.fsmonitor=false",
)
"""Configuration forced on every git call, overriding the repository and user configuration."""

SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/+-]*$")
"""Remote and branch names accepted from the command line: no leading dash, so they cannot be read as options."""


def is_safe_name(name: str) -> bool:
    """Whether a remote or branch name can be passed to git without being mistaken for an option or a revision
    expression (`..`, `@{`, `~`, `^`, `:`...).
    """
    return (
        bool(SAFE_NAME_PATTERN.match(name))
        and ".." not in name
        and "//" not in name
        and not name.endswith((".", "/", ".lock"))
    )


class GitError(Exception):
    """A git command failed, or was refused by the read-only policy."""


class ReadOnlyPolicyError(GitError):
    """A git command was refused because it could write to a repository."""


def check_policy(args: tuple[str, ...]) -> None:
    """Raise if the git command described by `args` is not allowed by the read-only policy.

    :param args: Arguments passed to git, starting with the subcommand.
    """
    if not args:
        raise ReadOnlyPolicyError("No git subcommand given")

    subcommand, *options = args

    if subcommand.startswith("-"):
        # Global options such as `-c key=value` could alter what a subcommand does
        raise ReadOnlyPolicyError(f"Global git option {subcommand!r} is not allowed")

    if subcommand not in ALLOWED_SUBCOMMANDS:
        raise ReadOnlyPolicyError(f"git {subcommand} is not allowed: this plugin never writes to repositories")

    if dangerous := [option for option in options if option.startswith(FORBIDDEN_OPTION_PREFIXES)]:
        raise ReadOnlyPolicyError(f"git option {dangerous[0].split('=')[0]!r} is not allowed")

    if forbidden := FORBIDDEN_OPTIONS.get(subcommand, set()) & set(options):
        raise ReadOnlyPolicyError(f"git {subcommand} {' '.join(sorted(forbidden))} is not allowed")

    if subcommand in REQUIRED_OPTIONS:
        required, reason = REQUIRED_OPTIONS[subcommand]
        if not required & set(options):
            raise ReadOnlyPolicyError(f"git {subcommand}: {reason}")

    if subcommand == "stash" and options and options[0] not in {"push", "list", "show"}:
        raise ReadOnlyPolicyError(f"git stash {options[0]} is not allowed")


class ReadOnlyGit:
    """Thin wrapper around the git executable enforcing the read-only policy."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        """Run git in the repository and return the completed process.

        :param args: Arguments passed to git, starting with the subcommand.
        :param check: Raise GitError when git exits with a non-zero status.
        """
        check_policy(args)
        process = subprocess.run(  # noqa: S603 - arguments are validated above, no shell involved
            ["git", "-C", self.path.as_posix(), *self._config_arguments(), *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            env=None,
        )

        if check and process.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {(process.stderr or process.stdout).strip()}")

        return process

    @staticmethod
    def _config_arguments() -> list[str]:
        return [argument for config in SAFE_CONFIG for argument in ("-c", config)]

    def output(self, *args: str) -> str:
        """Run git and return its stripped standard output."""
        return self.run(*args).stdout.strip()

    # --- Queries ----------------------------------------------------------------

    def ref_exists(self, ref: str) -> bool:
        """Whether a ref (branch, remote branch, sha) resolves to a commit."""
        return self.run("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).returncode == 0

    def sha(self, ref: str) -> str:
        """Commit sha a ref points to."""
        return self.output("rev-parse", "--verify", f"{ref}^{{commit}}")

    def current_branch(self) -> str | None:
        """Name of the checked out branch, None when HEAD is detached."""
        process = self.run("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        if process.returncode != 0:
            return None
        return process.stdout.strip() or None

    def is_dirty(self) -> bool:
        """Whether tracked files have uncommitted changes (untracked files are carried over by checkouts)."""
        return bool(self.output("status", "--porcelain", "--untracked-files=no"))

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Whether `ancestor` is reachable from `descendant`."""
        return self.run("merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0

    def remote_branch_exists(self, remote: str, branch: str) -> bool:
        """Whether the remote has a branch with this exact name (asks the remote, does not rely on local refs)."""
        return bool(self.output("ls-remote", "--heads", remote, f"refs/heads/{branch}"))

    def unique_commits(self, upstream: str, head: str) -> list[str]:
        """Commits of `head` whose changes are not on `upstream`, compared by patch-id (survives rebases).

        :return: One line per commit, as `<short sha> <subject>`.
        """
        lines = self.output("cherry", "-v", "--abbrev=10", upstream, head).splitlines()
        return [line[2:] for line in lines if line.startswith("+ ")]

    # --- Local writes -----------------------------------------------------------

    def fetch_branch(self, remote: str, branch: str) -> None:
        """Fetch a single branch from the remote into its remote-tracking ref."""
        self.run("fetch", "--prune", remote, f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}")

    def stash(self, message: str) -> None:
        """Stash uncommitted changes to tracked files."""
        self.run("stash", "push", "--message", message)

    def move_branch(self, branch: str, target: str) -> None:
        """Point a local branch to `target`. The branch may be the checked out one, as long as the tree is clean."""
        if self.current_branch() == branch:
            if self.is_dirty():
                raise GitError(f"Cannot move checked out branch {branch!r} with uncommitted changes")
            self.run("reset", "--hard", "--quiet", target)
        else:
            self.run("branch", "--force", "--no-track", branch, target)

    def backup_branch(self, branch: str) -> str:
        """Keep the current state of a branch under a new local branch before moving it, return its name."""
        backup = f"{branch}-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"  # noqa: DTZ005
        self.run("branch", "--no-track", backup, branch)
        return backup


class StagingState(Enum):
    """How the local staging branch relates to the remote one."""

    MISSING = "missing"
    """No local branch yet."""

    UP_TO_DATE = "up-to-date"
    """Local and remote point to the same commit."""

    BEHIND = "behind"
    """Remote has new commits, can be fast-forwarded."""

    AHEAD = "ahead"
    """Local has commits the remote does not have, on top of it."""

    REWRITTEN = "rewritten"
    """Remote history was rewritten and every local commit has an equivalent on the remote: safe to reset."""

    DIVERGED = "diverged"
    """Remote history was rewritten and some local commits have no equivalent on the remote."""


@dataclass
class StagingReport:
    """Result of comparing the local staging branch to the remote one."""

    state: StagingState
    unique_commits: list[str] = field(default_factory=list)


def inspect_staging(git: ReadOnlyGit, branch: str, remote: str) -> StagingReport:
    """Compare the local staging branch with its remote counterpart (which must have been fetched)."""
    remote_ref = f"refs/remotes/{remote}/{branch}"
    local_ref = f"refs/heads/{branch}"

    if not git.ref_exists(local_ref):
        return StagingReport(StagingState.MISSING)

    if git.sha(local_ref) == git.sha(remote_ref):
        return StagingReport(StagingState.UP_TO_DATE)

    if git.is_ancestor(local_ref, remote_ref):
        return StagingReport(StagingState.BEHIND)

    unique = git.unique_commits(remote_ref, local_ref)

    if git.is_ancestor(remote_ref, local_ref):
        return StagingReport(StagingState.AHEAD, unique)

    if not unique:
        return StagingReport(StagingState.REWRITTEN)

    return StagingReport(StagingState.DIVERGED, unique)


def create_staging_branch(git: ReadOnlyGit, branch: str, remote: str) -> None:
    """Create the local staging branch tracking the remote one."""
    git.run("branch", "--track", branch, f"{remote}/{branch}")


class DevBranchOrigin(Enum):
    """Where the development branch came from."""

    LOCAL = "existing local branch"
    REMOTE = "existing remote branch"
    CREATED = "new branch"


def checkout_dev_branch(git: ReadOnlyGit, dev_branch: str, staging: str, remote: str) -> DevBranchOrigin:
    """Check out the development branch, creating it from the remote staging branch if it does not exist anywhere.

    A new branch is created without upstream so that nothing gets pushed by accident.
    """
    if git.ref_exists(f"refs/heads/{dev_branch}"):
        git.run("checkout", "--quiet", dev_branch)
        return DevBranchOrigin.LOCAL

    if git.remote_branch_exists(remote, dev_branch):
        git.fetch_branch(remote, dev_branch)
        git.run("checkout", "--quiet", "--track", "-b", dev_branch, f"{remote}/{dev_branch}")
        return DevBranchOrigin.REMOTE

    git.run("checkout", "--quiet", "--no-track", "-b", dev_branch, f"{remote}/{staging}")
    return DevBranchOrigin.CREATED
