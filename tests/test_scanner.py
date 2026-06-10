"""Tests for src/scopewrite/scanner.py."""

from __future__ import annotations

import json
from pathlib import Path


from scopewrite.scanner import (
    ScanResult,
    load_scan_result,
    save_scan_result,
    scan_repo,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data))


# ---------------------------------------------------------------------------
# Git root detection
# ---------------------------------------------------------------------------

def test_git_root_found(tmp_path):
    (tmp_path / ".git").mkdir()
    result = scan_repo(tmp_path)
    assert result.git_root == tmp_path


def test_git_root_in_parent(tmp_path):
    (tmp_path / ".git").mkdir()
    nested = tmp_path / "sub" / "dir"
    nested.mkdir(parents=True)
    result = scan_repo(nested)
    assert result.git_root == tmp_path


def test_git_root_none(tmp_path, monkeypatch):
    # Isolate from any ambient .git in ancestor dirs (e.g. a stray /tmp/.git on
    # dev machines), which would otherwise make the upward walk succeed.
    real_exists = Path.exists

    def fake_exists(self):
        if self.name == ".git" and not str(self).startswith(str(tmp_path)):
            return False
        return real_exists(self)

    monkeypatch.setattr(Path, "exists", fake_exists)
    result = scan_repo(tmp_path)
    assert result.git_root is None


# ---------------------------------------------------------------------------
# Node / package.json detection
# ---------------------------------------------------------------------------

def test_node_basic_npm(tmp_path):
    _write_json(tmp_path / "package.json", {
        "scripts": {"test": "jest", "lint": "eslint src"},
    })
    result = scan_repo(tmp_path)
    assert "package.json" in result.detected_files
    assert result.package_manager == "npm"
    assert "npm run lint" in result.validation_commands
    assert "npm test" in result.validation_commands


def test_node_pnpm_lockfile(tmp_path):
    _write_json(tmp_path / "package.json", {"scripts": {"test": "vitest"}})
    (tmp_path / "pnpm-lock.yaml").write_text("")
    result = scan_repo(tmp_path)
    assert result.package_manager == "pnpm"
    assert "pnpm test" in result.validation_commands


def test_node_yarn_lockfile(tmp_path):
    _write_json(tmp_path / "package.json", {"scripts": {"lint": "eslint ."}})
    (tmp_path / "yarn.lock").write_text("")
    result = scan_repo(tmp_path)
    assert result.package_manager == "yarn"
    assert "yarn run lint" in result.validation_commands


def test_node_typescript_devdep(tmp_path):
    _write_json(tmp_path / "package.json", {
        "devDependencies": {"typescript": "^5.0.0"},
        "scripts": {},
    })
    result = scan_repo(tmp_path)
    assert "TypeScript" in result.languages
    assert "JavaScript" not in result.languages


def test_node_typescript_tsconfig(tmp_path):
    _write_json(tmp_path / "package.json", {"scripts": {}})
    (tmp_path / "tsconfig.json").write_text("{}")
    result = scan_repo(tmp_path)
    assert "TypeScript" in result.languages


def test_node_typecheck_script(tmp_path):
    _write_json(tmp_path / "package.json", {
        "scripts": {"typecheck": "tsc --noEmit"},
    })
    result = scan_repo(tmp_path)
    assert "npm run typecheck" in result.validation_commands


def test_node_type_check_hyphen_script(tmp_path):
    _write_json(tmp_path / "package.json", {
        "scripts": {"type-check": "tsc --noEmit"},
    })
    result = scan_repo(tmp_path)
    assert "npm run type-check" in result.validation_commands


def test_node_framework_detection(tmp_path):
    _write_json(tmp_path / "package.json", {
        "dependencies": {
            "react": "^18.0.0",
            "express": "^4.0.0",
            "@prisma/client": "^5.0.0",
        },
        "scripts": {},
    })
    result = scan_repo(tmp_path)
    assert "React" in result.frameworks
    assert "Express" in result.frameworks
    assert "Prisma" in result.frameworks


def test_no_duplicate_validation_commands(tmp_path):
    _write_json(tmp_path / "package.json", {
        "scripts": {"test": "jest", "lint": "eslint ."},
    })
    result = scan_repo(tmp_path)
    assert result.validation_commands.count("npm test") == 1
    assert result.validation_commands.count("npm run lint") == 1


# ---------------------------------------------------------------------------
# Python detection
# ---------------------------------------------------------------------------

def test_python_requirements_txt(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask\nrequests\n")
    result = scan_repo(tmp_path)
    assert "Python" in result.languages
    assert "requirements.txt" in result.detected_files
    assert "pytest" in result.validation_commands


def test_python_pyproject_pytest(tmp_path):
    _write(tmp_path / "pyproject.toml", """\
[project]
name = "myapp"
dependencies = ["pytest>=7"]

[tool.pytest.ini_options]
testpaths = ["tests"]
""")
    result = scan_repo(tmp_path)
    assert "Python" in result.languages
    assert "pytest" in result.validation_commands


def test_python_pyproject_ruff(tmp_path):
    _write(tmp_path / "pyproject.toml", """\
[project]
name = "myapp"

[tool.ruff]
line-length = 120
""")
    result = scan_repo(tmp_path)
    assert "ruff check ." in result.validation_commands


def test_python_pyproject_mypy(tmp_path):
    _write(tmp_path / "pyproject.toml", """\
[project]
name = "myapp"
dependencies = ["mypy"]

[tool.mypy]
strict = true
""")
    result = scan_repo(tmp_path)
    assert "mypy ." in result.validation_commands


def test_python_uv_lock_runner_prefix(tmp_path):
    _write(tmp_path / "pyproject.toml", """\
[project]
name = "myapp"
dependencies = ["pytest"]

[tool.pytest.ini_options]
""")
    (tmp_path / "uv.lock").write_text("")
    result = scan_repo(tmp_path)
    assert result.package_manager == "uv"
    assert "uv run pytest" in result.validation_commands


def test_python_django_detected(tmp_path):
    _write(tmp_path / "pyproject.toml", """\
[project]
name = "myapp"
dependencies = ["Django>=4"]
""")
    result = scan_repo(tmp_path)
    assert "Django" in result.frameworks
    assert "python manage.py check" in result.validation_commands


# ---------------------------------------------------------------------------
# Rust detection
# ---------------------------------------------------------------------------

def test_rust_cargo(tmp_path):
    _write(tmp_path / "Cargo.toml", '[package]\nname = "hello"\nversion = "0.1.0"\n')
    result = scan_repo(tmp_path)
    assert "Rust" in result.languages
    assert "cargo clippy" in result.validation_commands
    assert "cargo test" in result.validation_commands


# ---------------------------------------------------------------------------
# Go detection
# ---------------------------------------------------------------------------

def test_go_mod(tmp_path):
    _write(tmp_path / "go.mod", "module example.com/myapp\n\ngo 1.21\n")
    result = scan_repo(tmp_path)
    assert "Go" in result.languages
    assert "go vet ./..." in result.validation_commands
    assert "go test ./..." in result.validation_commands


# ---------------------------------------------------------------------------
# Makefile detection
# ---------------------------------------------------------------------------

def test_makefile_test_target(tmp_path):
    _write(tmp_path / "Makefile", ".PHONY: test\ntest:\n\tpytest\n")
    result = scan_repo(tmp_path)
    assert "make test" in result.validation_commands


def test_makefile_lint_target(tmp_path):
    _write(tmp_path / "Makefile", ".PHONY: lint\nlint:\n\truff check .\n")
    result = scan_repo(tmp_path)
    assert "make lint" in result.validation_commands


# ---------------------------------------------------------------------------
# Stack guess
# ---------------------------------------------------------------------------

def test_stack_guess_react_express_prisma(tmp_path):
    _write_json(tmp_path / "package.json", {
        "dependencies": {
            "react": "^18",
            "express": "^4",
            "@prisma/client": "^5",
        },
        "scripts": {},
    })
    result = scan_repo(tmp_path)
    assert result.stack_guess == "react-express-postgres"


def test_stack_guess_django(tmp_path):
    _write(tmp_path / "pyproject.toml", """\
[project]
name = "myapp"
dependencies = ["Django>=4"]
""")
    result = scan_repo(tmp_path)
    assert result.stack_guess == "django-postgres"


def test_stack_guess_none_for_unknown(tmp_path):
    _write(tmp_path / "Cargo.toml", '[package]\nname = "hello"\n')
    result = scan_repo(tmp_path)
    assert result.stack_guess is None


# ---------------------------------------------------------------------------
# Save / load round-trip
# ---------------------------------------------------------------------------

def test_save_and_load_roundtrip(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    result = ScanResult(
        root=tmp_path,
        git_root=tmp_path,
        languages=["TypeScript"],
        frameworks=["React", "Express"],
        package_manager="npm",
        validation_commands=["npm run lint", "npm test"],
        stack_guess="react-express-postgres",
        detected_files=["package.json", "tsconfig.json"],
    )
    out = save_scan_result(tmp_path, result)
    assert out.exists()

    loaded = load_scan_result(tmp_path)
    assert loaded is not None
    assert loaded.languages == ["TypeScript"]
    assert loaded.frameworks == ["React", "Express"]
    assert loaded.package_manager == "npm"
    assert loaded.validation_commands == ["npm run lint", "npm test"]
    assert loaded.stack_guess == "react-express-postgres"
    assert loaded.detected_files == ["package.json", "tsconfig.json"]


def test_load_scan_result_missing(tmp_path):
    assert load_scan_result(tmp_path) is None


def test_empty_repo(tmp_path):
    result = scan_repo(tmp_path)
    assert result.languages == []
    assert result.frameworks == []
    assert result.validation_commands == []
    assert result.stack_guess is None
