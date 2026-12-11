import ast

import pytest
from common.scaffold import find_module_templates, find_modules, write_minimal_module


def test_find_modules(tmp_path):
    for name in ("acme_sale", "acme_stock"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__manifest__.py").write_text("{}")
    (tmp_path / "not_a_module").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "__manifest__.py").write_text("{}")

    assert find_modules(tmp_path) == ["acme_sale", "acme_stock"]


def test_find_module_templates(tmp_path):
    (tmp_path / "copier.yml").write_text("")  # pre-commit template at the root, not a module template
    (tmp_path / "templates" / "module").mkdir(parents=True)
    (tmp_path / "templates" / "module" / "copier.yml").write_text("")
    (tmp_path / "templates" / "other").mkdir()
    (tmp_path / "templates" / "other" / "copier.yaml").write_text("")

    assert find_module_templates(tmp_path) == [tmp_path / "templates" / "module"]


def test_write_minimal_module(tmp_path):
    module = write_minimal_module(tmp_path, "acme_sale", "17.0.1.0.0")
    manifest = ast.literal_eval((module / "__manifest__.py").read_text())

    assert manifest["name"] == "Acme Sale"
    assert manifest["version"] == "17.0.1.0.0"
    assert manifest["depends"] == ["base"]
    assert (module / "models" / "__init__.py").is_file()

    with pytest.raises(FileExistsError):
        write_minimal_module(tmp_path, "acme_sale", "17.0.1.0.0")
