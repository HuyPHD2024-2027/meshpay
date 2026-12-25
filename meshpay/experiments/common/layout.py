"""Rootless structural checks; no Mininet or optional runtime imports."""
from __future__ import annotations

import ast
import json
from pathlib import Path

from meshpay.paths import ROOT, PACKAGE_ROOT, CONFIGS_ROOT, NATIVE_ROOT, ROUTING_ROOT

LEGACY_PACKAGES = {"dtn", "attacks", "analysis", "experiments"}
ROUTERS = ("epidemic.py", "spray_and_wait.py", "prophet.py", "rapid_deadline.py")


def _module_exists(module: str) -> bool:
    path = ROOT.joinpath(*module.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def check_layout() -> dict:
    from meshpay.__main__ import RUNNERS, ANALYZERS

    errors = []
    count = 0
    for directory in (PACKAGE_ROOT, ROOT / "tests", ROOT / "scripts"):
        for path in sorted(directory.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            count += 1
            source = path.read_text(encoding="utf-8")
            try:
                syntax = ast.parse(source, filename=str(path))
                compile(syntax, str(path), "exec")
            except SyntaxError as exc:
                errors.append(f"{path.relative_to(ROOT)}: {exc}")
                continue
            for node in ast.walk(syntax):
                modules = []
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                elif isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                for module in modules:
                    prefix = module.split(".", 1)[0]
                    if prefix in LEGACY_PACKAGES:
                        errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: old import {module}")
                    if prefix == "meshpay" and not _module_exists(module):
                        errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing {module}")
    for name in sorted(LEGACY_PACKAGES | {"native"}):
        if (ROOT / name / "__init__.py").exists():
            errors.append(f"obsolete package remains: {name}")
    for module in (*RUNNERS.values(), *ANALYZERS.values()):
        if not _module_exists(module):
            errors.append(f"missing CLI target: {module}")
    for name in ROUTERS:
        if not (ROUTING_ROOT / name).is_file():
            errors.append(f"missing router: {name}")
    for name in ("contention_v2.h", "wmediumd_radio_v2.inc", "patches/wmediumd_wifi6_ax5.patch"):
        if not (NATIVE_ROOT / name).is_file():
            errors.append(f"missing native source: {name}")
    catalog = CONFIGS_ROOT / "studies"
    if not catalog.is_dir():
        errors.append("missing study catalog")
    else:
        for path in sorted(catalog.glob("*.json")):
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                errors.append(f"{path.relative_to(ROOT)}: {exc}")
    if errors:
        raise ValueError("Layout validation failed:\n" + "\n".join(errors))
    return {"status": "PASS", "python_files": count,
            "runner_count": len(RUNNERS), "analyzer_count": len(ANALYZERS),
            "scope": "syntax, absolute internal imports, CLI targets, configs and native paths"}


if __name__ == "__main__":
    print(json.dumps(check_layout(), indent=2))
