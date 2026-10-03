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
