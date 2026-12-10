"""Follow-up questions on an Ask summary: "what were those few angry about?"

A follow-up reads what the summary read — the same passages, numbered so the answer can point
at them — plus the summary and the conversation so far. Like the summary it is a paid call made
by a real command (`toolkit ask followup`, steps/ask_followup.py) that states its cost and waits
for a yes, and every call is one record in .toolkit/cache/ask_followup.jsonl, which
`toolkit cost` counts.

The conversation under a summary is kept in .toolkit/ask_threads.json: the follow-ups shown,
in order, by their cache keys. Starting over empties that list and nothing else, so asking the
same thing again afterwards finds the answer already paid for.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ..project import Project
from . import ask_summary
from .cache import cache_key, latest_records
from .config import require
from .prompts import load_prompt


def cache_path(project: Project):
    return project.cache_dir / "ask_followup.jsonl"


def threads_path(project: Project):
    return project.toolkit_dir / "ask_threads.json"


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str


@dataclass(frozen=True)
class FollowUp:
    """Everything one follow-up call needs."""
    cfg: dict
    instructions: str
    user_content: str
    key: str


def prepare(project: Project, summary: ask_summary.Prepared, said: str,
            question: str) -> FollowUp:
    """The follow-up `question` on the summary `said`, after the conversation kept under it."""
    cfg = summary.cfg
    require(cfg, ["followup_prompt", "followup_expected_output_tokens"], ask_summary.STEP)
    instructions = load_prompt(project, cfg["followup_prompt"])
    m = ask_summary.material(summary.found, summary.title,
                             None if summary.read_all else int(cfg["max_clips"]), numbered=True)
    parts = [m.user_content, f"Your summary of these passages: {said}"]
    turns = thread(project, summary.key)
    if turns:
        parts.append("The conversation so far:\n\n" + "\n\n".join(
            f"Curator: {t.question}\nYou: {t.answer}" for t in turns))
    parts.append(f"The curator's follow-up question: {question}")
    content = "\n\n".join(parts)
    key = cache_key(cfg["model"], cfg["reasoning"], cfg["verbosity"], instructions, content)
    return FollowUp(cfg, instructions, content, key)


def estimate(project: Project, f: FollowUp) -> ask_summary.Estimate:
    return ask_summary.estimate_call(cache_path(project), f.cfg["model"],
                                     int(f.cfg["followup_expected_output_tokens"]),
                                     f.instructions, f.user_content)


def saved(project: Project, f: FollowUp) -> str | None:
    """The answer, when this exact call has already been paid for."""
    hit = latest_records(cache_path(project), "cache_key").get(f.key)
    return ask_summary.tidy(hit["answer"]) if hit else None


def thread(project: Project, summary_key: str) -> list[Turn]:
    """The follow-ups shown under a summary, oldest first."""
    keys = _threads(project).get(summary_key, [])
    if not keys:
        return []
    records = latest_records(cache_path(project), "cache_key")
    return [Turn(records[k]["question"], ask_summary.tidy(records[k]["answer"])) for k in keys]


def remember(project: Project, summary_key: str, key: str) -> None:
    """Add a follow-up to the conversation under its summary."""
    threads = _threads(project)
    threads.setdefault(summary_key, []).append(key)
    _write(project, threads)


def clear(project: Project, summary_key: str) -> None:
    """Start over: the summary stays, its follow-ups are no longer shown."""
    threads = _threads(project)
    threads.pop(summary_key, None)
    _write(project, threads)


CITED = re.compile(r"\bP(\d+)\b")


def sources(answer: str, n_found: int) -> list[int]:
    """The passages an answer points at (`P3`), in the order it first names them."""
    seen = dict.fromkeys(int(n) for n in CITED.findall(answer))
    return [n for n in seen if 1 <= n <= n_found]


def _threads(project: Project) -> dict[str, list[str]]:
    path = threads_path(project)
    return json.loads(path.read_text()) if path.exists() else {}


def _write(project: Project, threads: dict[str, list[str]]) -> None:
    path = threads_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(threads, indent=1) + "\n")
