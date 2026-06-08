from rich.console import Console
from rich.theme import Theme

_theme = Theme(
    {
        "info": "cyan",
        "success": "bold green",
        "warning": "bold yellow",
        "error": "bold red",
        "muted": "dim white",
        "prompt": "bold blue",
        "heading": "bold white",
    }
)

console = Console(theme=_theme)


def info(msg: str) -> None:
    console.print(f"[info]{msg}[/info]")


def success(msg: str) -> None:
    console.print(f"[success]✓ {msg}[/success]")


def warn(msg: str) -> None:
    console.print(f"[warning]⚠ {msg}[/warning]")


def error(msg: str) -> None:
    console.print(f"[error]✗ {msg}[/error]")


def muted(msg: str) -> None:
    console.print(f"[muted]{msg}[/muted]")


def heading(msg: str) -> None:
    console.print(f"\n[heading]{msg}[/heading]")


def rule(title: str = "") -> None:
    console.rule(title)
