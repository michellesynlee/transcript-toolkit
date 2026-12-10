"""Recent questions: every question asked on the Ask page, kept, forgotten and exported."""
import json

from test_ask import imported, tagged  # noqa: F401  (fixtures)
from test_ask_summary import EDUCATION, TITLE, fake_model  # noqa: F401  (fixtures)

from transcript_toolkit.core import ask_followup, ask_history, ask_quick, ask_summary
from transcript_toolkit.core.ask import Question, Row
from transcript_toolkit.steps import ask_followup as followup_step
from transcript_toolkit.steps import ask_summary as summary_step

KENYA = Question("find", "clips", (Row("words", "contains", ("Kenya",)),))
Q = json.dumps(ask_quick.question_to(EDUCATION))


def test_newest_first_and_asking_again_moves_it_up(tagged):
    ask_history.record(tagged, EDUCATION, TITLE)
    ask_history.record(tagged, KENYA, "Kenya")
    assert [a.title for a in ask_history.recent(tagged)] == ["Kenya", TITLE]
    ask_history.record(tagged, EDUCATION, TITLE)
    assert [a.title for a in ask_history.recent(tagged)] == [TITLE, "Kenya"]
    assert ask_history.recent(tagged)[0].question == EDUCATION


def test_forgetting_takes_the_follow_ups_but_keeps_the_summary(tagged, fake_model):  # noqa: F811
    ask_history.record(tagged, EDUCATION, TITLE)
    summary_step.run_ask_summary(tagged, Q, TITLE, yes=True)
    followup_step.run_ask_followup(tagged, Q, "Who loved school?", TITLE, yes=True)
    summary = ask_summary.prepare(tagged, EDUCATION, TITLE)
    ask_history.forget(tagged, EDUCATION)
    assert ask_history.recent(tagged) == []
    assert ask_followup.thread(tagged, summary.key) == []
    assert ask_summary.saved(tagged, summary) == "They loved school."


def test_export_is_one_row_per_question_with_its_summary_and_follow_ups(tagged, fake_model):  # noqa: F811
    ask_history.record(tagged, KENYA, "Kenya")
    ask_history.record(tagged, EDUCATION, TITLE)
    summary_step.run_ask_summary(tagged, Q, TITLE, yes=True)
    followup_step.run_ask_followup(tagged, Q, "Who loved school?", TITLE, yes=True)
    out = ask_history.export(tagged)
    assert list(out.columns) == ask_history.EXPORT_COLUMNS
    assert list(out["Question"]) == [TITLE, "Kenya"]
    first = out.iloc[0]
    assert first["Results"] == "3 clips across 2 interviews; 2 clearly about it, 1 possibly."
    assert first["AI summary"] == "They loved school."
    assert first["Follow-ups"] == "Q: Who loved school?\nA: Ann loved her teachers [P1, P9]."
    assert out.iloc[1]["AI summary"] == "" and out.iloc[1]["Follow-ups"] == ""


def test_a_question_that_cannot_be_answered_any_more_says_so_in_the_export(tagged):
    ask_history.record(tagged, Question("find", "clips", (Row("topic:gone", "talks_about",
                                                              ("X",)),)), "Gone")
    assert ask_history.export(tagged).iloc[0]["Results"].startswith("Could not be answered now:")
