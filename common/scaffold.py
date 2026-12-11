"""Find modules in a repository, find a module template in the PS tech tools, or write a minimal module.

This module only depends on the standard library so it can be tested without odev.
"""

from pathlib import Path


TECH_TOOLS_REPOSITORY = "odoo-ps/psbe-ps-tech-tools"
"""Repository that may hold the PS module template (a Copier template)."""

COPIER_FILES = ("copier.yml", "copier.yaml")
TEMPLATE_KEYWORDS = ("module", "scaffold", "addon")
"""A Copier template is considered a module template if its path contains one of these words.
The root of the tech tools repository is a Copier template for pre-commit configuration, which is excluded.
"""


def find_modules(repository: Path) -> list[str]:
    """Technical names of the modules at the root of a repository (folders containing a manifest)."""
    return sorted(
        path.parent.name
        for path in repository.glob("*/__manifest__.py")
        if not path.parent.name.startswith(".")
    )


def find_module_templates(tools: Path) -> list[Path]:
    """Copier templates in the tech tools repository that look like module templates."""
    templates: list[Path] = []

    for name in COPIER_FILES:
        for config in tools.rglob(name):
            relative = config.parent.relative_to(tools)

            if any(part.startswith(".") for part in relative.parts):
                continue

            if any(keyword in relative.as_posix().lower() for keyword in TEMPLATE_KEYWORDS):
                templates.append(config.parent)

    return sorted(set(templates))


MANIFEST_TEMPLATE = '''{{
    "name": "{title}",
    "version": "{version}",
    "summary": "",
    "author": "Odoo PS",
    "website": "https://www.odoo.com",
    "license": "OPL-1",
    "category": "Customizations",
    "depends": ["base"],
    "data": [],
    "installable": True,
}}
'''


def write_minimal_module(repository: Path, name: str, version: str) -> Path:
    """Write the smallest installable module: manifest, `__init__.py` and an empty `models` package.

    :param repository: Repository root, the module is created directly under it.
    :param name: Technical name of the module.
    :param version: Version to write in the manifest, e.g. `17.0.1.0.0`.
    :return: Path to the new module.
    """
    module = repository / name

    if module.exists():
        raise FileExistsError(f"{module} already exists")

    (module / "models").mkdir(parents=True)
    (module / "__init__.py").write_text("from . import models\n")
    (module / "models" / "__init__.py").write_text("")
    (module / "__manifest__.py").write_text(
        MANIFEST_TEMPLATE.format(title=name.replace("_", " ").title(), version=version)
    )
    return module
