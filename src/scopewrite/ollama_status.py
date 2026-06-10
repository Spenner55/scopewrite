"""Rich live status display for streaming Ollama generations.

Gives the terminal a richer, honest picture of a running local model: the
current phase (connecting / loading the model / reasoning / generating), how
long it has been running, an approximate live token count and throughput, how
much data has come back over the wire, and a progress bar showing how much of
the model's context window the output is consuming.

The display logic is kept free of any network code so it can be unit-tested
without a live Ollama instance or a real terminal.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from rich.console import Console, RenderableType
    from rich.live import Live

# Generation phases, in the order they typically occur.
PHASE_CONNECTING = "connecting"
PHASE_LOADING = "loading"
PHASE_REASONING = "reasoning"
PHASE_GENERATING = "generating"
PHASE_DONE = "done"

_PHASE_LABELS = {
    PHASE_CONNECTING: ("Connecting to Ollama", "yellow"),
    PHASE_LOADING: ("Loading model", "yellow"),
    PHASE_REASONING: ("Reasoning", "magenta"),
    PHASE_GENERATING: ("Generating", "cyan"),
    PHASE_DONE: ("Done", "green"),
}


def _humanize_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            precision = 0 if unit == "B" else 1
            return f"{size:.{precision}f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"  # pragma: no cover - unreachable


class OllamaStatusDisplay:
    """Live, multi-line status panel for a streaming Ollama request.

    Use as a context manager around the streaming loop. Drive it by calling
    :meth:`set_phase` as the request moves through its stages and
    :meth:`record_chunk` for every streamed chunk; :meth:`finish` prints a
    final one-line summary once generation completes.
    """

    def __init__(
        self,
        model: str,
        host: str,
        context_size: int = 32768,
        console: Optional["Console"] = None,
    ) -> None:
        from rich.console import Console
        from rich.spinner import Spinner

        self.model = model
        self.host = host
        self.context_size = max(context_size, 1)
        self.console: "Console" = console or Console(stderr=True)

        self.phase = PHASE_CONNECTING
        self.token_count = 0
        self.reasoning_tokens = 0
        self.bytes_received = 0
        self.start_time = time.monotonic()
        self.first_token_time: Optional[float] = None

        self._spinner = Spinner("dots")
        self._live: Optional["Live"] = None

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> "OllamaStatusDisplay":
        from rich.live import Live

        self._live = Live(
            self.render(),
            console=self.console,
            refresh_per_second=12,
            transient=True,
        )
        self._live.start()
        return self

    def __exit__(self, *exc: object) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    def _refresh(self) -> None:
        if self._live is not None:
            self._live.update(self.render(), refresh=False)

    # -- state updates -----------------------------------------------------

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self._refresh()

    def record_chunk(self, *, raw_bytes: int = 0, reasoning: bool = False) -> None:
        """Account for one streamed chunk (≈ one token).

        ``reasoning`` marks tokens emitted inside a model's ``<think>`` block so
        the panel can show a distinct "Reasoning" phase. The exact token total
        is reconciled from Ollama's final ``eval_count`` in :meth:`finish`.
        """
        now = time.monotonic()
        if self.first_token_time is None:
            self.first_token_time = now
        self.token_count += 1
        self.bytes_received += raw_bytes
        if reasoning:
            self.reasoning_tokens += 1
            if self.phase != PHASE_REASONING:
                self.phase = PHASE_REASONING
        elif self.phase in (PHASE_CONNECTING, PHASE_LOADING, PHASE_REASONING):
            self.phase = PHASE_GENERATING
        self._refresh()

    # -- derived metrics ---------------------------------------------------

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.start_time

    @property
    def tokens_per_second(self) -> float:
        if self.first_token_time is None:
            return 0.0
        gen_elapsed = time.monotonic() - self.first_token_time
        if gen_elapsed <= 0:
            return 0.0
        return self.token_count / gen_elapsed

    # -- rendering ---------------------------------------------------------

    def render(self) -> "RenderableType":
        from rich.console import Group
        from rich.panel import Panel
        from rich.progress_bar import ProgressBar
        from rich.table import Table
        from rich.text import Text

        label, color = _PHASE_LABELS.get(self.phase, (self.phase, "white"))

        header = Text()
        if self.phase == PHASE_DONE:
            header.append("✓ ", style="bold green")
        else:
            rendered = self._spinner.render(time.monotonic())
            header.append_text(
                rendered if isinstance(rendered, Text) else Text(str(rendered))
            )
            header.append(" ")
        header.append(label, style=f"bold {color}")
        if self.reasoning_tokens and self.phase != PHASE_REASONING:
            header.append(
                f"  ({self.reasoning_tokens} reasoning tok)", style="dim magenta"
            )

        stats = Table.grid(padding=(0, 2))
        stats.add_column(justify="left")
        stats.add_column(justify="left")
        stats.add_row(
            Text.assemble(("Elapsed  ", "dim"), (f"{self.elapsed:5.1f}s", "white")),
            Text.assemble(("Tokens   ", "dim"), (f"{self.token_count}", "white")),
        )
        stats.add_row(
            Text.assemble(
                ("Speed    ", "dim"), (f"{self.tokens_per_second:5.1f} tok/s", "white")
            ),
            Text.assemble(
                ("Data     ", "dim"), (_humanize_bytes(self.bytes_received), "white")
            ),
        )

        bar = ProgressBar(
            total=self.context_size,
            completed=min(self.token_count, self.context_size),
            width=40,
            complete_style=color,
            finished_style="green",
        )
        pct = 100 * self.token_count / self.context_size
        ctx_line = Table.grid(padding=(0, 1))
        ctx_line.add_column()
        ctx_line.add_column(justify="left")
        ctx_line.add_row(
            bar,
            Text(f"context {self.token_count}/{self.context_size} ({pct:.1f}%)", style="dim"),
        )

        title = Text.assemble(("Ollama", "bold"), ("  ·  ", "dim"), (self.model, color))
        return Panel(
            Group(header, Text(), stats, Text(), ctx_line),
            title=title,
            title_align="left",
            border_style=color,
            padding=(0, 1),
        )

    def finish(
        self,
        *,
        eval_count: int = 0,
        eval_duration_ns: int = 0,
        load_duration_ns: int = 0,
        total_duration_ns: int = 0,
    ) -> None:
        """Stop the live panel and print a concise final summary line.

        Stats come from Ollama's terminal ``done`` chunk; any that are missing
        are simply omitted from the summary.
        """
        self.phase = PHASE_DONE
        if self._live is not None:
            self._live.stop()
            self._live = None

        parts = []
        tokens = eval_count or self.token_count
        if tokens:
            parts.append(f"{tokens} tokens")
        if eval_count and eval_duration_ns:
            tps = eval_count / (eval_duration_ns / 1e9)
            parts.append(f"{tps:.1f} tok/s")
        if load_duration_ns:
            parts.append(f"{load_duration_ns / 1e9:.1f}s load")
        total_s = (total_duration_ns / 1e9) if total_duration_ns else self.elapsed
        parts.append(f"{total_s:.1f}s total")
        if self.bytes_received:
            parts.append(_humanize_bytes(self.bytes_received))

        self.console.print(
            "  ✓ Ollama finished  " + "  ·  ".join(parts), style="dim green"
        )
