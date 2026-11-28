"""Package layout, version and resource discovery."""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import zipfile
from importlib import metadata
from pathlib import Path

import pytest

import papaia_kit
from papaia_kit.cli import main
from tests.conftest import REPO_ROOT

SUBPACKAGES = (
    "catalog",
    "exchange",
    "authz",
    "audit",
    "erasure",
    "errors",
    "assertion",
    "conformance",
    "names",
    "tasks",
    "ui",
    "licenses",
    "repo",
)

TOP_LEVEL_DIRS = (
    "schemas",
    "policy",
    "py/papaia_kit",
    "js",
    "contract",
    "glossary",
    "tokens",
    "dist",
    "tools",
    "testing",
    "probe-addon",
)


def test_version_is_semver_and_matches_distribution() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", papaia_kit.__version__)
    assert metadata.version("papaia-kit") == papaia_kit.__version__


def test_typescript_package_carries_the_same_version() -> None:
    package = json.loads((REPO_ROOT / "js" / "package.json").read_text(encoding="utf-8"))
    assert package["name"] == "@papaia/kit"
    assert package["version"] == papaia_kit.__version__
    source = (REPO_ROOT / "js" / "src" / "index.ts").read_text(encoding="utf-8")
    assert f'export const KIT_VERSION = "{papaia_kit.__version__}";' in source


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports(name: str) -> None:
    module = importlib.import_module(f"papaia_kit.{name}")
    assert module.__doc__, f"papaia_kit.{name} documents its responsibility"


@pytest.mark.parametrize("name", TOP_LEVEL_DIRS)
def test_layout_directory_exists(name: str) -> None:
    assert (REPO_ROOT / name).is_dir()


def test_schema_directory_is_discoverable() -> None:
    schemas = papaia_kit.schemas_dir()
    assert schemas.is_dir()
    assert (schemas / "README.md").is_file()


def test_catalog_vectors_are_discoverable() -> None:
    vectors = papaia_kit.contract_dir() / "vectors"
    assert (vectors / "visible_modules.json").is_file()
    assert (vectors / "catalog_reader.json").is_file()
    assert (vectors / "from.json").is_file()


def test_contract_directory_is_discoverable() -> None:
    contract = papaia_kit.contract_dir()
    assert (contract / "README.md").is_file()
    assert (contract / "messages" / "codes.de.yaml").is_file()


def test_test_vectors_are_discoverable() -> None:
    assert (papaia_kit.vectors_dir() / "audit.v1.json").is_file()


def test_license_policy_is_discoverable() -> None:
    assert (papaia_kit.policy_dir() / "license-policy.toml").is_file()


def test_design_tokens_and_generated_files_are_discoverable() -> None:
    assert (papaia_kit.tokens_dir() / "papaia.tokens.json").is_file()
    assert (papaia_kit.ui_dist_dir() / "css" / "tokens.css").is_file()


def test_package_is_typed() -> None:
    assert (Path(papaia_kit.__file__).parent / "py.typed").is_file()


WHEEL_FILES = (
    "papaia_kit/_data/schemas/README.md",
    "papaia_kit/_data/schemas/platform-services.v1.schema.json",
    "papaia_kit/_data/schemas/platform-groups.v1.schema.json",
    "papaia_kit/_data/schemas/data-classes.json",
    "papaia_kit/_data/schemas/inventory.v1.schema.json",
    "papaia_kit/_data/schemas/exposes.v1.schema.json",
    "papaia_kit/_data/policy/license-policy.toml",
    "papaia_kit/_data/schemas/error.v1.schema.json",
    "papaia_kit/_data/contract/errors.yaml",
    "papaia_kit/_data/contract/messages/codes.en.yaml",
    "papaia_kit/_data/schemas/audit.v1.schema.json",
    "papaia_kit/_data/vectors/audit.v1.json",
    "papaia_kit/_data/vectors/correlation-id.json",
    "papaia_kit/_data/schemas/me-contract.v2.schema.json",
    "papaia_kit/_data/contract/me-contract.md",
    "papaia_kit/_data/vectors/me-contract.v2.json",
    "papaia_kit/_data/injection/documents.yaml",
    "papaia_kit/_data/schemas/injection-corpus.v1.schema.json",
    "papaia_kit/_data/contract/vectors/visible_modules.json",
    "papaia_kit/_data/contract/vectors/catalog_reader.json",
    "papaia_kit/_data/contract/vectors/from.json",
    "papaia_kit/_data/contract/pages.schema.json",
    "papaia_kit/_data/contract/admin-map.yaml",
    "papaia_kit/_data/contract/admin-map.schema.json",
    "papaia_kit/_data/contract/depends-on.yaml",
    "papaia_kit/_data/contract/depends-on.schema.json",
    "papaia_kit/_data/glossary/glossary.yaml",
    "papaia_kit/_data/glossary/glossary.schema.json",
    "papaia_kit/py.typed",
    "papaia_kit/_data/tokens/papaia.tokens.json",
    "papaia_kit/_data/tokens/contrast-pairs.yaml",
    "papaia_kit/_data/dist/css/tokens.css",
    "papaia_kit/_data/dist/tailwind/preset.cjs",
    "papaia_kit/_data/dist/fonts/manrope-latin-500-normal.woff2",
    "papaia_kit/_data/dist/icons/sprite.svg",
)


def test_wheel_ships_schemas_policy_and_finds_them(tmp_path: Path) -> None:
    out = tmp_path / "dist"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out), str(REPO_ROOT)],
        check=True,
        capture_output=True,
    )
    wheels = list(out.glob("papaia_kit-*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())
        missing = [name for name in WHEEL_FILES if name not in names]
        assert missing == []
        assert any(n.endswith(".dist-info/licenses/LICENSE") for n in names)
        site = tmp_path / "site"
        wheel.extractall(site)
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); import papaia_kit; "
        "print(papaia_kit.schemas_dir()); print(papaia_kit.policy_dir()); "
        "print(papaia_kit.contract_dir()); print(papaia_kit.vectors_dir()); "
        "print(papaia_kit.injection_dir()); "
        "print(papaia_kit.tokens_dir()); print(papaia_kit.ui_dist_dir()); "
        "from papaia_kit import data_classes; print(data_classes.highest().id); "
        "print(papaia_kit.glossary_dir()); "
        "from papaia_kit.ui.glossary import load_glossary; print(len(load_glossary().entries))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe, str(site)],
        check=True,
        capture_output=True,
        text=True,
    )
    (
        schemas,
        policy,
        contract,
        vectors,
        injection,
        tokens,
        ui_dist,
        highest,
        glossary,
        entries,
    ) = result.stdout.splitlines()
    assert highest == "professional_secret"
    assert Path(glossary) == site / "papaia_kit" / "_data" / "glossary"
    assert entries == "68"
    assert Path(schemas) == site / "papaia_kit" / "_data" / "schemas"
    assert Path(policy) == site / "papaia_kit" / "_data" / "policy"
    assert Path(contract) == site / "papaia_kit" / "_data" / "contract"
    assert Path(vectors) == site / "papaia_kit" / "_data" / "vectors"
    assert Path(injection) == site / "papaia_kit" / "_data" / "injection"
    assert Path(tokens) == site / "papaia_kit" / "_data" / "tokens"
    assert Path(ui_dist) == site / "papaia_kit" / "_data" / "dist"


def test_cli_reports_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert papaia_kit.__version__ in capsys.readouterr().out
