"""`toolkit ask followup` — a question about an AI summary's passages, in its conversation.

The Ask page's follow-up box runs this. It needs the summary already paid for (the follow-up
is asked about it), states what the call will cost and waits for a yes (the page shows that
question as buttons), makes one call and records it in .toolkit/cache/ask_followup.jsonl.
What is sent and what it costs are `core/ask_followup.py`'s, shared with the page.
"""
from __future__ import annotations

from ..core import ask_followup, ask_summary
from ..core.console import confirm_or_abort
from ..core.llm import check_levels
from ..errors import ToolkitError
from ..project import Project
from .ask_summary import paid_call, prepare_from_json


def run_ask_followup(project: Project, question_json: str, text: str, title: str | None = None,
                     read_all: bool = False, yes: bool = False) -> str:
    """`text`: the follow-up, as typed. `question_json`, `title` and `read_all` name the
    summary it follows, the way `toolkit ask summarize` was given them."""
    text = text.strip()
    if not text:
        raise ToolkitError("Type a follow-up question first.")
    summary = prepare_from_json(project, question_json, title, read_all)
    said = ask_summary.saved(project, summary)
    if said is None:
        raise ToolkitError("Read the AI summary first: a follow-up is a question about it.")
    f = ask_followup.prepare(project, summary, said, text)
    answer = ask_followup.saved(project, f)
    if answer is None:
        check_levels(f.cfg["reasoning"], f.cfg["verbosity"])
        est = ask_followup.estimate(project, f)
        confirm_or_abort(f"Follow-up on {ask_summary.read_words(summary)} with "
                         f"{f.cfg['model']}: {ask_summary.describe(est)}. Go ahead?", yes=yes)
        answer = paid_call(project, ask_followup.cache_path(project), f.cfg, f.instructions,
                           f.user_content, f.key, "answer",
                           {"question": text, "summary_key": summary.key})
    else:
        print("Already asked; nothing paid for this time.")
    ask_followup.remember(project, summary.key, f.key)
    print(f"\nAnswer: {answer}")
    return answer
