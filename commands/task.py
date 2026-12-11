"""Prepare everything needed to start working on a task."""

import os
from pathlib import Path

from odev.common import args, progress
from odev.common.commands import Command
from odev.common.connectors import GitConnector
from odev.common.databases import LocalDatabase
from odev.common.logging import logging
from odev.common.version import OdooVersion
from odev.plugins.odev_plugin_task.common import naming
from odev.plugins.odev_plugin_task.common.git import (
    DevBranchOrigin,
    GitError,
    ReadOnlyGit,
    StagingState,
    checkout_dev_branch,
    create_staging_branch,
    inspect_staging,
    is_safe_name,
)
from odev.plugins.odev_plugin_task.common.scaffold import (
    TECH_TOOLS_REPOSITORY,
    find_module_templates,
    find_modules,
    write_minimal_module,
)


logger = logging.getLogger(__name__)

SUFFIX_ENVIRONMENT_VARIABLE = "ODEV_TASK_SUFFIX"


class TaskCommand(Command):
    """Prepare a development environment for a task: clone the repository if needed, update the staging branch
    (repairing it if its history was rewritten), create the development branch, scaffold a module if the branch
    has none, then create the local database `<company>_<version>` with the modules installed.

    Development branch: `<version>-<task>-<suffix>` for SH repositories (`ps<country>-<company>`),
    `<version>-<company>-<task>-<suffix>` for SaaS (staging branch `<version>-<company>` in psbe-custom).

    Nothing is ever pushed or committed: remotes are only read from.
    """

    _name = "task"

    task_id = args.String(description="Task number, used in the branch and database names.")
    staging = args.String(
        description="""Staging branch the development branch starts from, e.g. `17.0`, `17.0-acme`, `saas17.2-acme`.
        The Odoo version is read from its name.""",
    )
    repository = args.String(
        nargs="?",
        description=f"""Repository as a URL, `organization/name` or bare name (in the {naming.DEFAULT_ORGANIZATION!r}
        organization). Defaults to {naming.SAAS_REPOSITORY!r}, where SaaS customers are told apart by branch.""",
    )
    module = args.List(
        aliases=["-m", "--module"],
        description="""Comma-separated modules to install. Those missing from the branch are scaffolded.
        Defaults to every module found at the root of the repository.""",
    )
    version_argument = args.String(
        name="version",
        aliases=["-V", "--version"],
        description="Odoo version, when it cannot be read from the staging branch name.",
    )
    suffix = args.String(
        aliases=["--suffix"],
        description=f"""Suffix of the development branch. Defaults to ${SUFFIX_ENVIRONMENT_VARIABLE}, then to the
        part before '@' of the git `user.email`.""",
    )
    remote = args.String(aliases=["--remote"], default="origin", description="Name of the git remote to read from.")
    db = args.String(aliases=["-d", "--db"], description="Name of the database, defaults to `<company>_<version>`.")
    no_db = args.Flag(aliases=["--no-db"], description="Only prepare the repository, do not create a database.")

    def run(self):
        if not naming.is_valid_task_id(self.args.task_id):
            raise self.error(f"Task number {self.args.task_id!r} should only contain digits")

        for label, value in (("staging branch", self.args.staging), ("remote", self.args.remote)):
            if not is_safe_name(value):
                raise self.error(f"Invalid {label} name {value!r}")

        self.version = self._resolve_version()
        self.suffix = self._resolve_suffix()

        connector = self._clone(naming.normalize_repository(self.args.repository))
        self.path = connector.path
        self.git = ReadOnlyGit(self.path)

        try:
            self.names = naming.task_names(
                connector.name, self.args.staging, self.args.task_id, self.suffix, self.version
            )
        except ValueError as error:
            raise self.error(str(error)) from error

        self.dev_branch = self.names.dev_branch

        try:
            self._prepare_branches()
        except GitError as error:
            raise self.error(str(error)) from error

        modules = self._prepare_modules()
        database = None if self.args.no_db else self._prepare_database(modules)
        self._print_summary(connector, modules, database)

    # --- Arguments ----------------------------------------------------------------

    def _resolve_version(self) -> str:
        version = self.args.version or naming.version_from_branch(self.args.staging)

        if not version:
            version = self.console.text(f"Odoo version of branch {self.args.staging!r}?").strip()

        try:
            OdooVersion(version)
        except Exception as error:
            raise self.error(f"Invalid Odoo version {version!r}") from error

        return version

    def _resolve_suffix(self) -> str:
        suffix = self.args.suffix or os.environ.get(SUFFIX_ENVIRONMENT_VARIABLE)

        if not suffix:
            email = ReadOnlyGit(Path.home()).run("config", "--get", "user.email", check=False).stdout.strip()
            suffix = naming.suffix_from_email(email)

        if not suffix:
            suffix = self.console.text("Suffix for the development branch (your trigram)?").strip()

        if not suffix or not is_safe_name(suffix):
            raise self.error(f"A valid suffix is needed to name the development branch, got {suffix!r}")

        return suffix

    # --- Repository ---------------------------------------------------------------

    def _clone(self, repository: str) -> GitConnector:
        connector = GitConnector(repository)

        if not connector.exists:
            connector.clone()

        if not connector.exists:
            raise self.error(f"Could not clone repository {connector.name!r}")

        logger.info(f"Using repository {connector.name!r} at {connector.path.as_posix()}")
        return connector

    def _prepare_branches(self):
        staging, remote = self.args.staging, self.args.remote

        with progress.spinner(f"Fetching {remote}/{staging}"):
            if not self.git.remote_branch_exists(remote, staging):
                raise self.error(f"Branch {staging!r} does not exist on remote {remote!r} of {self.path.as_posix()}")
            self.git.fetch_branch(remote, staging)

        current = self.git.current_branch()

        if current != self.dev_branch and self.git.is_dirty():
            self._handle_dirty_tree(current)

        self._sync_staging()

        if current == self.dev_branch:
            logger.info(f"Already on development branch {self.dev_branch!r}")
            return

        origin = checkout_dev_branch(self.git, self.dev_branch, staging, remote)
        logger.info(f"Checked out {origin.value} {self.dev_branch!r}")

        if origin == DevBranchOrigin.CREATED:
            logger.info(f"Branch {self.dev_branch!r} has no upstream, nothing will be pushed unless you do it")

    def _handle_dirty_tree(self, current: str | None):
        logger.warning(f"Branch {current or 'HEAD'!r} has uncommitted changes to tracked files")
        choice = self.console.select(
            "What should be done with them?",
            [("stash", "Stash them (git stash), restore later with `git stash pop`"), ("abort", "Abort")],
            default="stash",
        )

        if choice != "stash":
            raise self.error("Aborted, commit or stash your changes then run the command again")

        self.git.stash(f"odev task {self.args.task_id}: changes left on {current or 'HEAD'}")
        logger.info("Changes stashed")

    def _sync_staging(self):
        staging, remote = self.args.staging, self.args.remote
        remote_ref = f"{remote}/{staging}"
        report = inspect_staging(self.git, staging, remote)

        if report.state == StagingState.MISSING:
            create_staging_branch(self.git, staging, remote)
            logger.info(f"Created local branch {staging!r} from {remote_ref!r}")

        elif report.state == StagingState.UP_TO_DATE:
            logger.info(f"Local branch {staging!r} is up to date")

        elif report.state == StagingState.BEHIND:
            self.git.move_branch(staging, remote_ref)
            logger.info(f"Fast-forwarded local branch {staging!r} to {remote_ref!r}")

        elif report.state == StagingState.AHEAD:
            logger.warning(
                f"Local branch {staging!r} has commits not on {remote_ref!r}, it is left untouched:\n"
                + self._format_commits(report.unique_commits)
            )

        elif report.state == StagingState.REWRITTEN:
            self.git.move_branch(staging, remote_ref)
            logger.info(
                f"History of {remote_ref!r} was rewritten, no local work would be lost: "
                f"reset local branch {staging!r} to it"
            )

        elif report.state == StagingState.DIVERGED:
            self._handle_diverged_staging(report.unique_commits)

    def _handle_diverged_staging(self, commits: list[str]):
        staging, remote = self.args.staging, self.args.remote
        logger.warning(
            f"History of {remote}/{staging} was rewritten and local branch {staging!r} has commits "
            f"whose changes are not on the remote:\n" + self._format_commits(commits)
        )
        choice = self.console.select(
            f"What should be done with local branch {staging!r}?",
            [
                ("reset", f"Reset it to {remote}/{staging}, keeping a backup branch of the current state"),
                ("keep", "Keep it as is (the development branch starts from the remote anyway)"),
                ("abort", "Abort"),
            ],
            default="keep",
        )

        if choice == "abort":
            raise self.error("Aborted")

        if choice == "reset":
            backup = self.git.backup_branch(staging)
            self.git.move_branch(staging, f"{remote}/{staging}")
            logger.info(f"Reset local branch {staging!r}, previous state kept in {backup!r}")

    @staticmethod
    def _format_commits(commits: list[str]) -> str:
        return "\n".join(f"  {commit}" for commit in commits)

    # --- Modules ------------------------------------------------------------------

    def _prepare_modules(self) -> list[str]:
        existing = find_modules(self.path)
        requested: list[str] = self.args.module or []

        if not requested and not existing:
            logger.warning(f"No module found on branch {self.dev_branch!r}")
            name = self.console.text("Technical name of the module to scaffold?").strip()
            requested = [name] if name else []

        for name in requested:
            if name in existing:
                continue

            if not naming.is_valid_module_name(name):
                raise self.error(f"Invalid module name {name!r}: use lowercase letters, digits and underscores")

            self._scaffold(name)

        modules = requested or existing

        if not modules:
            logger.warning("No module to install")

        return modules

    def _scaffold(self, name: str):
        template = self._module_template()

        if template is not None:
            from copier import run_copy  # noqa: PLC0415 - only needed when scaffolding

            try:
                from copier import Settings  # noqa: PLC0415
            except ImportError:  # older copier versions only have the (now deprecated) settings module
                from copier.settings import Settings  # noqa: PLC0415

            logger.info(f"Scaffolding {name!r} from template {template.as_posix()}, answer its questions below")
            # Templates may declare tasks (shell commands) and Jinja extensions (Python code): refuse both, and ignore
            # the user's Copier settings, whose `trust` list would allow them regardless of `unsafe=False`
            run_copy(str(template), str(self.path), settings=Settings(trust=[]), unsafe=False, skip_tasks=True)

            if (self.path / name / "__manifest__.py").is_file():
                logger.info(f"Scaffolded module {name!r}, files are left uncommitted")
                return

            logger.warning(f"Template did not create {name!r} (another name was given?), writing a minimal module")

        if (self.path / name).exists():
            raise self.error(f"{(self.path / name).as_posix()} exists but has no manifest")

        write_minimal_module(self.path, name, naming.manifest_version(self.version))
        logger.info(f"Wrote minimal module {name!r}, files are left uncommitted")

    def _module_template(self) -> Path | None:
        """Module template from the PS tech tools, None if it cannot be found."""
        tools = GitConnector(TECH_TOOLS_REPOSITORY)

        try:
            if not tools.exists:
                tools.clone()
            else:
                self._refresh_tools(ReadOnlyGit(tools.path))
        except Exception as error:  # noqa: BLE001 - the template is optional, a minimal module is the fallback
            logger.warning(f"Could not get {TECH_TOOLS_REPOSITORY!r}: {error}")

        if not tools.exists:
            return None

        templates = find_module_templates(tools.path)

        if not templates:
            logger.info(f"No module template found in {TECH_TOOLS_REPOSITORY!r}")
            return None

        if len(templates) == 1:
            return templates[0]

        return self.console.select(
            "Which module template to use?",
            [(template, template.relative_to(tools.path).as_posix()) for template in templates],
        )

    @staticmethod
    def _refresh_tools(git: ReadOnlyGit):
        """Fast-forward the local tech tools clone if possible, otherwise use it as is."""
        branch = git.current_branch()

        if branch is None or git.is_dirty() or not git.remote_branch_exists("origin", branch):
            return

        git.fetch_branch("origin", branch)

        if git.is_ancestor(f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
            git.move_branch(branch, f"origin/{branch}")

    # --- Database -----------------------------------------------------------------

    def _prepare_database(self, modules: list[str]) -> str | None:
        name = self.args.db or self.names.database

        if LocalDatabase(name).exists:
            logger.info(
                f"Database {name!r} already exists, it is left as is: install new modules with "
                f"`odev run {name} -i <modules>`, or `odev delete {name}` to start over"
            )
            return name

        create_args = ["--version", self.version, name, self.path.as_posix()]

        if modules:
            create_args += ["--init", ",".join(modules)]

        if not self.odev.run_command("create", *create_args):
            logger.error(f"Database {name!r} could not be created, the repository is ready though")
            return None

        return name

    def _print_summary(self, connector: GitConnector, modules: list[str], database: str | None):
        lines = [
            f"Repository  {connector.name} ({self.path.as_posix()})",
            f"Kind        {'SaaS' if self.names.saas else 'SH'}, company {self.names.company!r}",
            f"Branch      {self.dev_branch} (from {self.args.remote}/{self.args.staging})",
            f"Version     {self.version}",
            f"Modules     {', '.join(modules) or '-'}",
            f"Database    {database or '-'}",
        ]

        if database:
            lines.append(f"Run it with `odev run {database}`")

        logger.info("Task ready:\n" + "\n".join(f"  {line}" for line in lines))
