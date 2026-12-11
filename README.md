# ODEV - Task

One command to go from a task number to a ready development environment:

```bash
odev task <task_id> <staging_branch> [repository]
```

1. **Repository**: cloned under odev's repositories path if missing. Given as a URL, `org/name`, a bare name
   (`odoo-ps` organization) or a local path. Left out, it defaults to the SaaS repository `odoo-ps/psbe-custom`,
   where customers are told apart by branch.
2. **Staging branch**: fetched, then the local copy is brought up to date:
   - behind the remote: fast-forwarded;
   - remote history rewritten, every local commit has an equivalent on the remote (compared by patch-id): reset;
   - local commits that would be lost: listed, then you choose to reset (a `<branch>-backup-<date>` branch is kept),
     keep it, or abort;
   - ahead of the remote: left untouched.
3. **Development branch**: checked out if it exists locally, tracked if it exists on the remote, otherwise created
   from `origin/<staging>` **without upstream**. See [Naming](#naming).
4. **Modules**: those passed with `-m` that are missing are scaffolded. With no module on the branch, you are asked
   for a name. A Copier module template from `odoo-ps/psbe-ps-tech-tools` is used when one is found, otherwise
   a minimal module (manifest, `__init__.py`, `models/`) is written. Files are left uncommitted.
5. **Database** `<company>_<version>`: created with the version read from the staging branch name, the repository
   as addons path and the modules installed. An existing database is left as is (it is shared by all the tasks of
   a company and version).

Running the command again for the same task is safe: each step skips what is already done.

## Naming

|                    | SaaS                                    | SH                                      |
|--------------------|-----------------------------------------|-----------------------------------------|
| Repository         | `odoo-ps/psbe-custom`                   | `ps<country>-<company>`, e.g. `psbe-acme` |
| Staging branch     | `<version>-<company>`, e.g. `17.0-acme`, `saas17.2-acme` | any, given as argument     |
| Company read from  | the staging branch                      | the repository name                     |
| Development branch | `<version>-<company>-<task_id>-<suffix>` | `<version>-<task_id>-<suffix>`         |
| Database           | `<company>_<version>`                   | `<company>_<version>`                   |

The version is written as in the staging branch name (`17.0`, `saas17.2`). For SH staging branches whose name does
not start with a version, pass it with `-V` (or answer the prompt).

## Examples

```bash
odev task 4521337 17.0-acme                      # SaaS → branch 17.0-acme-4521337-alnav, db acme_17.0
odev task 4521337 saas17.2-acme                  # SaaS → branch saas17.2-acme-4521337-alnav, db acme_saas17.2
odev task 4521337 17.0 psbe-acme -m acme_sale    # SH   → branch 17.0-4521337-alnav, db acme_17.0
odev task 4521337 staging psbe-acme -V 18.0      # SH   → branch 18.0-4521337-alnav, db acme_18.0
```

| Option            | Meaning                                                                       |
|-------------------|-------------------------------------------------------------------------------|
| `-m, --module`    | Comma-separated modules to install, missing ones are scaffolded               |
| `-V, --version`   | Odoo version, when it cannot be read from the staging branch name             |
| `--suffix`        | Branch suffix, defaults to `$ODEV_TASK_SUFFIX`, then to your git `user.email` |
| `-d, --db`        | Database name, defaults to `<company>_<version>`                              |
| `--no-db`         | Only prepare the repository                                                   |
| `--remote`        | Remote to read from, defaults to `origin`                                     |

## Read-only guarantee

The plugin never pushes, commits, tags or edits remotes. Every git call goes through `common/git.py`
(`ReadOnlyGit`), which only allows an explicit list of subcommands and refuses destructive options
(`branch -D`, `stash drop`, `config` writes, global `-c` options...). The only things modified are local:
the local staging branch, the new development branch, an optional stash of uncommitted changes, and the files of
a scaffolded module. `tests/test_git.py` checks the policy and that a full run leaves the remote refs untouched.

## Installation

```bash
odev plugin --enable Kermut572/odev-plugin-task
```

For local development, link the checkout into odev's plugins directory instead:

```bash
ln -s "$PWD" ~/.config/odev/plugins/odev_plugin_task
# then add `<anything>/odev-plugin-task` to `enabled` in the [plugins] section of ~/.config/odev/odev.cfg
```

## Tests

The logic in `common/` only uses the standard library and is tested against throwaway git repositories:

```bash
~/.config/odev/venv/bin/python -m pytest
```
