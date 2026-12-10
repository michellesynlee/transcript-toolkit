"""The Ask page, driven the way a user drives it, on the collection in test_ask.py."""
import asyncio
import re

import pytest
from nicegui import ui
from nicegui.testing import User
from test_ask import A1, imported, tagged  # noqa: F401  (fixtures)

from transcript_toolkit.app.context import CONTEXT
from transcript_toolkit.app.pages.ask import marked, view_href
from transcript_toolkit.core.ask import Question, Row


async def choose(user: User, marker: str, value) -> None:
    """Pick from a select or toggle, then let the page redraw, as a person would."""
    for element in user.find(marker=marker).elements:
        element.set_value(value)
    await asyncio.sleep(0.2)


async def type_into(user: User, marker: str, text: str) -> None:
    user.find(marker=marker).type(text)
    await asyncio.sleep(0.05)


def table_html(user: User) -> str:
    """Everything in the results table: the harness sees elements, not a table's cells."""
    return " ".join(str(v) for t in user.find(ui.table).elements for r in t.rows for v in r.values())


def table_text(user: User) -> str:
    """The table as it reads, without the marks on the words it was found by."""
    return re.sub(r"<[^>]+>", "", table_html(user))


async def click_row(user: User, i: int) -> None:
    user.find(ui.table).trigger("rowClick", [{}, {"_id": i}, i])
    await asyncio.sleep(0.2)


@pytest.fixture
def open_tagged(tagged, monkeypatch):  # noqa: F811
    monkeypatch.setattr(CONTEXT, "project", tagged)
    return tagged


@pytest.fixture
def open_imported(imported, monkeypatch):  # noqa: F811
    monkeypatch.setattr(CONTEXT, "project", imported)
    return imported


# --- quick questions --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_ask_is_last_in_the_navigation_and_opens_on_quick_questions(user: User, open_tagged):
    from transcript_toolkit.app.pages.common import NAV
    assert NAV[-1] == ("/ask", "Ask")
    await user.open("/ask")
    await user.should_see("Choose a question")


@pytest.mark.asyncio
async def test_a_quick_question_is_filled_in_its_own_sentence(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who talks about…")
    await user.should_see("Who talks about")
    await choose(user, "ask-blank-0", "Education")
    user.find(marker="ask").click()
    await user.should_see("Who talks about Education?")
    assert "Ann" in table_text(user) and "Bob" not in table_text(user)


@pytest.mark.asyncio
async def test_an_empty_blank_is_refused_not_guessed(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who says the words…")
    user.find(marker="ask").click()
    await user.should_see("Fill in every blank first.")


@pytest.mark.asyncio
async def test_before_tagging_it_says_what_to_run(user: User, open_imported):
    await user.open("/ask")
    await user.should_see("more once you run")
    await choose(user, "ask-quick", "Who says the words…")
    await type_into(user, "ask-blank-0", "school")
    user.find(marker="ask").click()
    await user.should_see("Who says “school”?")
    text = table_text(user)
    assert "I loved school and my teachers." in text
    assert "Tell me about school." not in text                # the interviewer, toggled off


# --- the builder ------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_builder_joins_rows_with_or(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-mode", "build")
    await type_into(user, "ask-words-0", "school")
    user.find("or…").click()
    await asyncio.sleep(0.2)
    await type_into(user, "ask-words-1", "Kenya")
    user.find(marker="ask").click()
    await user.should_see('Find clips where words contains "school" or words contains "Kenya" '
                          '(narrators)')
    text = table_text(user)
    assert f"{A1}_0001" in text and f"{A1}_0002" in text


@pytest.mark.asyncio
async def test_words_offer_more_than_contains(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-mode", "build")
    await choose(user, "ask-condition-0", "contains_any")
    await type_into(user, "ask-words-0", "Kenya, election")
    user.find(marker="ask").click()
    await user.should_see('Find clips where words contains any of "Kenya", "election" '
                          '(narrators)')


# --- from an answer back to the transcript ----------------------------------------------------

@pytest.mark.asyncio
async def test_a_clip_opens_in_its_transcript(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-mode", "build")
    await type_into(user, "ask-words-0", "Kenya")
    user.find(marker="ask").click()
    await asyncio.sleep(0.2)
    await click_row(user, 0)
    await user.should_see(A1)                                   # the session it is in
    await user.should_see("Tell me about school.")              # the rest of the transcript
    passage = user.find(marker="ask-passage").elements
    assert len(passage) == 1 and "<mark" in passage.pop().content


@pytest.mark.asyncio
async def test_an_interview_opens_into_its_clips_and_back(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who mostly talks about…")
    await choose(user, "ask-blank-0", "Work")
    user.find(marker="ask").click()
    await user.should_see("Which interviews are mostly about Work?")
    await click_row(user, 0)
    await user.should_see(marker="ask-back")
    await user.should_see("Find clips where interview is alpha (narrators)")
    user.find(marker="ask-back").click()
    await user.should_see("Which interviews are mostly about Work?")


def test_marking_escapes_the_transcript():
    assert marked("<b>School</b> days", [("school", False)]) == \
        '&lt;b&gt;<mark class="tk-found">School</mark>&lt;/b&gt; days'


@pytest.mark.asyncio
async def test_the_new_tab_view_shows_the_whole_answer(user: User, open_tagged):
    q = Question("find", "clips", (Row("topic:main", "might_talk_about", ("Education",)),))
    await user.open(view_href(q))
    await user.should_see("Find clips where topic might be Education (narrators)")
    await user.should_see("3 clips across 2 interviews; 2 clearly about it, 1 possibly.")
    await user.should_see("Education mattered to my family.")   # the whole text, in a card
    await user.should_see("possible match")
    user.find(marker="ask-card-0").trigger("click")
    await asyncio.sleep(0.2)
    await user.should_see(marker="ask-passage")


@pytest.mark.asyncio
async def test_typing_a_word_into_a_topic_blank_searches_for_it(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who talks about…")
    await user.should_see("type any word to search the transcripts")
    user.find(marker="ask-blank-0").trigger("inputValue", "ELECTION")
    user.find(marker="ask").click()
    await user.should_see("Who talks about “ELECTION”?")
    assert "Ann" in table_text(user) and "Bob" not in table_text(user)


@pytest.mark.asyncio
async def test_typing_a_topic_name_in_any_case_picks_the_topic(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who talks about…")
    user.find(marker="ask-blank-0").trigger("inputValue", "family")
    user.find(marker="ask").click()
    await user.should_see("Who talks about Family?")
    assert "Bob" in table_text(user)


@pytest.mark.asyncio
async def test_the_words_searched_for_are_highlighted_in_the_answer(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who says the words…")
    await type_into(user, "ask-blank-0", "SCHOOL")
    user.find(marker="ask").click()
    await user.should_see("Who says “SCHOOL”?")
    assert '<mark class="tk-found">school</mark>' in table_html(user)


@pytest.mark.asyncio
async def test_and_in_the_new_tab(user: User, open_tagged):
    q = Question("find", "clips", (Row("words", "contains_any", ("Kenya", "election")),))
    await user.open(view_href(q))
    texts = [e.content for e in user.find(marker="ask-card-text-0").elements]
    assert texts and '<mark class="tk-found">' in texts[0]


@pytest.mark.asyncio
async def test_a_topic_answer_marks_nothing(user: User, open_tagged):
    q = Question("find", "clips", (Row("topic:main", "talks_about", ("Education",)),))
    await user.open(view_href(q))
    await user.should_see("2 clips across 1 interview.")
    assert all("<mark" not in e.content for e in user.find(marker="ask-card-text-0").elements)


# --- the AI summary ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_summary_button_says_what_it_costs_and_runs_the_real_command(
        user: User, open_tagged, monkeypatch):
    import sys

    from transcript_toolkit.app import jobs
    monkeypatch.setattr(CONTEXT, "jobs", jobs.JobManager())
    monkeypatch.setattr(jobs, "CHILD_COMMAND", [
        sys.executable, "-u", "-c", "import sys; print('RAN', ' '.join(sys.argv[1:]))"])
    await user.open("/ask")
    await choose(user, "ask-mode", "build")
    await choose(user, "ask-field-0", "topic:main")
    await choose(user, "ask-condition-0", "might_talk_about")
    await choose(user, "ask-value-0-0", "Education")
    user.find(marker="ask").click()
    await asyncio.sleep(0.2)
    button = user.find(marker="ask-summary").elements.pop()
    assert button.props["label"].startswith("Read AI summary (about ")
    assert "$" in button.props["label"]
    user.find(marker="ask-summary").click()
    await asyncio.sleep(1.5)
    job = CONTEXT.jobs.current
    assert job is not None and job.command.startswith("toolkit ask summarize --question ")
    assert "--yes" not in job.command                    # the CLI asks about the money


@pytest.mark.asyncio
async def test_a_count_has_a_sentence_and_a_summary_too(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "How often does ___ come up?")
    await choose(user, "ask-blank-0", "Education")
    user.find(marker="ask").click()
    await user.should_see("How often does Education come up?")
    await user.should_see("3 clips across 2 interviews; most in alpha (2).")
    await user.should_see(marker="ask-summary")


@pytest.mark.asyncio
async def test_never_mentions_has_a_sentence_but_nothing_to_summarize(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-quick", "Who never mentions…")
    await choose(user, "ask-blank-0", "Work")
    user.find(marker="ask").click()
    await user.should_see("1 speaker in 1 interview matches.")
    await user.should_not_see(marker="ask-summary")


@pytest.mark.asyncio
async def test_a_saved_summary_shows_with_its_caution(user: User, open_tagged):
    from transcript_toolkit.core import ask_summary
    from transcript_toolkit.core.cache import JsonlAppender

    q = Question("find", "clips", (Row("topic:main", "might_talk_about", ("Education",)),))
    title = "Find clips where topic might be Education (narrators)"
    p = ask_summary.prepare(open_tagged, q, title)
    JsonlAppender(ask_summary.cache_path(open_tagged)).append(
        {"cache_key": p.key, "summary": "Ann loved school.", "ts": "2026-10-22T00:00:00",
         "model": "gpt-5.6-luna", "usage": {"input_tokens": 1, "output_tokens": 1}})
    await user.open(view_href(q))
    await user.should_see("Ann loved school.")
    await user.should_see("AI summary of 3 passages")
    await user.should_see("It can be wrong, or leave things out: read the passages themselves "
                          "before relying on it.")
    await user.should_not_see(marker="ask-summary")           # nothing to pay for


@pytest.mark.asyncio
async def test_nothing_to_summarize_says_so_without_a_button(user: User, open_tagged):
    q = Question("find", "clips", (Row("words", "contains", ("zebra",)),))
    await user.open(view_href(q))
    await user.should_see("Nothing in the transcripts matches this.")
    await user.should_not_see(marker="ask-summary")


def test_marking_marks_whole_words_the_way_they_matched():
    assert marked("Communities, a party", [("community", False), ("art", False)]) == \
        '<mark class="tk-found">Communities</mark>, a party'


def test_a_whole_word_marks_it_and_its_plural_never_a_longer_word():
    assert marked("Mom, moms and a moment", [("mom", True)]) == \
        '<mark class="tk-found">Mom</mark>, <mark class="tk-found">moms</mark> and a moment'
    assert marked("a moment", [("mom", False)]) == 'a <mark class="tk-found">moment</mark>'


@pytest.mark.asyncio
async def test_it_names_the_locations_step_once(user: User, open_imported):
    await user.open("/ask")
    await user.should_see("more once you run Label, Topics, Locations.")


@pytest.mark.asyncio
async def test_after_tagging_it_names_the_move_still_to_run(user: User, open_tagged):
    (open_tagged.outputs_dir / "locations/clip_countries.parquet").unlink()
    await user.open("/ask")
    await user.should_see("1 more once you run “Expand regions into countries” on the "
                          "Locations page.")


# --- reading all, and follow-ups --------------------------------------------------------------

EDUCATION = Question("find", "clips", (Row("topic:main", "might_talk_about", ("Education",)),))
EDUCATION_TITLE = "Find clips where topic might be Education (narrators)"


def _save_summary(project, read_all: bool = False) -> None:
    from transcript_toolkit.core import ask_summary
    from transcript_toolkit.core.cache import JsonlAppender

    p = ask_summary.prepare(project, EDUCATION, EDUCATION_TITLE, read_all=read_all)
    JsonlAppender(ask_summary.cache_path(project)).append(
        {"cache_key": p.key, "summary": "Ann loved school.", "ts": "2026-10-22T00:00:00",
         "model": "gpt-5.6-luna", "usage": {"input_tokens": 1, "output_tokens": 1}})


def _save_followup(project, question: str, answer: str) -> None:
    from transcript_toolkit.core import ask_followup, ask_summary
    from transcript_toolkit.core.cache import JsonlAppender

    summary = ask_summary.prepare(project, EDUCATION, EDUCATION_TITLE)
    f = ask_followup.prepare(project, summary, "Ann loved school.", question)
    JsonlAppender(ask_followup.cache_path(project)).append(
        {"cache_key": f.key, "question": question, "answer": answer, "ts": "2026-10-22T00:00:00",
         "model": "gpt-5.6-luna", "usage": {"input_tokens": 1, "output_tokens": 1}})
    ask_followup.remember(project, summary.key, f.key)


async def _ask_education(user: User) -> None:
    await user.open("/ask")
    await choose(user, "ask-mode", "build")
    await choose(user, "ask-field-0", "topic:main")
    await choose(user, "ask-condition-0", "might_talk_about")
    await choose(user, "ask-value-0-0", "Education")
    user.find(marker="ask").click()
    await asyncio.sleep(0.2)


def _read_at_most(project, n: int) -> None:
    path = project.advanced_dir / "ask.yaml"
    path.write_text(path.read_text().replace("max_clips: 40", f"max_clips: {n}"))


@pytest.mark.asyncio
async def test_more_passages_than_the_clearest_offers_both(user: User, open_tagged):
    _read_at_most(open_tagged, 2)
    await _ask_education(user)
    clearest = user.find(marker="ask-summary").elements.pop()
    every = user.find(marker="ask-summary-all").elements.pop()
    assert clearest.props["label"].startswith("Read the clearest 2 (about ")
    assert every.props["label"].startswith("Read all 3 (about ")
    await user.should_see("A summary reads the clearest 2 of 3 passages unless you choose all")


@pytest.mark.asyncio
async def test_after_the_clearest_reading_all_is_still_offered(user: User, open_tagged):
    _read_at_most(open_tagged, 2)
    _save_summary(open_tagged)
    await _ask_education(user)
    await user.should_see("AI summary of the clearest 2 of 3 passages")
    await user.should_not_see(marker="ask-summary")
    await user.should_see(marker="ask-summary-all")


@pytest.mark.asyncio
async def test_once_all_are_read_that_summary_is_shown_and_nothing_more_offered(
        user: User, open_tagged):
    _read_at_most(open_tagged, 2)
    _save_summary(open_tagged, read_all=True)
    await _ask_education(user)
    await user.should_see("AI summary of all 3 passages")
    await user.should_not_see(marker="ask-summary")
    await user.should_not_see(marker="ask-summary-all")


@pytest.mark.asyncio
async def test_a_follow_up_says_what_it_costs_and_runs_the_real_command(
        user: User, open_tagged, monkeypatch):
    import sys

    from transcript_toolkit.app import jobs
    monkeypatch.setattr(CONTEXT, "jobs", jobs.JobManager())
    monkeypatch.setattr(jobs, "CHILD_COMMAND", [
        sys.executable, "-u", "-c", "import sys; print('RAN', ' '.join(sys.argv[1:]))"])
    _save_summary(open_tagged)
    await _ask_education(user)
    await user.should_see("cannot search the collection")
    button = user.find(marker="ask-followup").elements.pop()
    assert button.props["label"].startswith("Ask (about ") and "$" in button.props["label"]
    user.find(marker="ask-followup").click()                     # nothing typed: refused
    await user.should_see("Type a follow-up question first.")
    assert CONTEXT.jobs.current is None
    await type_into(user, "ask-followup-text", "What were they angry about?")
    user.find(marker="ask-followup").click()
    await asyncio.sleep(1.5)
    job = CONTEXT.jobs.current
    assert job is not None and job.command.startswith("toolkit ask followup --question ")
    assert "What were they angry about?" in job.command and "--yes" not in job.command


@pytest.mark.asyncio
async def test_the_conversation_shows_its_sources_and_can_start_over(user: User, open_tagged):
    _save_summary(open_tagged)
    _save_followup(open_tagged, "Who loved school?", "Ann did [P1].")
    await _ask_education(user)
    await user.should_see("Who loved school?")
    await user.should_see("Ann did [P1].")
    user.find(marker="ask-source-1").click()                     # opens it in its transcript
    await user.should_see(marker="ask-passage")
    user.find(marker="ask-start-over").click()
    await user.should_not_see("Who loved school?")
    await user.should_see("Ann loved school.")                    # the summary stays


@pytest.mark.asyncio
async def test_the_new_tab_shows_the_conversation_without_the_box(user: User, open_tagged):
    _save_summary(open_tagged)
    _save_followup(open_tagged, "Who loved school?", "Ann did [P1].")
    await user.open(view_href(EDUCATION, EDUCATION_TITLE))
    await user.should_see("Ann did [P1].")
    await user.should_not_see(marker="ask-followup")
    await user.should_not_see(marker="ask-start-over")


# --- recent questions -------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_every_question_asked_goes_into_recent(user: User, open_tagged):
    from transcript_toolkit.core import ask_history

    await user.open("/ask")
    await user.should_not_see(marker="ask-recent")               # nothing asked yet
    await _ask_education(user)
    await user.should_see("Recent questions (1)")
    assert [a.title for a in ask_history.recent(open_tagged)] == [EDUCATION_TITLE]


@pytest.mark.asyncio
async def test_a_recent_question_reopens_with_its_summary_and_follow_ups(user: User, open_tagged):
    from transcript_toolkit.core import ask_history

    _save_summary(open_tagged)
    _save_followup(open_tagged, "Who loved school?", "Ann did [P1].")
    ask_history.record(open_tagged, EDUCATION, EDUCATION_TITLE)
    await user.open("/ask")
    user.find(marker="ask-recent").click()
    user.find(marker="ask-recent-0").click()
    await user.should_see("Ann loved school.")
    await user.should_see("Ann did [P1].")


@pytest.mark.asyncio
async def test_removing_a_recent_question_removes_its_follow_ups(user: User, open_tagged):
    from transcript_toolkit.core import ask_history

    _save_summary(open_tagged)
    _save_followup(open_tagged, "Who loved school?", "Ann did [P1].")
    await _ask_education(user)
    await user.should_see("Ann did [P1].")
    user.find(marker="ask-forget-0").click()
    await user.should_not_see("Ann did [P1].")
    await user.should_not_see(marker="ask-recent")
    assert ask_history.recent(open_tagged) == []


@pytest.mark.asyncio
async def test_export_all_downloads_the_questions(user: User, open_tagged):
    await _ask_education(user)
    user.find(marker="ask-recent").click()
    user.find(marker="ask-export-all").click()
    await asyncio.sleep(0.2)
    assert user.download.http_responses                         # an .xlsx went to the browser


@pytest.mark.asyncio
async def test_there_is_no_save_button_any_more(user: User, open_tagged):
    await user.open("/ask")
    await choose(user, "ask-mode", "build")
    await user.should_not_see("Save as a quick question")
