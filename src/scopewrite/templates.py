"""Template resolution and file-copy engine for stack presets."""

from __future__ import annotations

import re
from pathlib import Path

TEMPLATE_ROOT = Path(__file__).parent / "templates"

# Supported preset ids → subdirectory name
_TEMPLATE_DIRS: dict[str, str] = {
    "react-express-postgres": "react_express_postgres",
    "django-postgres": "django_postgres",
}


def available_template_ids() -> list[str]:
    return [
        tid
        for tid, dirname in _TEMPLATE_DIRS.items()
        if (TEMPLATE_ROOT / dirname).is_dir()
    ]


def template_files_dir(preset_id: str) -> Path:
    dirname = _TEMPLATE_DIRS.get(preset_id)
    if not dirname:
        raise ValueError(f"Unknown preset id: {preset_id!r}")
    path = TEMPLATE_ROOT / dirname / "files"
    if not path.is_dir():
        raise FileNotFoundError(f"Template files not found: {path}")
    return path


def _is_binary(data: bytes) -> bool:
    return b"\x00" in data


def _substitute(text: str, context: dict[str, str]) -> str:
    """Replace {{KEY}} placeholders with context values."""
    def replace(m: re.Match) -> str:  # type: ignore[type-arg]
        key = m.group(1).strip()
        return context.get(key, str(m.group(0)))
    return re.sub(r"\{\{([A-Z][A-Z0-9_]*)\}\}", replace, text)


def render_template(preset_id: str, context: dict[str, str], target: Path) -> None:
    """Copy all template files into target, substituting {{KEY}} variables."""
    src = template_files_dir(preset_id)
    for file_path in sorted(src.rglob("*")):
        if file_path.is_dir():
            continue
        relative = file_path.relative_to(src)
        dest = target / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        raw_bytes = file_path.read_bytes()
        if _is_binary(raw_bytes):
            dest.write_bytes(raw_bytes)
        else:
            text = raw_bytes.decode("utf-8")
            rendered = _substitute(text, context)
            unresolved = re.findall(r"\{\{[A-Z][A-Z0-9_]*\}\}", rendered)
            if unresolved:
                raise ValueError(
                    f"Unresolved placeholders in {relative}: {unresolved}"
                )
            dest.write_text(rendered, encoding="utf-8")
