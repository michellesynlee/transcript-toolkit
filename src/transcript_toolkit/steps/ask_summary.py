"""`toolkit ask summarize` — one AI sentence on what an Ask answer's passages say.

The Ask page's "Read AI summary" button runs this. It states what the call will cost and waits
for a yes (the page shows that question as buttons), makes one call, and records it in
.toolkit/cache/ask.jsonl: asking again is free, and `toolkit cost` counts it. What is sent and
what it is estimated to cost are `core/ask_summary.py`'s, shared with the page.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from pydantic import create_model

from ..core import ask, ask_quick, ask_summary
from ..core.cache import JsonlAppender, cache_key
from ..core.console import confirm_or_abort
from ..core.llm import build_schema, call_llm, check_levels, openai_client
from ..errors import ToolkitError
from ..project import Project

STEP = ask_summary.STEP


def run_ask_summary(project: Project, question_json: str, title: str | None = None,
                    yes: bool = False, read_all: bool = False) -> str:
    """`read_all`: read every passage, not only the clearest `max_clips`."""
    prepared = prepare_from_json(project, question_json, title, read_all)
    cfg = prepared.cfg

    summary = ask_summary.saved(project, prepared)
    if summary is None:
        check_levels(cfg["reasoning"], cfg["verbosity"])
        est = ask_summary.estimate(project, prepared)
        confirm_or_abort(f"AI summary of {ask_summary.read_words(prepared)} with {cfg['model']}: "
                         f"{ask_summary.describe(est)}. Go ahead?", yes=yes)
        summary = _call(project, prepared)
    else:
        print("Already summarized; nothing paid for this time.")
    print(f"\nSummary: {summary}")
    return summary


def prepare_from_json(project: Project, question_json: str, title: str | None,
                      read_all: bool) -> ask_summary.Prepared:
    """The summary call for a question as the Ask page hands it over, or why there is none."""
    for added in ask_summary.add_missing_files(project):
        print(f"Added {added} (new in this version of the toolkit).")
    try:
        question = ask_quick.question_from(json.loads(question_json))
    except (ValueError, KeyError) as e:
        raise ToolkitError(f"Not a question the Ask page wrote: {e}") from e
    if not ask_summary.has_positive(question):
        raise ToolkitError("Nothing to summarize: the question only asks what is not there.")
    title = title or ask.readback(question, ask.fields(project))
    prepared = ask_summary.prepare(project, question, title, read_all=read_all)
    if prepared.material.n_read == 0:
        raise ToolkitError("Nothing to summarize: the question has no passages.")
    return prepared


def _call(project: Project, p: ask_summary.Prepared) -> str:
    return paid_call(project, ask_summary.cache_path(project), p.cfg, p.instructions,
                     p.material.user_content, p.key, "summary",
                     {"n_found": p.material.n_found, "n_read": p.material.n_read})


def paid_call(project: Project, cache, cfg: dict, instructions: str, user_content: str,
              key: str, field: str, record: dict) -> str:
    """Make one Ask call for a single text `field`, and record it in `cache` with `record`.
    One record per paid call: this is what `toolkit cost` adds up."""
    model, reasoning, verbosity = cfg["model"], cfg["reasoning"], cfg["verbosity"]
    schema = build_schema(create_model(f"Ask{field.title()}", **{field: (str, ...)}), f"ask_{field}")
    parsed, usage = call_llm(openai_client(project.root), model, reasoning, verbosity, schema,
                             instructions, user_content,
                             cache_key(model, reasoning, verbosity, instructions),
                             poll_interval_s=float(cfg.get("poll_interval_s", 4)),
                             max_total_wait_s=float(cfg.get("max_total_wait_s", 300)))
    text = ask_summary.tidy(parsed.get(field) or "")
    JsonlAppender(cache).append({
        "cache_key": key, "fingerprint": cache_key(model, reasoning, verbosity, instructions),
        **record, field: text,
        "model": model, "reasoning_effort": reasoning, "verbosity": verbosity,
        "usage": usage, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    return text
