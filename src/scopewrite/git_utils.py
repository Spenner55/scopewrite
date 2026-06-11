"""Git operations: stage, commit, status, and DB recording."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from scopewrite.db.schema import connect

# Paths that should not land in a commit without deliberate intent.
# blueprints/, plans/, tasks/, plan.yml, and intake.yml are source-controlled
# planning artifacts; everything here is local execution state.
_LOCAL_STATE_GLOBS = (
    ".scopewrite/state.db",
    ".scopewrite/transcripts/",
    ".scopewrite/prompts/",
    ".scopewrite/history.jsonl",
    ".scopewrite/runs/",
    ".scopewrite/validations/",
    ".scopewrite/audits/",
    ".scopewrite/diffs/",
    ".scopewrite/commit-messages/",
    ".scopewrite/pr-descriptions/",
    ".scopewrite/manual-exports/",
    ".scopewrite/auto/",
    ".scopewrite/scan-result.yml",
    ".scopewrite/plan-raw.txt",
)


@dataclass
class GitStatusSummary:
    staged: list[str] = field(default_factory=list)
    unstaged: list[str] = field(default_factory=list)
    untracked: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.staged or self.unstaged or self.untracked)

    def local_state_files(self) -> list[str]:
        """Return any files that match known ScopeWrite local-state paths."""
        all_files = self.staged + self.unstaged + self.untracked
        return [f for f in all_files if is_local_state_path(f)]


def is_local_state_path(path: str) -> bool:
    """True when path is ScopeWrite local state that should not be committed by default."""
    return any(path == pat or path.startswith(pat) for pat in _LOCAL_STATE_GLOBS)


def git_status_detailed(project_root: Path) -> GitStatusSummary:
    """Return a categorised view of staged, unstaged, and untracked files."""
    result = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git status failed (not inside a git repo?):\n{result.stderr.strip()}"
        )
    summary = GitStatusSummary()
    for line in result.stdout.splitlines():
        if len(line) < 3:
            continue
        x, y = line[0], line[1]
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if x == "?" and y == "?":
            summary.untracked.append(path)
        else:
            if x != " ":
                summary.staged.append(path)
            if y not in (" ", "?"):
                summary.unstaged.append(path)
    return summary


def is_working_tree_clean(project_root: Path) -> bool:
    """Return True when the working tree has no modified, staged, untracked, or deleted files."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return False
        return result.stdout.strip() == ""
    except OSError:
        return False


def get_working_tree_changes(project_root: Path) -> list[str]:
    """Return the file paths reported by git status --porcelain.

    For renamed files the destination path is returned. Returns an empty list
    on git command failure.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return []
    except OSError:
        return []

    paths: list[str] = []
    for line in result.stdout.splitlines():
        if len(line) < 3:
            continue
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ")[-1]
        paths.append(path)
    return paths


# Total branch name length cap. Long phase titles are truncated at a safe
# boundary so the generated name stays usable as a git ref.
_MAX_BRANCH_NAME_LENGTH = 60

# Allowed branch type prefixes (conventional-commit style).
BRANCH_TYPES = ("feature", "fix", "chore", "docs", "refactor", "test")

# Canonical branch name shape: <type>/<lowercase-hyphenated-slug>
_BRANCH_NAME_RE = re.compile(
    rf"^({'|'.join(BRANCH_TYPES)})/[a-z0-9]+(?:-[a-z0-9]+)*$"
)

# Cap on approved-blueprint text fed to Ollama as classification context.
_BLUEPRINT_CONTEXT_MAX_CHARS = 2000

# Aliases the model may emit instead of the canonical type names.
_BRANCH_TYPE_ALIASES = {
    "feat": "feature",
    "bugfix": "fix",
    "hotfix": "fix",
    "doc": "docs",
    "tests": "test",
}


def is_valid_branch_name(name: str) -> bool:
    """Check a branch name against the canonical <type>/<slug> format and length cap."""
    return bool(_BRANCH_NAME_RE.match(name)) and len(name) <= _MAX_BRANCH_NAME_LENGTH


def _slugify(text: str) -> str:
    """Lowercase, hyphenate whitespace/underscores, and drop special characters."""
    slug = text.lower()
    slug = re.sub(r"[\s_]+", "-", slug)
    slug = re.sub(r"[^a-z0-9-]", "", slug)
    slug = re.sub(r"-{2,}", "-", slug)
    return slug.strip("-")


def generate_phase_branch_name(
    phase_id: str,
    phase_title: str,
    prefix: str = "feature",
    max_length: int = _MAX_BRANCH_NAME_LENGTH,
) -> str:
    """Build a deterministic branch name like 'feature/phase-001-auth-foundation'."""
    parts = [p for p in (_slugify(phase_id), _slugify(phase_title)) if p]
    name = f"{prefix}/{'-'.join(parts)}"
    if len(name) > max_length:
        name = name[:max_length].rstrip("-")
    return name


def _parse_branch_name_response(response: str, phase_id: str) -> str:
    """Normalise an Ollama response into a canonical branch name.

    Accepts output like 'fix/login-redirect', '`feat/auth`', or a sentence
    containing the name; anchors the slug to the phase id and validates.
    Raises RuntimeError when no valid name can be recovered.
    """
    candidate = ""
    for line in response.splitlines():
        line = line.strip().strip("`\"' .").lstrip("-* ")
        if "/" in line:
            candidate = line
            break
    if not candidate:
        raise RuntimeError(f"Ollama returned no branch name: {response!r}")

    branch_type, _, rest = candidate.partition("/")
    branch_type = branch_type.strip().lower()
    branch_type = _BRANCH_TYPE_ALIASES.get(branch_type, branch_type)
    if branch_type not in BRANCH_TYPES:
        raise RuntimeError(f"Ollama returned unknown branch type: {candidate!r}")

    phase_slug = _slugify(phase_id)
    slug = _slugify(rest)
    # Keep the phase id in the name so the branch stays traceable to its phase.
    if phase_slug and not slug.startswith(phase_slug):
        slug = f"{phase_slug}-{slug}" if slug else phase_slug
    name = f"{branch_type}/{slug}"
    if len(name) > _MAX_BRANCH_NAME_LENGTH:
        name = name[:_MAX_BRANCH_NAME_LENGTH].rstrip("-")

    if not is_valid_branch_name(name):
        raise RuntimeError(f"Ollama returned an invalid branch name: {candidate!r}")
    return name


def generate_branch_name_ollama(
    project_root: Path,
    phase_id: str,
    phase_title: str,
    host: str,
    model: str,
    timeout_seconds: int = 300,
) -> str:
    """Ask Ollama to classify the phase's purpose and name its branch.

    The phase title and its task titles are the classification context. The
    result is always validated; raises RuntimeError on an unreachable Ollama
    or an unusable response so callers can fall back to the deterministic name.
    """
    conn = connect(project_root)
    rows = conn.execute(
        "SELECT title FROM tasks WHERE phase_id = ? ORDER BY id", (phase_id,)
    ).fetchall()
    bp_rows = conn.execute(
        "SELECT path FROM blueprints WHERE approved = 1 ORDER BY name"
    ).fetchall()
    conn.close()
    task_lines = "\n".join(f"- {r['title']}" for r in rows) or "- (no tasks listed)"

    blueprint_excerpt = ""
    for r in bp_rows:
        bp_path = Path(r["path"])
        if not bp_path.is_absolute():
            bp_path = project_root / bp_path
        if bp_path.exists():
            blueprint_excerpt += bp_path.read_text(errors="replace") + "\n"
    blueprint_excerpt = blueprint_excerpt[:_BLUEPRINT_CONTEXT_MAX_CHARS].strip()

    prompt = (
        "Name a git branch for the work phase described below.\n\n"
        "Rules:\n"
        f"- Format: type/short-description\n"
        f"- type must be one of: {', '.join(BRANCH_TYPES)} — pick the one that "
        "best matches the purpose of the work (new functionality = feature, "
        "bug repair = fix, docs-only = docs, maintenance = chore, etc.)\n"
        "- short-description is 2-4 lowercase words joined by hyphens\n"
        "- Output ONLY the branch name, nothing else\n\n"
        f"Phase title: {phase_title}\n"
        f"Tasks in this phase:\n{task_lines}"
    )
    if blueprint_excerpt:
        prompt += f"\n\nProject blueprint (excerpt):\n{blueprint_excerpt}"
    response = _call_ollama(prompt, host, model, timeout_seconds=timeout_seconds)
    return _parse_branch_name_response(response, phase_id)


@dataclass
class BranchResult:
    success: bool
    branch_name: str
    created: bool = False
    reused: bool = False
    error: str = ""


def get_current_branch(project_root: Path) -> Optional[str]:
    """Return the current branch name, or None on detached HEAD or git failure."""
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def branch_exists(project_root: Path, branch_name: str) -> bool:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
    except OSError:
        return False
    return result.returncode == 0


def create_branch(project_root: Path, branch_name: str) -> BranchResult:
    """Create and check out a new branch. Never raises; failures land in BranchResult.error."""
    try:
        if branch_exists(project_root, branch_name):
            return BranchResult(
                success=False,
                branch_name=branch_name,
                error=f"Branch '{branch_name}' already exists.",
            )
        result = subprocess.run(
            ["git", "checkout", "-b", branch_name],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        return BranchResult(success=False, branch_name=branch_name, error=str(exc))
    if result.returncode != 0:
        return BranchResult(
            success=False,
            branch_name=branch_name,
            error=result.stderr.strip() or f"git checkout -b {branch_name} failed.",
        )
    return BranchResult(success=True, branch_name=branch_name, created=True)


def checkout_branch(project_root: Path, branch_name: str) -> BranchResult:
    """Check out an existing branch."""
    try:
        result = subprocess.run(
            ["git", "checkout", branch_name],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        return BranchResult(success=False, branch_name=branch_name, error=str(exc))
    if result.returncode != 0:
        return BranchResult(
            success=False,
            branch_name=branch_name,
            error=result.stderr.strip() or f"git checkout {branch_name} failed.",
        )
    return BranchResult(success=True, branch_name=branch_name)


def get_phase_branch(project_root: Path, phase_id: str) -> Optional[str]:
    """Return the branch name persisted for a phase, or None."""
    conn = connect(project_root)
    row = conn.execute(
        "SELECT branch_name FROM phases WHERE phase_id = ?", (phase_id,)
    ).fetchone()
    conn.close()
    return row["branch_name"] if row else None


def set_phase_branch(project_root: Path, phase_id: str, branch_name: str) -> None:
    """Persist the branch name for a phase."""
    conn = connect(project_root)
    conn.execute(
        "UPDATE phases SET branch_name = ? WHERE phase_id = ?",
        (branch_name, phase_id),
    )
    conn.commit()
    conn.close()


def get_phase_title(project_root: Path, phase_id: str) -> Optional[str]:
    conn = connect(project_root)
    row = conn.execute(
        "SELECT title FROM phases WHERE phase_id = ?", (phase_id,)
    ).fetchone()
    conn.close()
    return row["title"] if row else None


def ensure_phase_branch(
    project_root: Path,
    phase_id: str,
    branch_generator: str = "deterministic",
    ollama_host: str = "http://localhost:11434",
    ollama_model: str = "llama3",
    ollama_timeout_seconds: int = 300,
) -> BranchResult:
    """Make sure the phase's branch exists and is checked out.

    First task in a phase: generate the name, create the branch, persist it.
    With branch_generator='ollama' the name comes from the model (classified
    by phase purpose, format-checked); any Ollama failure or name collision
    falls back to the deterministic name. Subsequent tasks reuse the
    persisted branch (checking it out if needed).
    """
    recorded = get_phase_branch(project_root, phase_id)
    if recorded:
        if get_current_branch(project_root) == recorded:
            return BranchResult(success=True, branch_name=recorded, reused=True)
        if branch_exists(project_root, recorded):
            result = checkout_branch(project_root, recorded)
            if result.success:
                result.reused = True
            return result
        # The recorded branch was deleted out-of-band — recreate it.
        return create_branch(project_root, recorded)

    title = get_phase_title(project_root, phase_id) or phase_id
    branch_name = ""
    fallback_reason = ""
    if branch_generator == "ollama":
        try:
            branch_name = generate_branch_name_ollama(
                project_root,
                phase_id,
                title,
                ollama_host,
                ollama_model,
                timeout_seconds=ollama_timeout_seconds,
            )
        except RuntimeError as exc:
            branch_name = ""
            fallback_reason = f"Ollama branch naming failed; using deterministic branch name. {exc}"
        if branch_name and branch_exists(project_root, branch_name):
            fallback_reason = (
                f"Ollama branch naming returned existing branch '{branch_name}'; "
                "using deterministic branch name."
            )
            branch_name = ""
    if not branch_name:
        branch_name = generate_phase_branch_name(phase_id, title)
    result = create_branch(project_root, branch_name)
    if result.success and fallback_reason:
        result.error = fallback_reason
    if result.success:
        set_phase_branch(project_root, phase_id, branch_name)
    return result


def git_status_short(project_root: Path) -> str:
    result = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git status failed (not inside a git repo?):\n{result.stderr.strip()}"
        )
    return result.stdout.strip()


def git_stage_paths(project_root: Path, paths: list[str]) -> None:
    result = subprocess.run(
        ["git", "add", "-A", "--", *paths],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git add failed:\n{result.stderr}")


def git_stage_all(project_root: Path) -> None:
    result = subprocess.run(
        ["git", "add", "-A"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git add failed:\n{result.stderr}")


def git_commit(project_root: Path, message: str) -> str:
    """Stage all changes and commit. Returns the short SHA."""
    git_stage_all(project_root)
    result = subprocess.run(
        ["git", "commit", "-m", message],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git commit failed:\n{result.stderr}")
    sha = _extract_sha(result.stdout)
    return sha


def git_commit_if_changed(project_root: Path, message: str) -> Optional[str]:
    """Stage and commit all changes when the working tree is dirty."""
    if is_working_tree_clean(project_root):
        return None
    return git_commit(project_root, message)


def git_commit_paths_if_changed(project_root: Path, paths: list[str], message: str) -> Optional[str]:
    """Stage and commit only the supplied pathspecs when they have staged changes."""
    git_stage_paths(project_root, paths)

    diff_result = subprocess.run(
        ["git", "diff", "--cached", "--quiet", "--", *paths],
        cwd=str(project_root),
        capture_output=True,
    )
    if diff_result.returncode not in (0, 1):
        raise RuntimeError("git diff failed while checking staged paths.")
    if diff_result.returncode == 0:
        return None

    result = subprocess.run(
        ["git", "commit", "-m", message, "--", *paths],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(f"git commit failed:\n{result.stderr}")
    return _extract_sha(result.stdout)


def _extract_sha(commit_output: str) -> str:
    """Parse short SHA from output like '[branch abc1234] message' or
    '[branch (root-commit) abc1234] message'."""
    for line in commit_output.splitlines():
        if line.startswith("["):
            for part in line.split()[1:]:
                if part.startswith("("):
                    continue
                return part.rstrip("]")
    return ""


def git_commit_paths(project_root: Path, paths: list[str], message: str) -> str:
    """Stage and commit only the given paths. Returns the short SHA."""
    git_stage_paths(project_root, paths)
    result = subprocess.run(
        ["git", "commit", "-m", message, "--", *paths],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git commit failed:\n{result.stderr}")
    return _extract_sha(result.stdout)


def commit_task(
    project_root: Path,
    task_id: str,
    message: str,
    paths: Optional[list[str]] = None,
) -> str:
    """Commit changes for a task, record in DB. Returns short SHA.

    When paths is given, only those paths are staged and committed; otherwise
    all changes are staged (legacy behavior).
    """
    if paths is None:
        sha = git_commit(project_root, message)
    else:
        sha = git_commit_paths(project_root, paths, message)
    _record_commit(project_root, task_id, message, sha)
    return sha


def _record_commit(project_root: Path, task_id: str, message: str, sha: str) -> None:
    conn = connect(project_root)
    conn.execute(
        "INSERT INTO commits (task_id, message, sha) VALUES (?, ?, ?)",
        (task_id, message, sha),
    )
    conn.commit()
    conn.close()


def list_commits(project_root: Path) -> list[dict[str, Any]]:
    conn = connect(project_root)
    rows = conn.execute(
        "SELECT id, task_id, message, sha, created_at FROM commits ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_task_title(project_root: Path, task_id: str) -> Optional[str]:
    conn = connect(project_root)
    row = conn.execute(
        "SELECT title FROM tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return row["title"] if row else None


def default_commit_message(task_id: str, task_title: str) -> str:
    return f"feat({task_id}): {task_title}"


def _call_ollama(prompt: str, host: str, model: str, timeout_seconds: int = 300) -> str:
    """Blocking Ollama call. Returns the response text.

    Thinking is disabled: these calls want short literal outputs (branch names,
    commit messages), and a thinking model can exhaust its output budget on the
    'thinking' field and return an empty response.
    """
    url = f"{host.rstrip('/')}/api/generate"
    base = {"model": model, "prompt": prompt, "stream": False}
    try:
        return _ollama_generate(url, {**base, "think": False}, host, model, timeout_seconds)
    except RuntimeError as exc:
        # Older Ollama servers reject the 'think' field; retry without it.
        if "HTTP 400" in str(exc) and "think" in str(exc).lower():
            return _ollama_generate(url, base, host, model, timeout_seconds)
        raise


def _ollama_generate(
    url: str, payload_data: dict[str, object], host: str, model: str, timeout_seconds: int
) -> str:
    payload = json.dumps(payload_data).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            body = resp.read().decode()
            data = json.loads(body)
            return str(data.get("response", "")).strip()
    except (TimeoutError, socket.timeout) as exc:
        raise RuntimeError(
            f"Ollama timed out after {timeout_seconds}s waiting for a response from {url}. "
            f"The request was sent with model={model!r} and "
            f"prompt_chars={len(str(payload_data.get('prompt', '')))}; "
            "Ollama may still have been loading the model or generating."
        ) from exc
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode(errors="replace").strip()
        except Exception:
            body = ""
        detail = f" Response body: {body[:500]}" if body else ""
        raise RuntimeError(
            f"Ollama returned HTTP {exc.code} from {url} for model={model!r}.{detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach Ollama at {host}: {exc.reason}.\n"
            "Make sure Ollama is running: ollama serve"
        ) from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Ollama returned invalid JSON from {url} for model={model!r}."
        ) from exc


def generate_commit_message(
    project_root: Path,
    host: str,
    model: str,
    timeout_seconds: int = 300,
) -> str:
    """Ask Ollama to write a conventional commit message from the current git diff."""
    status = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(project_root), capture_output=True, text=True,
    ).stdout.strip()

    diff = subprocess.run(
        ["git", "diff", "HEAD"],
        cwd=str(project_root), capture_output=True, text=True,
    ).stdout[:3000]

    prompt = (
        "Write a git commit message for these changes.\n\n"
        "Rules:\n"
        "- One line only, no newlines\n"
        "- Format: type(scope): description\n"
        "- Types: feat, fix, refactor, docs, test, chore\n"
        "- Description is lowercase, imperative, max 72 chars total\n"
        "- Output ONLY the commit message line, nothing else\n\n"
        f"Git status:\n{status}\n\n"
        f"Diff:\n{diff}"
    )
    return _call_ollama(prompt, host, model, timeout_seconds=timeout_seconds)
