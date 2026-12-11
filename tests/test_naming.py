import pytest
from common import naming


@pytest.mark.parametrize(
    ("branch", "version"),
    [
        ("17.0", "17.0"),
        ("17.0-acme", "17.0"),
        ("18.0-acme-corp", "18.0"),
        ("saas17.2-acme", "saas-17.2"),
        ("saas-17.2-acme", "saas-17.2"),
        ("acme-17.0", None),
        ("main", None),
        ("17.0acme", None),
    ],
)
def test_version_from_branch(branch, version):
    assert naming.version_from_branch(branch) == version


def test_manifest_version():
    assert naming.manifest_version("17.0") == "17.0.1.0.0"
    assert naming.manifest_version("saas-17.2") == "17.2.1.0.0"


@pytest.mark.parametrize(
    ("repository", "staging", "version", "saas", "company", "branch", "database"),
    [
        # SaaS: everything comes from the staging branch
        ("odoo-ps/psbe-custom", "17.0-acme", "17.0", True, "acme", "17.0-acme-4521337-jdoe", "acme_17.0"),
        ("odoo-ps/psbe-custom", "saas17.2-acme", "saas-17.2", True, "acme", "saas17.2-acme-4521337-jdoe",
         "acme_saas17.2"),
        ("git@github.com:odoo-ps/psbe_custom.git", "18.0-big-corp", "18.0", True, "big-corp",
         "18.0-big-corp-4521337-jdoe", "big-corp_18.0"),
        # SH: company from the repository, version from the staging branch or the version given
        ("odoo-ps/psbe-acme", "17.0", "17.0", False, "acme", "17.0-4521337-jdoe", "acme_17.0"),
        ("odoo-ps/psbe-acme", "17.0-staging", "17.0", False, "acme", "17.0-4521337-jdoe", "acme_17.0"),
        ("odoo-ps/psfr-acme-group", "staging", "18.0", False, "acme-group", "18.0-4521337-jdoe", "acme-group_18.0"),
        ("https://github.com/odoo-ps/psbe-acme.git", "16.0", "16.0", False, "acme", "16.0-4521337-jdoe",
         "acme_16.0"),
        ("someone/odd-name", "17.0", "17.0", False, "odd-name", "17.0-4521337-jdoe", "odd-name_17.0"),
    ],
)
def test_task_names(repository, staging, version, saas, company, branch, database):
    names = naming.task_names(repository, staging, "4521337", "jdoe", version)
    assert names == naming.TaskNames(saas=saas, company=company, dev_branch=branch, database=database)


@pytest.mark.parametrize("staging", ["acme", "17.0", "acme-17.0"])
def test_task_names_rejects_bad_saas_staging(staging):
    with pytest.raises(ValueError, match="<version>-<company>"):
        naming.task_names("odoo-ps/psbe-custom", staging, "4521337", "jdoe", "17.0")


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        (None, naming.SAAS_REPOSITORY),
        ("", naming.SAAS_REPOSITORY),
        ("psbe-acme", "odoo-ps/psbe-acme"),
        ("other-org/psbe-acme", "other-org/psbe-acme"),
        ("git@github.com:odoo-ps/psbe-acme.git", "git@github.com:odoo-ps/psbe-acme.git"),
        ("https://github.com/odoo-ps/psbe-acme", "https://github.com/odoo-ps/psbe-acme"),
    ],
)
def test_normalize_repository(argument, expected):
    assert naming.normalize_repository(argument) == expected


def test_suffix_and_validation():
    assert naming.suffix_from_email("JDoe@odoo.com") == "jdoe"
    assert naming.suffix_from_email("j.doe@odoo.com") == "jdoe"
    assert naming.suffix_from_email("") is None
    assert naming.is_valid_task_id("4521337")
    assert not naming.is_valid_task_id("T4521337")
    assert naming.is_valid_module_name("acme_sale")
    assert not naming.is_valid_module_name("Acme-Sale")
