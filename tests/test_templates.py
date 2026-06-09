"""Tests for template rendering (binary safety and placeholder safety)."""

from __future__ import annotations

import pytest

from scopewrite.templates import _is_binary, _substitute, render_template


# --- _is_binary ---

def test_is_binary_detects_null_bytes():
    assert _is_binary(b"\x00\x01\x02") is True


def test_is_binary_returns_false_for_plain_text():
    assert _is_binary(b"Hello, world!\n") is False


def test_is_binary_returns_false_for_utf8():
    assert _is_binary("Hello ☃".encode("utf-8")) is False


# --- _substitute ---

def test_substitute_replaces_known_placeholder():
    assert _substitute("Hello {{APP_NAME}}!", {"APP_NAME": "MyApp"}) == "Hello MyApp!"


def test_substitute_leaves_unknown_uppercase_placeholder():
    result = _substitute("{{UNKNOWN}}", {})
    assert result == "{{UNKNOWN}}"


def test_substitute_leaves_jsx_style_objects():
    jsx = "style={{ fontSize: '1rem', color: '#333' }}"
    assert _substitute(jsx, {"APP_NAME": "x"}) == jsx


def test_substitute_multiple_placeholders():
    result = _substitute("{{APP_TITLE}} - {{STACK_NAME}}", {"APP_TITLE": "My App", "STACK_NAME": "React"})
    assert result == "My App - React"


# --- render_template ---

def test_render_template_copies_binary_file(tmp_path):
    src = tmp_path / "tmpl" / "files"
    src.mkdir(parents=True)
    binary_data = b"\x89PNG\r\n\x1a\n\x00\x00\x00"  # PNG-like header with null bytes
    (src / "logo.png").write_bytes(binary_data)

    dest = tmp_path / "out"
    dest.mkdir()

    from unittest.mock import patch
    with patch("scopewrite.templates.template_files_dir", return_value=src):
        render_template("react-express-postgres", {}, dest)

    assert (dest / "logo.png").read_bytes() == binary_data


def test_render_template_fails_on_unresolved_placeholder(tmp_path):
    src = tmp_path / "tmpl" / "files"
    src.mkdir(parents=True)
    (src / "README.md").write_text("# {{APP_NAME}} - {{UNKNOWN_KEY}}", encoding="utf-8")

    dest = tmp_path / "out"
    dest.mkdir()

    from unittest.mock import patch
    with patch("scopewrite.templates.template_files_dir", return_value=src):
        with pytest.raises(ValueError, match="Unresolved placeholders"):
            render_template("react-express-postgres", {"APP_NAME": "Foo"}, dest)


def test_render_template_succeeds_with_all_placeholders_resolved(tmp_path):
    src = tmp_path / "tmpl" / "files"
    src.mkdir(parents=True)
    (src / "README.md").write_text("# {{APP_NAME}}", encoding="utf-8")

    dest = tmp_path / "out"
    dest.mkdir()

    from unittest.mock import patch
    with patch("scopewrite.templates.template_files_dir", return_value=src):
        render_template("react-express-postgres", {"APP_NAME": "Foo"}, dest)

    assert (dest / "README.md").read_text() == "# Foo"


def test_render_template_jsx_style_not_flagged(tmp_path):
    src = tmp_path / "tmpl" / "files"
    src.mkdir(parents=True)
    (src / "App.tsx").write_text(
        "const s = {{ fontSize: '1rem' }}; // {{APP_NAME}}", encoding="utf-8"
    )

    dest = tmp_path / "out"
    dest.mkdir()

    from unittest.mock import patch
    with patch("scopewrite.templates.template_files_dir", return_value=src):
        render_template("react-express-postgres", {"APP_NAME": "Foo"}, dest)

    content = (dest / "App.tsx").read_text()
    assert "Foo" in content
    assert "{{ fontSize" in content


def test_render_template_real_preset_passes(tmp_path):
    """Existing react-express-postgres template renders without unresolved placeholders."""
    context = {
        "APP_NAME": "test-app",
        "APP_TITLE": "Test App",
        "APP_IDEA": "A test idea",
        "STACK_NAME": "React + Express + PostgreSQL",
    }
    render_template("react-express-postgres", context, tmp_path)
    assert (tmp_path / "README.md").exists()
