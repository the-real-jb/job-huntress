"""Structural enforcement of the pure/impure layer boundary.

`app/parsing` and `app/scoring` must stay pure: text in, Pydantic out, no
I/O, no network, no LLM, no database. Rather than trust that discipline
holds by convention, this test AST-parses every module in those packages
and asserts none of them import from an I/O layer.

Paths are anchored to the repository root derived from `__file__` rather
than built from bare relative strings (e.g. `Path("app/parsing")`). A
relative path silently resolves to an empty, nonexistent directory --
and therefore an empty, vacuously-passing loop -- if pytest is ever
invoked from a working directory other than the repo root. Anchoring to
`__file__`, and asserting each package directory exists and contains at
least one module, makes the test fail loudly instead of quietly testing
nothing.
"""

import ast
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
PURE_PACKAGES = ["app/parsing", "app/scoring"]
FORBIDDEN = (
    "app.console",
    "app.ingest",
    "app.llm",
    "app.services",
    "app.sources",
    "app.tracker",
    "rich",
    "sqlalchemy",
    "sqlmodel",
    "typer",
)


@pytest.mark.parametrize("package", PURE_PACKAGES)
def test_pure_layers_do_not_import_io_layers(package):
    package_dir = _REPO_ROOT / package
    assert package_dir.is_dir(), f"{package_dir} does not exist -- check PURE_PACKAGES/repo root"

    modules = list(package_dir.rglob("*.py"))
    assert modules, f"{package_dir} contains no Python modules -- test would pass vacuously"

    for path in modules:
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(FORBIDDEN), f"{path} imports {node.module}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(FORBIDDEN), f"{path} imports {alias.name}"
