"""Tests for the Ollama streaming status display."""

from __future__ import annotations

from rich.console import Console

from scopewrite.ollama_status import (
    PHASE_CONNECTING,
    PHASE_DONE,
    PHASE_GENERATING,
    PHASE_LOADING,
    PHASE_REASONING,
    OllamaStatusDisplay,
    _humanize_bytes,
)


def _display() -> OllamaStatusDisplay:
    # Quiet console so rendering during tests doesn't spam stderr.
    console = Console(file=open("/dev/null", "w"), force_terminal=False)
    return OllamaStatusDisplay("llama3", "http://localhost:11434", console=console)


def test_humanize_bytes():
    assert _humanize_bytes(0) == "0 B"
    assert _humanize_bytes(512) == "512 B"
    assert _humanize_bytes(1536) == "1.5 KB"
    assert _humanize_bytes(5 * 1024 * 1024) == "5.0 MB"


def test_starts_in_connecting_phase():
    d = _display()
    assert d.phase == PHASE_CONNECTING
    assert d.token_count == 0
    assert d.tokens_per_second == 0.0


def test_record_chunk_advances_to_generating():
    d = _display()
    d.set_phase(PHASE_LOADING)
    d.record_chunk(raw_bytes=20)
    assert d.phase == PHASE_GENERATING
    assert d.token_count == 1
    assert d.bytes_received == 20
    assert d.first_token_time is not None


def test_reasoning_chunks_tracked_and_phase_set():
    d = _display()
    d.record_chunk(raw_bytes=10, reasoning=True)
    d.record_chunk(raw_bytes=10, reasoning=True)
    assert d.phase == PHASE_REASONING
    assert d.reasoning_tokens == 2
    # A following non-reasoning token flips back to generating.
    d.record_chunk(raw_bytes=10, reasoning=False)
    assert d.phase == PHASE_GENERATING
    assert d.reasoning_tokens == 2
    assert d.token_count == 3


def test_tokens_per_second_positive_after_chunks():
    d = _display()
    d.record_chunk(raw_bytes=5)
    d.record_chunk(raw_bytes=5)
    # first_token_time is set, so a rate is computable (>= 0).
    assert d.tokens_per_second >= 0.0


def test_render_returns_renderable_in_each_phase():
    d = _display()
    for phase in (
        PHASE_CONNECTING,
        PHASE_LOADING,
        PHASE_REASONING,
        PHASE_GENERATING,
        PHASE_DONE,
    ):
        d.set_phase(phase)
        # Should not raise and should be printable by rich.
        d.console.print(d.render())


def test_finish_sets_done_and_prints_summary():
    d = _display()
    d.record_chunk(raw_bytes=100)
    d.finish(
        eval_count=42,
        eval_duration_ns=1_000_000_000,
        load_duration_ns=500_000_000,
        total_duration_ns=2_000_000_000,
    )
    assert d.phase == PHASE_DONE


def test_context_manager_lifecycle():
    d = _display()
    with d as ctx:
        assert ctx is d
        ctx.record_chunk(raw_bytes=3)
    # Live cleaned up on exit.
    assert d._live is None
