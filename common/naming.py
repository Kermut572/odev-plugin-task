"""Naming rules: versions, branches, databases and repositories derived from the command arguments.

This module only depends on the standard library so it can be tested without odev.
"""

import re
from dataclasses import dataclass


DEFAULT_ORGANIZATION = "odoo-ps"
"""GitHub organization used when the repository is given as a bare name."""

SAAS_REPOSITORY = "odoo-ps/psbe-custom"
"""Repository holding all SaaS customer modules, one customer per branch."""

TASK_ID_PATTERN = re.compile(r"^\d+$")
MODULE_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")

STAGING_VERSION_PATTERN = re.compile(r"^(?P<saas>saas-?)?(?P<major>\d+)\.(?P<minor>\d+)(?=-|$)")
"""Version at the start of a staging branch: `17.0`, `17.0-acme`, `saas17.2-acme` or `saas-17.2-acme`."""


def version_from_branch(branch: str) -> str | None:
    """Extract the Odoo version from a staging branch name.

    :param branch: Name of the staging branch, e.g. `17.0-acme` or `saas17.2-acme`.
    :return: The version as understood by odev (`17.0`, `saas-17.2`), or None if the name has no version prefix.
    """
    match = STAGING_VERSION_PATTERN.match(branch.strip())

    if match is None:
        return None

    version = f"{match['major']}.{match['minor']}"
    return f"saas-{version}" if match["saas"] else version


def manifest_version(odoo_version: str) -> str:
    """Initial version to write in the manifest of a new module, e.g. `17.0.1.0.0` or `17.2.1.0.0` for SaaS."""
    return f"{odoo_version.removeprefix('saas-')}.1.0.0"


COMPANY_REPOSITORY_PATTERN = re.compile(r"^ps[a-z]{2}-(?P<company>.+)$")
"""Customer repositories are named `ps<country tag>-<company>`, e.g. `psbe-acme`."""


@dataclass(frozen=True)
class TaskNames:
    """Names derived for a task."""

    saas: bool
    company: str
    dev_branch: str
    database: str


def branch_version(branch: str) -> str | None:
    """Version prefix of a branch as written in it: `17.0` for `17.0-acme`, `saas17.2` for `saas17.2-acme`."""
    match = STAGING_VERSION_PATTERN.match(branch.strip())
    return match.group(0) if match else None


def repository_basename(repository: str) -> str:
    """Last part of a repository name, URL or path, without `.git`: `psbe-acme` for `git@github.com:odoo-ps/psbe-acme.git`."""
    return re.split(r"[/:]", repository.strip().rstrip("/").removesuffix(".git"))[-1]


def is_saas_repository(repository: str) -> bool:
    """Whether the repository is the one holding all SaaS customers."""

    def normalize(name: str) -> str:
        return repository_basename(name).lower().replace("_", "-")

    return normalize(repository) == normalize(SAAS_REPOSITORY)


def company_from_repository(repository: str) -> str:
    """Company of a customer repository: `acme` for `odoo-ps/psbe-acme`. Falls back to the repository name."""
    basename = repository_basename(repository)
    match = COMPANY_REPOSITORY_PATTERN.match(basename)
    return match["company"] if match else basename


def company_from_saas_branch(staging: str) -> str | None:
    """Company of a SaaS staging branch `<version>-<company>`: `acme` for `saas17.2-acme`."""
    version = branch_version(staging)

    if version is None:
        return None

    return staging.strip()[len(version) + 1 :] or None


def task_names(repository: str, staging: str, task_id: str, suffix: str, version: str) -> TaskNames:
    """Development branch and database names for a task.

    - SaaS (`psbe-custom`, staging `<version>-<company>`):
      branch `<version>-<company>-<task_id>-<suffix>`, database `<company>_<version>`.
    - SH (repository `ps<country>-<company>`):
      branch `<version>-<task_id>-<suffix>`, database `<company>_<version>`.

    The version is written as in the staging branch name (`17.0`, `saas17.2`), or as given when the staging branch
    name has none.

    :param repository: Repository name (`org/name`), URL or path.
    :param staging: Staging branch the development branch starts from.
    :param task_id: Task number.
    :param suffix: Suffix of the development branch (trigram).
    :param version: Odoo version, used when the staging branch name does not start with one.
    :raises ValueError: When a SaaS staging branch does not follow `<version>-<company>`.
    """
    version_token = branch_version(staging) or version

    if is_saas_repository(repository):
        company = company_from_saas_branch(staging)

        if company is None:
            raise ValueError(f"SaaS staging branch {staging!r} should be named <version>-<company>, e.g. 17.0-acme")

        return TaskNames(
            saas=True,
            company=company,
            dev_branch=f"{staging.strip()}-{task_id}-{suffix}",
            database=f"{company}_{version_token}",
        )

    company = company_from_repository(repository)
    return TaskNames(
        saas=False,
        company=company,
        dev_branch=f"{version_token}-{task_id}-{suffix}",
        database=f"{company}_{version_token}",
    )


def normalize_repository(repository: str | None) -> str:
    """Turn the repository argument into something odev's GitConnector understands.

    - Nothing given: the SaaS repository (customer modules are told apart by their branch).
    - A bare name (`psbe-acme`): a repository of the default organization.
    - Anything else (`org/name`, a URL, a local path) is returned unchanged.
    """
    if not repository or not repository.strip():
        return SAAS_REPOSITORY

    repository = repository.strip()

    if "/" in repository or ":" in repository or repository.startswith(("~", ".")):
        return repository

    return f"{DEFAULT_ORGANIZATION}/{repository}"


def suffix_from_email(email: str | None) -> str | None:
    """Derive the branch suffix (trigram) from an email address: `jdoe@odoo.com` gives `jdoe`."""
    if not email or "@" not in email:
        return None

    local_part = re.sub(r"[^a-z0-9]", "", email.split("@", 1)[0].lower())
    return local_part or None


def is_valid_task_id(task_id: str) -> bool:
    """Task numbers are plain integers."""
    return bool(TASK_ID_PATTERN.match(task_id))


def is_valid_module_name(name: str) -> bool:
    """Technical module names are lowercase identifiers."""
    return bool(MODULE_NAME_PATTERN.match(name))
