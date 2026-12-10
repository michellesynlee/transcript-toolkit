"""The Ask page's Recent questions: every question asked on the page, newest first.

Kept in .toolkit/ask_history.json, one entry per question (asking it again moves it to the top
rather than adding it twice), with the words it was asked in. Reopening one asks it again —
answers come from the data, and its AI summary and follow-ups from what was already paid for,
so reopening is free.

Forgetting a question removes it from the list and empties its follow-up conversation; its AI
summary stays paid for, so asking the question again later brings that back at no cost. Nothing
here touches the caches: they are the record of what was spent.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd

from ..errors import ToolkitError
from ..project import Project
from . import ask, ask_followup, ask_quick, ask_summary


def path(project: Project):
    return project.toolkit_dir / "ask_history.json"


@dataclass(frozen=True)
class Asked:
    question: ask.Question
    title: str
    asked: str                      # when it was last asked, ISO 8601 in UTC


def recent(project: Project) -> list[Asked]:
    """Newest first."""
    return [Asked(ask_quick.question_from(d["question"]), d["title"], d["asked"])
            for d in _read(project)]


def record(project: Project, question: ask.Question, title: str) -> None:
    """Put a question at the top of the list, moving it there if it was already on it."""
    me = _identity(question)
    kept = [d for d in _read(project) if _identity_of(d) != me]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(project, [{"question": ask_quick.question_to(question), "title": title,
                      "asked": now}, *kept])


def forget(project: Project, question: ask.Question) -> None:
    """Take a question off the list, and its follow-ups with it."""
    me = _identity(question)
    entries = _read(project)
    gone = [d for d in entries if _identity_of(d) == me]
    if not gone:
        raise ToolkitError("That question is no longer in Recent.")
    for key in _summary_keys(project, question, gone[0]["title"]):
        ask_followup.clear(project, key)
    _write(project, [d for d in entries if _identity_of(d) != me])


def summary_shown(project: Project, question: ask.Question, title: str,
                  answer: pd.DataFrame) -> tuple[ask_summary.Prepared | None, str | None]:
    """The AI summary an answer shows, when one is paid for: of all its passages if that was
    asked for, else of the clearest. (None, None) when there is none."""
    if answer.empty or not ask_summary.has_positive(question):
        return None, None
    clearest, every = ask_summary.choices(project, question, title, answer)
    for p in (every, clearest):
        said = ask_summary.saved(project, p) if p else None
        if said:
            return p, said
    return None, None


EXPORT_COLUMNS = ["Asked", "Question", "Results", "AI summary", "Follow-ups"]


def export(project: Project) -> pd.DataFrame:
    """Every question in Recent with what it found, its AI summary and its follow-ups: one row
    each, newest first. The matching passages are not included; each answer exports those."""
    rows = []
    for a in recent(project):
        when = datetime.fromisoformat(a.asked).astimezone().strftime("%Y-%m-%d %H:%M")
        try:
            answer = ask.answer(project, a.question)
            found = ask_summary.at_a_glance(a.question, answer)
            summary, said = summary_shown(project, a.question, a.title, answer)
        except ToolkitError as e:
            rows.append([when, a.title, f"Could not be answered now: {e}", "", ""])
            continue
        turns = ask_followup.thread(project, summary.key) if summary else []
        rows.append([when, a.title, found, said or "",
                     "\n\n".join(f"Q: {t.question}\nA: {t.answer}" for t in turns)])
    return pd.DataFrame(rows, columns=EXPORT_COLUMNS)


def _summary_keys(project: Project, question: ask.Question, title: str) -> list[str]:
    answer = ask.answer(project, question)
    if answer.empty or not ask_summary.has_positive(question):
        return []
    return [p.key for p in ask_summary.choices(project, question, title, answer) if p]


def _identity(question: ask.Question) -> str:
    return json.dumps(ask_quick.question_to(question), sort_keys=True)


def _identity_of(entry: dict) -> str:
    return json.dumps(entry["question"], sort_keys=True)


def _read(project: Project) -> list[dict]:
    p = path(project)
    return json.loads(p.read_text()) if p.exists() else []


def _write(project: Project, entries: list[dict]) -> None:
    p = path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entries, indent=1) + "\n")
