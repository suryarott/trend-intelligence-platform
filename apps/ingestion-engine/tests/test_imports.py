"""Every `import app.x` / `from app.x import y` in app/ points at a file
that exists, including imports inside functions, which importing the
modules would not catch. Added after deleting a connector left a
function-level import of it behind in a collector that still runs."""

import ast
from pathlib import Path

import app

ROOT = Path(app.__file__).parent


def _exists(dotted: str) -> bool:
    path = ROOT.parent.joinpath(*dotted.split("."))
    return path.with_suffix(".py").exists() or (path / "__init__.py").exists()


def test_every_app_import_resolves():
    missing = []
    for py in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == "app":
                targets = [node.module]
            elif isinstance(node, ast.Import):
                targets = [a.name for a in node.names if a.name.split(".")[0] == "app"]
            else:
                continue
            missing += [f"{py.relative_to(ROOT.parent)}:{node.lineno} -> {t}" for t in targets if not _exists(t)]
    assert not missing, missing


def test_third_party_imports_are_in_requirements():
    """Every package the code imports is listed in requirements.txt.
    google_trends.py imported pytrends from inside a function, and it was
    never added here when the connector moved, so enabling it would have
    crashed on every run."""
    import re
    import sys

    listed = {
        re.split(r"[<>=!~\[ ;#]", line.strip(), maxsplit=1)[0].lower().replace("-", "_")
        for line in (ROOT.parent / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith(("#", "-"))
    }
    alias = {"dotenv": "python_dotenv"}  # import name -> distribution name
    missing = set()
    for py in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                tops = [node.module.split(".")[0]]
            elif isinstance(node, ast.Import):
                tops = [a.name.split(".")[0] for a in node.names]
            else:
                continue
            missing |= {f"{t} ({py.name})" for t in tops if t != "app" and t not in sys.stdlib_module_names and alias.get(t, t).lower() not in listed}
    assert not missing, sorted(missing)
