"""Reading all of an answer's passages, and follow-up questions on a summary."""
import json

import pytest
from test_ask import imported, tagged  # noqa: F401  (fixtures)
from test_ask_summary import EDUCATION, TITLE, fake_model  # noqa: F401  (fixtures)

from transcript_toolkit.core import ask, ask_followup, ask_quick, ask_summary
from transcript_toolkit.errors import ToolkitError
from transcript_toolkit.steps import ask_followup as followup_step
from transcript_toolkit.steps import ask_summary as summary_step
from transcript_toolkit.steps.cost import spend_report

Q = json.dumps(ask_quick.question_to(EDUCATION))


def _read_at_most(project, n: int) -> None:
    path = project.advanced_dir / "ask.yaml"
    path.write_text(path.read_text().replace("max_clips: 40", f"max_clips: {n}"))


# --- reading all of them ----------------------------------------------------------------------

def test_reading_all_is_offered_only_when_there_are_more_than_the_clearest(tagged):
    answer = ask.answer(tagged, EDUCATION)
    clearest, every = ask_summary.choices(tagged, EDUCATION, TITLE, answer)
    assert every is None and clearest.material.n_read == 3
    _read_at_most(tagged, 2)
    clearest, every = ask_summary.choices(tagged, EDUCATION, TITLE, answer)
    assert (clearest.material.n_read, every.material.n_read) == (2, 3)
    assert ask_summary.read_words(clearest) == "the clearest 2 of 3 passages"
    assert ask_summary.read_words(every) == "all 3 passages"
    assert "you are given the clearest" not in every.material.user_content
    assert clearest.key != every.key                     # two summaries, paid for apart


def test_the_command_reads_all_when_told(tagged, fake_model, monkeypatch):  # noqa: F811
    _read_at_most(tagged, 2)
    asked = []
    monkeypatch.setattr(summary_step, "confirm_or_abort", lambda q, yes=False: asked.append(q))
    summary_step.run_ask_summary(tagged, Q, TITLE, read_all=True)
    assert asked[0].startswith("AI summary of all 3 passages with ")
    assert "you are given the clearest" not in fake_model[0]


def test_numbering_is_for_follow_ups_and_leaves_the_summary_as_it_was(tagged):
    p = ask_summary.prepare(tagged, EDUCATION, TITLE)
    assert "[P1 " not in p.material.user_content
    numbered = ask_summary.material(p.found, TITLE, 40, numbered=True).user_content
    assert numbered.replace("[P1 · ", "[").replace("[P2 · ", "[").replace("[P3 · ", "[") \
        == p.material.user_content


# --- follow-ups -------------------------------------------------------------------------------

def test_a_follow_up_needs_the_summary_first(tagged, fake_model):  # noqa: F811
    with pytest.raises(ToolkitError, match="Read the AI summary first"):
        followup_step.run_ask_followup(tagged, Q, "Why?", TITLE, yes=True)
    with pytest.raises(ToolkitError, match="Type a follow-up question first"):
        followup_step.run_ask_followup(tagged, Q, "  ", TITLE, yes=True)
    assert fake_model == []


def test_a_follow_up_reads_the_passages_the_summary_and_the_conversation(tagged, fake_model):  # noqa: F811
    summary_step.run_ask_summary(tagged, Q, TITLE, yes=True)
    followup_step.run_ask_followup(tagged, Q, "Who loved school?", TITLE, yes=True)
    followup_step.run_ask_followup(tagged, Q, "And why?", TITLE, yes=True)
    first, second = fake_model[1], fake_model[2]
    assert "[P1 · " in first and "Your summary of these passages: They loved school." in first
    assert first.endswith("The curator's follow-up question: Who loved school?")
    assert "Curator: Who loved school?\nYou: Ann loved her teachers [P1, P9]." in second
    summary = ask_summary.prepare(tagged, EDUCATION, TITLE)
    assert ask_followup.thread(tagged, summary.key) == [
        ask_followup.Turn("Who loved school?", "Ann loved her teachers [P1, P9]."),
        ask_followup.Turn("And why?", "Ann loved her teachers [P1, P9].")]


def test_starting_over_keeps_what_was_paid_for(tagged, fake_model, capsys):  # noqa: F811
    summary_step.run_ask_summary(tagged, Q, TITLE, yes=True)
    followup_step.run_ask_followup(tagged, Q, "Who loved school?", TITLE, yes=True)
    summary = ask_summary.prepare(tagged, EDUCATION, TITLE)
    ask_followup.clear(tagged, summary.key)
    assert ask_followup.thread(tagged, summary.key) == []
    assert ask_summary.saved(tagged, summary) == "They loved school."      # the summary stays
    followup_step.run_ask_followup(tagged, Q, "Who loved school?", TITLE, yes=True)
    assert len(fake_model) == 2                                  # asked again: free
    assert "Already asked; nothing paid for this time." in capsys.readouterr().out
    assert len(ask_followup.thread(tagged, summary.key)) == 1


def test_the_follow_up_asks_about_the_cost_and_is_counted(tagged, fake_model, monkeypatch):  # noqa: F811
    summary_step.run_ask_summary(tagged, Q, TITLE, yes=True)
    asked = []
    monkeypatch.setattr(followup_step, "confirm_or_abort", lambda q, yes=False: asked.append(q))
    followup_step.run_ask_followup(tagged, Q, "Who loved school?", TITLE)
    assert asked[0].startswith("Follow-up on 3 passages with gpt-5.6-luna: about ")
    assert asked[0].endswith(". Go ahead?")
    spent = {e["key"]: e for e in spend_report(tagged)["steps"]}
    assert spent["ask_followup"]["calls"] == 1 and spent["ask"]["calls"] == 1


def test_a_follow_up_estimate_assumes_a_longer_answer_until_one_is_measured(tagged, fake_model):  # noqa: F811
    summary_step.run_ask_summary(tagged, Q, TITLE, yes=True)
    summary = ask_summary.prepare(tagged, EDUCATION, TITLE)
    f = ask_followup.prepare(tagged, summary, "They loved school.", "")
    tokens_in = (len(f.instructions) + len(f.user_content)) // 4
    assert ask_followup.estimate(tagged, f).tokens == tokens_in + 1200


def test_answers_point_at_passages_that_exist():
    assert ask_followup.sources("Ann [P3, P1] and Bob [P3]; also P12 and HP2.", 5) == [3, 1]


def test_the_prompt_asks_for_sources_and_owns_up_to_what_it_did_not_read():
    from importlib import resources
    text = (resources.files("transcript_toolkit") / "defaults" / "prompts"
            / "ask_followup.md").read_text()
    assert "[P3]" in text and "Never guess anyone's gender from a name" in text
    assert "you read only the clearest of them" in text
    assert "You cannot search the collection" in text


def test_a_project_made_before_follow_ups_gets_them(tagged):
    (tagged.prompts_dir / "ask_followup.md").unlink()
    path = tagged.advanced_dir / "ask.yaml"
    path.write_text(path.read_text().split("# --- follow-up")[0])
    assert ask_summary.add_missing_files(tagged) == ["advanced/ask.yaml (new settings)",
                                                     "prompts/ask_followup.md"]
    assert "followup_expected_output_tokens: 1200" in path.read_text()
