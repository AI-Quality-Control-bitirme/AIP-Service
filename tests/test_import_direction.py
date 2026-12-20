"""app/llm and app/tools must stay independent of each other and of app/agents, so the
agent layer is the only place that joins them."""

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "app"


def imported_modules(directory: Path) -> set[str]:
    modules: set[str] = set()
    for path in directory.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)
                modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def imports_package(directory: Path, package: str) -> bool:
    return any(m == package or m.startswith(package + ".") for m in imported_modules(directory))


def test_llm_and_tools_do_not_import_each_other_or_agents():
    assert not imports_package(APP_DIR / "llm", "app.tools")
    assert not imports_package(APP_DIR / "llm", "app.agents")
    assert not imports_package(APP_DIR / "tools", "app.llm")
    assert not imports_package(APP_DIR / "tools", "app.agents")


def test_agents_import_tools_not_vacuous():
    assert imports_package(APP_DIR / "agents", "app.tools")


def test_agents_do_not_import_companies_or_evaluation():
    assert not imports_package(APP_DIR / "agents", "app.companies")
    assert not imports_package(APP_DIR / "agents", "app.evaluation")
