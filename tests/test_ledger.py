"""Tests for the append-only history.jsonl ledger."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch


from scopewrite.ledger import history_path, load_history, record
from scopewrite.state import STATE_DIR


def _init_state(tmp_path: Path) -> Path:
    (tmp_path / STATE_DIR).mkdir()
    return tmp_path


class TestRecord:
    def test_creates_file_on_first_write(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "test_event")
        assert history_path(tmp_path).exists()

    def test_event_is_valid_json(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "test_event")
        line = history_path(tmp_path).read_text().strip()
        entry = json.loads(line)
        assert entry["event"] == "test_event"

    def test_timestamp_is_present(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "test_event")
        line = history_path(tmp_path).read_text().strip()
        entry = json.loads(line)
        assert "timestamp" in entry
        assert entry["timestamp"].startswith("20")

    def test_task_id_included_when_provided(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "run_started", task_id="p1-t1")
        entry = json.loads(history_path(tmp_path).read_text().strip())
        assert entry["task_id"] == "p1-t1"

    def test_task_id_omitted_when_none(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "run_started")
        entry = json.loads(history_path(tmp_path).read_text().strip())
        assert "task_id" not in entry

    def test_artifact_path_included_when_provided(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "prompt_generated", artifact_path=".scopewrite/prompts/p1/p1-t1.md")
        entry = json.loads(history_path(tmp_path).read_text().strip())
        assert entry["artifact_path"] == ".scopewrite/prompts/p1/p1-t1.md"

    def test_extra_kwargs_are_included(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "run_finished", task_id="p1-t1", exit_code=0, status="done")
        entry = json.loads(history_path(tmp_path).read_text().strip())
        assert entry["exit_code"] == 0
        assert entry["status"] == "done"

    def test_secret_in_extra_kwargs_is_redacted(self, tmp_path):
        _init_state(tmp_path)
        secret = "sk-ant-api03-AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHH"
        record(tmp_path, "run_failed", task_id="p1-t1", error=f"auth failed: {secret}")
        entry = json.loads(history_path(tmp_path).read_text().strip())
        assert secret not in entry["error"]
        assert "[REDACTED]" in entry["error"]

    def test_appends_multiple_events(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "event_one", task_id="p1-t1")
        record(tmp_path, "event_two", task_id="p1-t1")
        record(tmp_path, "event_three", task_id="p1-t2")
        lines = [ln for ln in history_path(tmp_path).read_text().splitlines() if ln.strip()]
        assert len(lines) == 3
        events = [json.loads(ln)["event"] for ln in lines]
        assert events == ["event_one", "event_two", "event_three"]

    def test_does_not_raise_on_io_error(self, tmp_path):
        _init_state(tmp_path)
        with patch("builtins.open", side_effect=OSError("disk full")):
            record(tmp_path, "test_event")  # must not raise

    def test_does_not_raise_when_state_dir_missing(self, tmp_path):
        record(tmp_path, "test_event")  # state dir not created — silently ignored


class TestLoadHistory:
    def test_returns_empty_list_when_no_file(self, tmp_path):
        _init_state(tmp_path)
        assert load_history(tmp_path) == []

    def test_returns_all_events_oldest_first(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "first")
        record(tmp_path, "second")
        events = load_history(tmp_path)
        assert [e["event"] for e in events] == ["first", "second"]

    def test_filters_by_task_id(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "run_started", task_id="p1-t1")
        record(tmp_path, "run_started", task_id="p1-t2")
        record(tmp_path, "run_finished", task_id="p1-t1")
        events = load_history(tmp_path, task_id="p1-t1")
        assert len(events) == 2
        assert all(e["task_id"] == "p1-t1" for e in events)

    def test_limit_returns_last_n(self, tmp_path):
        _init_state(tmp_path)
        for i in range(5):
            record(tmp_path, f"event_{i}")
        events = load_history(tmp_path, limit=3)
        assert len(events) == 3
        assert events[0]["event"] == "event_2"
        assert events[-1]["event"] == "event_4"

    def test_skips_malformed_lines(self, tmp_path):
        _init_state(tmp_path)
        history_path(tmp_path).write_text(
            '{"event": "good"}\nnot-json\n{"event": "also_good"}\n',
            encoding="utf-8",
        )
        events = load_history(tmp_path)
        assert len(events) == 2
        assert events[0]["event"] == "good"
        assert events[1]["event"] == "also_good"

    def test_skips_blank_lines(self, tmp_path):
        _init_state(tmp_path)
        history_path(tmp_path).write_text(
            '{"event": "one"}\n\n\n{"event": "two"}\n',
            encoding="utf-8",
        )
        events = load_history(tmp_path)
        assert len(events) == 2

    def test_task_id_filter_excludes_events_without_task_id(self, tmp_path):
        _init_state(tmp_path)
        record(tmp_path, "global_event")
        record(tmp_path, "task_event", task_id="p1-t1")
        events = load_history(tmp_path, task_id="p1-t1")
        assert len(events) == 1
        assert events[0]["event"] == "task_event"

    def test_limit_and_filter_combined(self, tmp_path):
        _init_state(tmp_path)
        for i in range(4):
            record(tmp_path, f"ev_{i}", task_id="p1-t1")
        record(tmp_path, "other", task_id="p1-t2")
        events = load_history(tmp_path, task_id="p1-t1", limit=2)
        assert len(events) == 2
        assert events[0]["event"] == "ev_2"
        assert events[1]["event"] == "ev_3"


class TestHistoryPath:
    def test_path_under_state_dir(self, tmp_path):
        p = history_path(tmp_path)
        assert str(p).endswith(".scopewrite/history.jsonl")


class TestLedgerIntegration:
    """Verify that core modules actually call the ledger."""

    def test_commit_msg_records_event(self, tmp_path):
        from scopewrite.db.schema import init_db
        from scopewrite.planner import PlanPhase, PlanTask, save_plan
        from scopewrite.commit_msg import generate_and_save_commit_msg

        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        phases = [PlanPhase(id="p1", title="Phase 1", tasks=[PlanTask(id="p1-t1", title="Do thing")])]
        save_plan(tmp_path, phases)

        generate_and_save_commit_msg(tmp_path, "p1-t1", use_ollama=False)

        events = load_history(tmp_path, task_id="p1-t1")
        assert any(e["event"] == "commit_msg_generated" for e in events)
        event = next(e for e in events if e["event"] == "commit_msg_generated")
        assert event["source"] == "default"
        assert "artifact_path" in event

    def test_validator_records_event(self, tmp_path):
        from scopewrite.db.schema import init_db
        from scopewrite.validator import validate_task

        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)

        validate_task(tmp_path, "p1-t1", "true", enforce_policy=False)

        events = load_history(tmp_path, task_id="p1-t1")
        assert any(e["event"] == "validation_recorded" for e in events)
        event = next(e for e in events if e["event"] == "validation_recorded")
        assert event["status"] == "passed"
        assert event["exit_code"] == 0

    def test_prompt_gen_records_event(self, tmp_path):
        from scopewrite.prompt_gen import save_task_prompt

        (tmp_path / STATE_DIR).mkdir()
        save_task_prompt(tmp_path, "p1", "p1-t1", "# prompt content")

        events = load_history(tmp_path, task_id="p1-t1")
        assert any(e["event"] == "prompt_generated" for e in events)
        event = next(e for e in events if e["event"] == "prompt_generated")
        assert event["artifact_path"].endswith("p1-t1.md")
