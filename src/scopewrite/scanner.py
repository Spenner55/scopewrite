"""Repo scanner: detect stack, languages, frameworks, and infer validation commands."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

STATE_DIR = ".scopewrite"
SCAN_RESULT_FILE = "scan-result.yml"


@dataclass
class ScanResult:
    root: Path
    git_root: Optional[Path]
    languages: list[str] = field(default_factory=list)
    frameworks: list[str] = field(default_factory=list)
    package_manager: Optional[str] = None
    validation_commands: list[str] = field(default_factory=list)
    stack_guess: Optional[str] = None
    detected_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "git_root": str(self.git_root) if self.git_root else None,
            "languages": self.languages,
            "frameworks": self.frameworks,
            "package_manager": self.package_manager,
            "validation_commands": self.validation_commands,
            "stack_guess": self.stack_guess,
            "detected_files": self.detected_files,
        }


def scan_repo(root: Path) -> ScanResult:
    """Scan a repo directory and return detected stack info and validation commands."""
    result = ScanResult(root=root, git_root=_find_git_root(root))

    _scan_node(root, result)
    _scan_python(root, result)
    _scan_rust(root, result)
    _scan_go(root, result)
    _scan_makefile(root, result)

    result.validation_commands = _dedupe(result.validation_commands)
    result.stack_guess = _guess_stack(result)

    return result


def save_scan_result(root: Path, result: ScanResult) -> Path:
    """Write scan result to .scopewrite/scan-result.yml."""
    out = root / STATE_DIR / SCAN_RESULT_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        yaml.dump(result.to_dict(), f, default_flow_style=False)
    return out


def load_scan_result(root: Path) -> Optional[ScanResult]:
    """Load a previously saved scan result, or None if it doesn't exist."""
    path = root / STATE_DIR / SCAN_RESULT_FILE
    if not path.exists():
        return None
    with path.open() as f:
        raw = yaml.safe_load(f) or {}
    return ScanResult(
        root=root,
        git_root=Path(raw["git_root"]) if raw.get("git_root") else None,
        languages=raw.get("languages", []),
        frameworks=raw.get("frameworks", []),
        package_manager=raw.get("package_manager"),
        validation_commands=raw.get("validation_commands", []),
        stack_guess=raw.get("stack_guess"),
        detected_files=raw.get("detected_files", []),
    )


# ---------------------------------------------------------------------------
# Internal detectors
# ---------------------------------------------------------------------------

def _find_git_root(start: Path) -> Optional[Path]:
    current = start.resolve()
    while True:
        if (current / ".git").exists():
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _scan_node(root: Path, result: ScanResult) -> None:
    pkg_path = root / "package.json"
    if not pkg_path.exists():
        return

    result.detected_files.append("package.json")
    if "TypeScript" not in result.languages:
        result.languages.append("JavaScript")

    try:
        pkg = json.loads(pkg_path.read_text())
    except (json.JSONDecodeError, OSError):
        return

    # Detect package manager from lockfile
    if (root / "pnpm-lock.yaml").exists():
        result.package_manager = "pnpm"
        pm = "pnpm"
        result.detected_files.append("pnpm-lock.yaml")
    elif (root / "yarn.lock").exists():
        result.package_manager = "yarn"
        pm = "yarn"
        result.detected_files.append("yarn.lock")
    else:
        if result.package_manager is None:
            result.package_manager = "npm"
        pm = result.package_manager

    # Detect TypeScript
    dev_deps = pkg.get("devDependencies", {})
    deps = pkg.get("dependencies", {})
    all_deps = {**deps, **dev_deps}

    if "typescript" in all_deps or (root / "tsconfig.json").exists():
        if "JavaScript" in result.languages:
            result.languages.remove("JavaScript")
        if "TypeScript" not in result.languages:
            result.languages.append("TypeScript")
        if (root / "tsconfig.json").exists():
            result.detected_files.append("tsconfig.json")

    # Detect frameworks
    _detect_node_frameworks(all_deps, result)

    # Infer validation commands from scripts
    scripts = pkg.get("scripts", {})
    _add_node_validation_cmds(scripts, pm, result)


def _detect_node_frameworks(all_deps: dict, result: ScanResult) -> None:
    framework_map = {
        "react": "React",
        "next": "Next.js",
        "vue": "Vue",
        "nuxt": "Nuxt",
        "svelte": "@sveltejs/kit",
        "express": "Express",
        "fastify": "Fastify",
        "koa": "Koa",
        "hapi": "@hapi/hapi",
        "nestjs": "@nestjs/core",
        "prisma": "Prisma",
        "drizzle-orm": "Drizzle",
        "vite": "Vite",
    }
    dep_to_framework = {
        "react": "React",
        "next": "Next.js",
        "vue": "Vue",
        "nuxt": "Nuxt",
        "svelte": "Svelte",
        "express": "Express",
        "fastify": "Fastify",
        "koa": "Koa",
        "@hapi/hapi": "Hapi",
        "@nestjs/core": "NestJS",
        "@prisma/client": "Prisma",
        "drizzle-orm": "Drizzle",
        "vite": "Vite",
    }
    for dep, framework in dep_to_framework.items():
        if dep in all_deps and framework not in result.frameworks:
            result.frameworks.append(framework)


def _add_node_validation_cmds(scripts: dict, pm: str, result: ScanResult) -> None:
    run = f"{pm} run" if pm != "npm" else "npm run"
    test_cmd = "npm test" if pm == "npm" else f"{pm} test"

    priority_scripts = ["lint", "typecheck", "type-check", "test", "build"]
    for script in priority_scripts:
        if script in scripts:
            if script == "test":
                result.validation_commands.append(test_cmd)
            elif script == "type-check":
                result.validation_commands.append(f"{run} type-check")
            else:
                result.validation_commands.append(f"{run} {script}")


def _scan_python(root: Path, result: ScanResult) -> None:
    has_pyproject = (root / "pyproject.toml").exists()
    has_setup_py = (root / "setup.py").exists()
    has_requirements = (root / "requirements.txt").exists()
    has_uv_lock = (root / "uv.lock").exists()

    if not (has_pyproject or has_setup_py or has_requirements):
        return

    if "Python" not in result.languages:
        result.languages.append("Python")

    if has_uv_lock:
        result.package_manager = "uv"
        result.detected_files.append("uv.lock")
    elif has_pyproject and result.package_manager is None:
        result.package_manager = "pip"

    if has_requirements:
        result.detected_files.append("requirements.txt")
    if has_setup_py:
        result.detected_files.append("setup.py")

    if has_pyproject:
        result.detected_files.append("pyproject.toml")
        _parse_pyproject(root, result)
    else:
        _add_python_defaults(result)


def _parse_pyproject(root: Path, result: ScanResult) -> None:
    try:
        with (root / "pyproject.toml").open("rb") as f:
            data = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError):
        _add_python_defaults(result)
        return

    tool = data.get("tool", {})
    has_uv_lock = (root / "uv.lock").exists()
    runner = "uv run " if has_uv_lock else ""

    if "pytest" in tool or _has_dep(data, "pytest"):
        result.validation_commands.append(f"{runner}pytest")
        if "Django" in result.frameworks:
            pass  # prefer manage.py test
    if "ruff" in tool:
        result.validation_commands.append(f"{runner}ruff check .")
    if "mypy" in tool or _has_dep(data, "mypy"):
        result.validation_commands.append(f"{runner}mypy .")

    # Detect Django
    if _has_dep(data, "django") or _has_dep(data, "Django"):
        if "Django" not in result.frameworks:
            result.frameworks.append("Django")
        result.validation_commands.append("python manage.py check")

    if not result.validation_commands:
        _add_python_defaults(result)


def _has_dep(data: dict, name: str) -> bool:
    deps = data.get("project", {}).get("dependencies", [])
    if isinstance(deps, list):
        return any(name.lower() in d.lower() for d in deps)
    optional = data.get("project", {}).get("optional-dependencies", {})
    for group in optional.values():
        if isinstance(group, list) and any(name.lower() in d.lower() for d in group):
            return True
    return False


def _add_python_defaults(result: ScanResult) -> None:
    if not result.validation_commands:
        result.validation_commands.append("pytest")


def _scan_rust(root: Path, result: ScanResult) -> None:
    if not (root / "Cargo.toml").exists():
        return
    result.detected_files.append("Cargo.toml")
    if "Rust" not in result.languages:
        result.languages.append("Rust")
    result.package_manager = result.package_manager or "cargo"
    result.validation_commands.extend(["cargo clippy", "cargo test"])


def _scan_go(root: Path, result: ScanResult) -> None:
    if not (root / "go.mod").exists():
        return
    result.detected_files.append("go.mod")
    if "Go" not in result.languages:
        result.languages.append("Go")
    result.package_manager = result.package_manager or "go"
    result.validation_commands.extend(["go vet ./...", "go test ./..."])


def _scan_makefile(root: Path, result: ScanResult) -> None:
    makefile = root / "Makefile"
    if not makefile.exists():
        return
    result.detected_files.append("Makefile")
    try:
        content = makefile.read_text()
    except OSError:
        return
    for target in ("test", "lint", "check"):
        if f"\n{target}:" in content or content.startswith(f"{target}:"):
            cmd = f"make {target}"
            if cmd not in result.validation_commands:
                result.validation_commands.append(cmd)


def _guess_stack(result: ScanResult) -> Optional[str]:
    frameworks = set(result.frameworks)
    languages = set(result.languages)

    if "React" in frameworks and "Express" in frameworks and "Prisma" in frameworks:
        return "react-express-postgres"
    if "React" in frameworks and "Express" in frameworks:
        return "react-express-postgres"
    if "Django" in frameworks:
        return "django-postgres"
    if "React" in frameworks and "Next.js" in frameworks:
        return "react-express-postgres"
    if "TypeScript" in languages and "React" in frameworks:
        return "react-express-postgres"
    if "Python" in languages and "Django" not in frameworks:
        return None
    return None


def _dedupe(lst: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in lst:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
