"""Ask page: question the collection with a ready-made question, or by building your own.

Two ways in, kept apart: a quick question is a sentence with blanks you fill in place; the
builder is a filter of rows joined by "and" / "or". Either way the answer is `core/ask.py`
filtering the files the pipeline already wrote: no command runs, nothing is paid for, nothing
in the project changes except a saved question. An answer leads back to its transcript: a
paragraph or clip opens at its place, an interview or speaker opens into its own clips.
Export hands the answer to the browser as a download; it never touches outputs/.
"""
from __future__ import annotations

import html
import io
import json
import re
from datetime import datetime
from urllib.parse import quote

import pandas as pd
from nicegui import ui

from ...core import ask, ask_followup, ask_history, ask_quick, ask_summary
from ...errors import ToolkitError
from ...steps import freshness
from .. import content, theme
from ..context import CONTEXT
from .common import guard, info, launch, run_status, section, shell

HREF = "/ask"
VIEW = "/ask/view"
PREVIEW_ROWS = 50
TEXT_PREVIEW = 300              # characters of a clip's text shown in the preview table

ROLE_CHOICES = {"Narrator": "Narrators", "Interviewer": "Interviewers", "both": "Both"}
# What to run, as the app names it. Expanding regions is a move on the Locations page, and only
# worth naming once the tagging before it is done.
NEEDS_WORDS = {"import": "Import", "label": "Label", "topics tag": "Topics",
               "locations tag": "Locations",
               "locations map": "“Expand regions into countries” on the Locations page"}
MATCH_HELP = ("Clear: the clip is about it (the top topic score).\n"
              "Possible: it may touch on it (a score between zero and the top).")
MODES = {"quick": "Quick question", "build": "Build your own"}
FOUND_BY_WORDS = ("contains", "contains_any", "contains_all", "whole_word", "whole_word_any")


def _blank_row(join: str = "and") -> dict:
    return {"field": "", "condition": "", "values": [], "join": join}


def ask_page() -> None:
    with shell(HREF):
        if CONTEXT.project is None:
            return
        project = CONTEXT.require_project()
        section("Ask", "Ask questions about your interviews. Nothing here costs anything or "
                       "changes your project.")
        if not project.paragraphs_path.exists():
            ui.label("Import transcripts first: questions are answered from them.") \
                .classes("text-sm opacity-70")
            return
        try:
            fields = ask.fields(project)
        except ToolkitError as e:
            guard(e)
            return
        _Asker(project, fields).draw()


class _Asker:
    """The page: a mode switch, the quick question or the builder, and the answer under both."""

    def __init__(self, project, fields: dict[str, ask.Field]):
        self.project = project
        self.fields = fields
        self.clipped = freshness.wrote_its_results(project, "clip")
        self.mode = "quick"
        self.quick: ask_quick.Quick | None = None      # the chosen quick question
        self.blanks: list[str] = []                     # what has been filled into it
        self.state = {"verb": "find", "subject": "clips" if self.clipped else "paragraphs",
                      "roles": ["Narrator"], "rows": [_blank_row()], "groups": []}
        self.results = _Results(project, fields, on_asked=self.asked)
        self.recent_open = False

    def draw(self) -> None:
        self.recent = ui.refreshable(self._recent)
        self.recent()
        ui.toggle(MODES, value=self.mode, on_change=lambda e: self.switch(e.value)) \
            .props("no-caps").mark("ask-mode")
        self.panel = ui.refreshable(self._panel)
        self.normalise()
        self.panel()
        self.results.draw()

    # --- recent questions ---------------------------------------------------------------------

    def _recent(self) -> None:
        """Every question asked here, newest first, folded away until it is wanted."""
        kept = ask_history.recent(self.project)
        if not kept:
            return
        with ui.expansion(f"Recent questions ({len(kept)})", icon="history",
                          value=self.recent_open,
                          on_value_change=lambda e: setattr(self, "recent_open", e.value)) \
                .classes("w-full").props("dense").mark("ask-recent"):
            for i, a in enumerate(kept):
                with ui.row().classes("w-full items-center gap-1 no-wrap"):
                    ui.button(a.title, on_click=lambda _, a=a: self.results.ask(a.question,
                                                                                title=a.title)) \
                        .props("flat dense no-caps align=left").classes("flex-1 min-w-0") \
                        .mark(f"ask-recent-{i}")
                    ui.label(_when(a.asked)).classes("text-xs opacity-60 shrink-0")
                    ui.button(icon="close", on_click=lambda _, a=a: self.forget(a.question)) \
                        .props("flat round dense size=sm") \
                        .tooltip("Remove this question and its follow-ups") \
                        .mark(f"ask-forget-{i}")
            ui.button("Export all", icon="download",
                      on_click=lambda: download(ask_history.export(self.project),
                                                "ask_questions.xlsx")) \
                .props("flat dense no-caps").mark("ask-export-all")

    def asked(self) -> None:
        self.recent.refresh()

    def forget(self, question: ask.Question) -> None:
        try:
            ask_history.forget(self.project, question)
        except ToolkitError as e:
            guard(e)
            return
        self.recent.refresh()
        self.results.body.refresh()                     # its follow-ups, if it is showing

    def switch(self, mode: str) -> None:
        self.mode = mode
        self.panel.refresh()

    def _panel(self) -> None:
        if self.mode == "quick":
            self._quick_panel()
        else:
            self._builder()

    # --- quick questions ----------------------------------------------------------------------

    def _quick_panel(self) -> None:
        offered = [(k, ask_quick.resolve(k, self.fields)) for k in ask_quick.builtin()]
        ready = {k.button: k for k, q in offered if q is not None}
        with ui.card().classes("w-full gap-3"):
            ui.select(list(ready), value=self.quick.button if self.quick else None,
                      label="Choose a question",
                      on_change=lambda e: self.choose(ready.get(e.value))) \
                .props("outlined").classes("w-full max-w-md").mark("ask-quick")
            waiting = len(offered) - len(ready)
            if waiting:
                ui.label(f"{waiting} more once you run " + ", ".join(self.missing()) + ".") \
                    .classes("text-xs opacity-60")
            if self.quick is not None:
                self._sentence()

    def choose(self, quick: ask_quick.Quick | None) -> None:
        self.quick = quick
        self.blanks = [""] * (ask_quick.blanks(quick.question) if quick else 0)
        self.panel.refresh()

    def _sentence(self) -> None:
        """The chosen question with its blanks as boxes in the sentence itself."""
        q = ask_quick.resolve(self.quick, self.fields)
        blank_fields = [r.field for r in (*q.rows, *q.groups)
                        for v in r.values if v == ask_quick.BLANK]
        parts = self.quick.asks.split("{}")
        typeable = any(k.startswith(ask_quick.TYPEABLE) for k in blank_fields)
        with ui.row().classes("items-center gap-2 flex-wrap text-lg"):
            for i, part in enumerate(parts):
                if part.strip():
                    ui.label(part.strip())
                if i < len(blank_fields):
                    self._blank(i, blank_fields[i])
            ui.button("Ask", icon="search", on_click=self.ask_quick) \
                .props("color=primary").mark("ask")
        if typeable:
            ui.label("Pick from the list, or type any word to search the transcripts for it. "
                     "Separate several with commas: any of them will do.") \
                .classes("text-xs opacity-60")

    def _blank(self, i: int, key: str) -> None:
        f = self.fields[key]

        def fill(e) -> None:
            self.blanks[i] = e.value or ""

        if not f.values:
            box = ui.input(placeholder=f.title, value=self.blanks[i], on_change=fill)
        elif key.startswith(ask_quick.TYPEABLE):
            # Typing is enough: what is in the box when Ask is clicked counts, Enter or not.
            # Picking from the list clears the typed text afterwards, so empty text is ignored.
            def typing(e) -> None:
                if e.args:
                    self.blanks[i] = e.args

            box = ui.select(list(f.values), value=self.blanks[i] or None, with_input=True,
                            new_value_mode="add-unique", on_change=fill)
            box.on("input-value", typing)
        else:
            box = ui.select(list(f.values), value=self.blanks[i] or None, with_input=True,
                            on_change=fill)
        box.props("dense outlined").classes("min-w-40").mark(f"ask-blank-{i}")

    def ask_quick(self) -> None:
        if any(not v.strip() for v in self.blanks):
            guard(ToolkitError("Fill in every blank first."))
            return
        try:
            filled = ask_quick.fill(ask_quick.resolve(self.quick, self.fields), self.blanks)
            q = ask_quick.typed_as_words(filled, self.fields)
        except ToolkitError as e:
            guard(e)
            return
        self.results.ask(q, title=self.quick.asks.format(*self.shown_blanks()))

    def shown_blanks(self) -> list[str]:
        """The blanks as the question should read: a topic by its own name, a word typed in its
        place in quotes, so the two cannot be mistaken for each other."""
        q = ask_quick.resolve(self.quick, self.fields)
        keys = [r.field for r in (*q.rows, *q.groups) for v in r.values if v == ask_quick.BLANK]
        shown = []
        for key, v in zip(keys, self.blanks):
            names = {n.casefold(): n for n in self.fields[key].values}
            if key.startswith(ask_quick.TYPEABLE):
                shown.append(names.get(v.casefold(), f"“{v}”"))
            else:
                shown.append(names.get(v.casefold(), v))
        return shown

    # --- the builder --------------------------------------------------------------------------

    def _builder(self) -> None:
        s = self.state
        with ui.card().classes("w-full gap-2"):
            with ui.row().classes("items-center gap-2 flex-wrap"):
                ui.select(dict(ask.VERBS), value=s["verb"],
                          on_change=lambda e: self.set("verb", e.value)).props("dense outlined")
                ui.select({k: k for k in self.subjects()}, value=s["subject"],
                          on_change=lambda e: self.set("subject", e.value)) \
                    .props("dense outlined")
                ui.label("where").classes("text-sm")
            for i, row in enumerate(s["rows"]):
                self._row_editor(s["rows"], i, row, joinable=i > 0)
            with ui.row().classes("items-center gap-2"):
                ui.button("and…", icon="add", on_click=lambda: self.add("rows", "and")) \
                    .props("flat dense no-caps")
                ui.button("or…", icon="add", on_click=lambda: self.add("rows", "or")) \
                    .props("flat dense no-caps")
                info("“and” narrows: both must be true. “or” widens: either will do.\n"
                     "“A and B or C” means (A and B) or C.\n\n"
                     "Words match from their start, in any case: “art” finds “artist” but not "
                     "“party”; “communit” finds “community” and “communities”. "
                     "“Contains the whole word” matches the word and its plural, and nothing "
                     "longer: “mom” finds “mom” and “moms” but not “moment”.")
            if s["verb"] == "compare":
                ui.label("Compare these groups (one column each):").classes("text-sm mt-2")
                for i, row in enumerate(s["groups"]):
                    self._row_editor(s["groups"], i, row, joinable=False,
                                     prefix="vs" if i else "")
                ui.button("another group", icon="add", on_click=lambda: self.add("groups")) \
                    .props("flat dense no-caps")
            with ui.row().classes("items-center gap-2 mt-2"):
                ui.label("Speakers:").classes("text-sm")
                ui.toggle(ROLE_CHOICES, value=self.role_choice(),
                          on_change=lambda e: self.set_roles(e.value)).props("dense no-caps")
            if self.missing():
                ui.label("More to ask about after you run: " + ", ".join(self.missing())) \
                    .classes("text-xs opacity-60")
            with ui.row().classes("gap-2"):
                ui.button("Ask", icon="search", on_click=self.ask_built) \
                    .props("color=primary").mark("ask")

    def _row_editor(self, rows: list, i: int, row: dict, joinable: bool, prefix: str = "") -> None:
        options = self.field_options()
        with ui.row().classes("items-center gap-2 flex-wrap"):
            if joinable:
                ui.select({"and": "and", "or": "or"}, value=row["join"],
                          on_change=lambda e, r=row: r.__setitem__("join", e.value)) \
                    .props("dense borderless").classes("w-14").mark(f"ask-join-{i}")
            elif prefix:
                ui.label(prefix).classes("text-sm w-14")
            ui.select(options, value=row["field"] or None,
                      on_change=lambda e, r=row: self.set_row(r, "field", e.value)) \
                .props("dense outlined").classes("min-w-32").mark(f"ask-field-{i}")
            f = self.fields.get(row["field"])
            if f is None:
                return
            conds = {c: ask.CONDITIONS[c].words for c in f.conditions_for(self.state["subject"])}
            ui.select(conds, value=row["condition"] or None,
                      on_change=lambda e, r=row: self.set_row(r, "condition", e.value)) \
                .props("dense outlined").mark(f"ask-condition-{i}")
            self._values_editor(row, f, i)
            if len(rows) > 1:
                ui.button(icon="close", on_click=lambda _, rs=rows, k=i: self.remove(rs, k)) \
                    .props("flat round dense size=sm")

    def _values_editor(self, row: dict, f: ask.Field, i: int) -> None:
        want = ask.CONDITIONS[row["condition"]].n_values if row["condition"] else "one"
        if want == "text":
            ui.input(placeholder="words to look for", value=(row["values"] or [""])[0],
                     on_change=lambda e, r=row: r.__setitem__("values", [e.value])) \
                .props("dense outlined").classes("min-w-48").mark(f"ask-words-{i}")
        elif want == "texts":
            ui.input(placeholder="words, separated by commas", value=", ".join(row["values"]),
                     on_change=lambda e, r=row: r.__setitem__(
                         "values", [w.strip() for w in (e.value or "").split(",") if w.strip()])) \
                .props("dense outlined").classes("min-w-64").mark(f"ask-words-{i}")
        elif want == "some":
            ui.select(list(f.values), multiple=True, value=list(row["values"]),
                      on_change=lambda e, r=row: r.__setitem__("values", list(e.value or []))) \
                .props("dense outlined use-chips").classes("min-w-48")
        else:
            for k in range(2 if want == "two" else 1):
                if k:
                    ui.label("alongside").classes("text-sm")
                ui.select(list(f.values), value=(row["values"][k] or None)
                          if k < len(row["values"]) else None, with_input=True,
                          on_change=lambda e, r=row, k=k: self.set_value(r, k, e.value)) \
                    .props("dense outlined").classes("min-w-40").mark(f"ask-value-{i}-{k}")

    def subjects(self) -> list[str]:
        return [s for s in ask.VERB_SUBJECTS[self.state["verb"]]
                if s != "clips" or self.clipped]

    def field_options(self) -> dict[str, str]:
        subject = self.state["subject"]
        return {k: f.title for k, f in self.fields.items()
                if f.available and subject in f.subjects and f.conditions_for(subject)}

    def missing(self) -> list[str]:
        needs = {f.needs for f in self.fields.values() if not f.available}
        if not any(k.startswith("topic:") for k in self.fields):    # no topic list yet at all
            needs.add("topics tag")
        if "locations tag" in needs:
            needs.discard("locations map")
        return [NEEDS_WORDS.get(n, n) for n in NEEDS_WORDS if n in needs]

    def role_choice(self) -> str:
        roles = self.state["roles"]
        return "both" if len(roles) > 1 else roles[0]

    def set(self, key: str, value) -> None:
        self.state[key] = value
        self.normalise()
        self.panel.refresh()

    def set_roles(self, choice: str) -> None:
        self.state["roles"] = ["Narrator", "Interviewer"] if choice == "both" else [choice]

    def set_row(self, row: dict, key: str, value) -> None:
        row[key] = value
        if key == "field":
            row["condition"], row["values"] = "", []
        self.normalise()
        self.panel.refresh()

    def set_value(self, row: dict, k: int, value) -> None:
        while len(row["values"]) <= k:
            row["values"].append("")
        row["values"][k] = value or ""

    def add(self, key: str, join: str = "and") -> None:
        self.state[key].append(_blank_row(join))
        self.normalise()
        self.panel.refresh()

    def remove(self, rows: list, k: int) -> None:
        del rows[k]
        self.panel.refresh()

    def normalise(self) -> None:
        """Make every choice one the current verb and subject allow, keeping what still fits."""
        s = self.state
        if s["subject"] not in self.subjects():
            s["subject"] = self.subjects()[0]
        if s["verb"] == "compare":
            while len(s["groups"]) < 2:
                s["groups"].append(_blank_row())
        else:
            s["groups"] = []
        options = self.field_options()
        for row in (*s["rows"], *s["groups"]):
            if row["field"] not in options:
                row["field"] = next(iter(options), "")
                row["condition"], row["values"] = "", []
            f = self.fields.get(row["field"])
            if f is None:
                continue
            conds = f.conditions_for(s["subject"])
            if row["condition"] not in conds:
                row["condition"] = conds[0]
            want = ask.CONDITIONS[row["condition"]].n_values
            n = {"one": 1, "text": 1, "two": 2}.get(want)
            free = want in ("text", "texts")
            vals = [v for v in row["values"] if free or v in f.values or v == ""]
            row["values"] = (vals + [""] * 2)[:n] if n else vals

    def built(self) -> ask.Question:
        s = self.state
        if any(not v for row in (*s["rows"], *s["groups"]) for v in row["values"] or [""]):
            raise ToolkitError("Pick something for every box first.")
        return ask_quick.question_from(s)

    def ask_built(self) -> None:
        try:
            q = self.built()
        except ToolkitError as e:
            guard(e)
            return
        self.results.ask(q)


class _Results:
    """An answer, and the trail of answers opened up from it. Shared by the page and the view."""

    def __init__(self, project, fields: dict[str, ask.Field], preview: bool = True,
                 on_asked=None):
        self.project = project
        self.fields = fields
        self.preview = preview          # the page shows the first rows; the view shows them all
        self.on_asked = on_asked        # told after a new question (not one opened up) is asked
        self.trail: list[tuple[ask.Question, pd.DataFrame, str]] = []

    def draw(self) -> None:
        self.dialog = ui.dialog()
        self.body = ui.refreshable(self._body)
        self.body()

    def ask(self, q: ask.Question, keep_trail: bool = False, title: str = "") -> None:
        """`title`: how the question reads, when it is a quick question the user typed into
        (its words no longer match the quick question it came from)."""
        try:
            df = ask.answer(self.project, q)
        except ToolkitError as e:
            guard(e)
            return
        if not keep_trail:
            self.trail = []
        if not title:
            title = ask_quick.wording(q, ask_quick.builtin(), self.fields)
        self.trail.append((q, df, title))
        if not keep_trail and self.on_asked:
            ask_history.record(self.project, q, title)
            self.on_asked()
        self.body.refresh()

    def back(self) -> None:
        self.trail.pop()
        self.body.refresh()

    def _body(self) -> None:
        if not self.trail:
            return
        q, df, title = self.trail[-1]
        with ui.card().classes("w-full gap-2"):
            if len(self.trail) > 1:
                ui.button("Back", icon="arrow_back", on_click=self.back) \
                    .props("flat dense no-caps").mark("ask-back")
            ui.label(title).classes("text-lg font-medium")
            with ui.row().classes("items-center gap-2"):
                ui.label(ask_summary.at_a_glance(q, df)).classes("text-sm").mark("ask-glance")
                if "match" in df.columns and (df["match"] == "possible").any():
                    info(MATCH_HELP)
            self._summary(q, df, title)
            with ui.row().classes("gap-2"):
                if self.preview:
                    ui.button("Open in new tab", icon="open_in_new",
                              on_click=lambda: ui.navigate.to(view_href(q, title), new_tab=True)) \
                        .props("flat dense no-caps")
                export_button(df)
            if df.empty:                                # the sentence above has said so
                return
            if q.verb != "compare":
                ui.label("Click a row to read it in its transcript."
                         if "clip" in df.columns or "paragraph" in df.columns
                         else "Click a row to see its clips.").classes("text-xs opacity-60")
            def open_row(i: int) -> None:
                self.open(df.iloc[i].to_dict(), q)

            clickable = q.verb != "compare"
            found = found_words(q)
            if self.preview or "text" not in df.columns:
                t = results_table(df.head(PREVIEW_ROWS) if self.preview else df,
                                  clip_text=TEXT_PREVIEW, found=found)
                if clickable:
                    t.classes("cursor-pointer")
                    t.on("rowClick", lambda e: open_row(int(e.args[1]["_id"])))
            else:
                results_cards(df, open_row, found)
            if self.preview and len(df) > PREVIEW_ROWS:
                ui.label(f"Showing the first {PREVIEW_ROWS} of {len(df)}. Open in new tab to "
                         f"see them all.").classes("text-xs opacity-60")

    def _summary(self, q: ask.Question, df: pd.DataFrame, title: str) -> None:
        """What the passages behind the answer say: the saved summary when this was asked
        before, with its follow-up conversation, else the buttons that pay for one. When there
        are more passages than a summary reads by default, reading them all is offered too.
        Nothing when there is nothing to read."""
        if df.empty or not ask_summary.has_positive(q):
            return
        try:
            ask_summary.add_missing_files(self.project)
            clearest, every = ask_summary.choices(self.project, q, title, df)
        except ToolkitError as e:
            ui.label(f"No AI summary: {e}").classes("text-xs opacity-60")
            return
        if clearest.material.n_read == 0:
            return
        said = {p.key: ask_summary.saved(self.project, p) for p in (clearest, every) if p}
        chosen = next((p for p in (every, clearest) if p and said[p.key]), None)
        question_json = json.dumps(ask_quick.question_to(q))
        if chosen:
            summary_card(said[chosen.key], chosen)
            self._followups(chosen, said[chosen.key], q, question_json, title)
        if not self.preview:                            # the new tab only shows what is saved
            return
        offers = [p for p in (clearest, every) if p and not said[p.key]
                  and not (chosen and chosen.read_all)]     # all read: nothing more to offer
        if not offers:
            return
        with ui.row().classes("gap-2"):
            for p in offers:
                cost = ask_summary.describe(ask_summary.estimate(self.project, p))
                words = ("Read AI summary" if every is None else
                         f"Read all {p.material.n_read}" if p.read_all else
                         f"Read the clearest {p.material.n_read}")
                argv = content.ask_summary_argv(question_json, title, read_all=p.read_all)
                ui.button(f"{words} ({cost})", icon="auto_awesome",
                          on_click=lambda _, a=argv: launch(content.ASK_SUMMARY_TITLE, a, HREF)) \
                    .props("outline dense no-caps") \
                    .mark("ask-summary-all" if p.read_all else "ask-summary")
        if every and not chosen:
            ui.label(f"A summary reads the clearest {clearest.material.n_read} of "
                     f"{clearest.material.n_found} passages unless you choose all of them.") \
                .classes("text-xs opacity-60")
        run_status(titles=[content.ASK_SUMMARY_TITLE], on_finished=self.body.refresh)

    def _followups(self, summary: ask_summary.Prepared, said: str, q: ask.Question,
                   question_json: str, title: str) -> None:
        """The conversation under a summary, each answer with the passages it points at, and
        (on the page, not the new tab) the box that asks the next question."""
        turns = ask_followup.thread(self.project, summary.key)
        found = summary.found
        for i, t in enumerate(turns):
            with ui.column().classes("w-full gap-1 pl-3 border-l-2").mark(f"ask-turn-{i}"):
                ui.label(t.question).classes("text-sm font-medium")
                ui.label(t.answer).classes("text-sm")
                cited = ask_followup.sources(t.answer, len(found))
                if cited:
                    with ui.row().classes("gap-1 items-center"):
                        ui.label("Read:").classes("text-xs opacity-60")
                        for n in cited:
                            row = found.iloc[n - 1].to_dict()
                            ui.button(f"P{n} · {source_name(row)}",
                                      on_click=lambda _, r=row: self.show_transcript(r, q)) \
                                .props("flat dense no-caps size=sm").mark(f"ask-source-{n}")
        if not self.preview:
            return
        if turns:
            ui.button("Start over", icon="restart_alt",
                      on_click=lambda: self._start_over(summary.key)) \
                .props("flat dense no-caps").mark("ask-start-over")
        cost = ask_summary.describe(ask_followup.estimate(
            self.project, ask_followup.prepare(self.project, summary, said, "")))

        async def ask_it() -> None:
            text = (box.value or "").strip()
            if not text:
                ui.notify("Type a follow-up question first.")
                return
            await launch(content.ASK_FOLLOWUP_TITLE,
                         content.ask_followup_argv(question_json, title, text,
                                                   read_all=summary.read_all), HREF)

        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            box = ui.input(placeholder=FOLLOWUP_PLACEHOLDER).classes("flex-1") \
                .on("keydown.enter", ask_it).mark("ask-followup-text")
            ui.button(f"Ask ({cost})", icon="send", on_click=ask_it) \
                .props("outline dense no-caps").mark("ask-followup")
        ui.label(FOLLOWUP_HINT).classes("text-xs opacity-60")
        run_status(titles=[content.ASK_FOLLOWUP_TITLE], on_finished=self.body.refresh)

    def _start_over(self, summary_key: str) -> None:
        ask_followup.clear(self.project, summary_key)
        self.body.refresh()

    def open(self, result: dict, q: ask.Question) -> None:
        if "clip" in result or "paragraph" in result:
            self.show_transcript(result, q)
        else:
            self.ask(ask.narrow(self.project, q, result), keep_trail=True)

    def show_transcript(self, result: dict, q: ask.Question) -> None:
        p = ask.passage(self.project, result)
        words = found_words(q).get("text", [])
        self.dialog.clear()
        with self.dialog, ui.card().classes("w-full max-w-3xl gap-1"):
            with ui.row().classes("w-full items-center"):
                ui.label(p.session).classes("text-lg font-medium flex-1")
                ui.button(icon="close", on_click=self.dialog.close).props("flat round dense")
            if result.get("label"):
                ui.label(str(result["label"])).classes("text-sm opacity-70")
            with ui.scroll_area().classes("w-full").style("height: 70vh"):
                for r in p.transcript.itertuples():
                    inside = p.first <= r.paragraph <= p.last
                    with ui.row().classes("w-full gap-2 px-2 py-1 rounded no-wrap"
                                          + (f" {theme.FOUND}" if inside else "")) \
                            .props(f"id=ask-p{r.paragraph}"):
                        ui.label(f"{r.time} {r.speaker}".strip()) \
                            .classes("text-xs opacity-60 w-28 shrink-0")
                        text = ui.html(marked(r.text, words if inside else []), sanitize=False) \
                            .classes("text-sm")
                        if inside:
                            text.mark("ask-passage")
        self.dialog.open()
        ui.run_javascript(f"setTimeout(() => document.getElementById('ask-p{p.first}')"
                          f"?.scrollIntoView({{block: 'center'}}), 100)")


# --- shared helpers ---------------------------------------------------------------------------

CAUTION = ("This is an AI's reading of the passages below. It can be wrong, or leave things "
           "out: read the passages themselves before relying on it.")


FOLLOWUP_PLACEHOLDER = "Ask a follow-up about these passages, e.g. what were those few angry about?"
FOLLOWUP_HINT = ("The AI answers from the passages the summary read and cannot search the "
                 "collection: for other people or subjects, ask a new question above.")


def summary_card(summary: str, p: ask_summary.Prepared) -> None:
    with ui.card().classes(f"w-full gap-1 {theme.NOTE}").mark("ask-summary-card"):
        ui.label(f"AI summary of {ask_summary.read_words(p)}") \
            .classes("text-xs font-medium opacity-70")
        ui.label(summary).classes("text-base")
        ui.label(CAUTION).classes("text-xs opacity-70")


def source_name(row: dict) -> str:
    """A passage as a follow-up answer's link names it: who, where, and what it is about."""
    parts = [row.get("speaker"), row.get("interview"), row.get("label")]
    return " · ".join(str(v) for v in parts if v and not pd.isna(v))


def marked(text: str, words: list[tuple[str, bool]]) -> str:
    """The text, escaped, with the words it was found by marked: matched the way the search
    matched them (core/ask.word_pattern), each whole word marked. `words` are (word, whole)
    pairs: a whole-word search marks the word and its plural, never a longer word."""
    out = html.escape(str(text))
    for w, whole in sorted({p for p in words if p[0]}, key=lambda p: len(p[0]), reverse=True):
        pattern = ask.word_pattern(html.escape(w), whole) + ("" if whole else r"\w*")
        out = re.sub(rf"({pattern})", rf'<mark class="{theme.FOUND}">\1</mark>', out,
                     flags=re.IGNORECASE)
    return out


def found_words(q: ask.Question) -> dict[str, list[tuple[str, bool]]]:
    """The words a question looked for, by the answer column they were found in, each with
    whether it was looked for as a whole word."""
    column = {"words": "text", "label": "label"}
    found: dict[str, list[tuple[str, bool]]] = {}
    for r in (*q.rows, *q.groups):
        if r.field in column and r.condition in FOUND_BY_WORDS:
            whole = r.condition in ask.WHOLE_WORD_CONDITIONS
            found.setdefault(column[r.field], []).extend((v, whole) for v in r.values)
    return found


def results_table(df: pd.DataFrame, clip_text: int | None = None,
                  found: dict[str, list[tuple[str, bool]]] | None = None):
    """`found`: words to mark, by column. Those cells are sent as HTML, every one of them
    escaped by `marked`; the rest stay plain text."""
    shown = df.copy()
    if clip_text and "text" in shown.columns:
        shown["text"] = shown["text"].map(
            lambda t: t if len(str(t)) <= clip_text else str(t)[:clip_text].rstrip() + "…")
    shown = shown.fillna("").astype(str)
    marking = [c for c in (found or {}) if c in shown.columns]
    for c in marking:
        shown[c] = shown[c].map(lambda t, w=found[c]: marked(t, w))
    columns = [{"name": c, "label": c.capitalize(), "field": c, "align": "left",
                "style": "white-space: normal; min-width: 18rem" if c == "text" else ""}
               for c in shown.columns]
    rows = [{"_id": i, **r} for i, r in enumerate(shown.to_dict("records"))]
    table = ui.table(rows=rows, columns=columns, row_key="_id").classes("w-full") \
        .props("dense flat wrap-cells")
    for c in marking:
        table.add_slot(f"body-cell-{c}",
                       '<q-td :props="props"><span v-html="props.value"></span></q-td>')
    return table


def results_cards(df: pd.DataFrame, on_click, found: dict[str, list[tuple[str, bool]]]) -> None:
    """One card per result, its text at full width: for reading, where a table's narrow column
    would wrap a clip into a ribbon."""
    meta = [c for c in df.columns if c not in ("text", "match")]
    for i, r in enumerate(df.fillna("").astype(str).to_dict("records")):
        with ui.card().classes("w-full gap-1 cursor-pointer").on("click", lambda _, i=i: on_click(i)) \
                .mark(f"ask-card-{i}"):
            with ui.row().classes("w-full items-center gap-3 text-xs opacity-70"):
                for c in meta:
                    if r[c]:
                        ui.html(f"{c.capitalize()}: {marked(r[c], found.get(c, []))}",
                                sanitize=False)
                if r.get("match") == "possible":
                    ui.label("possible match").classes("tk-caution font-medium")
            ui.html(marked(r["text"], found.get("text", [])), sanitize=False) \
                .classes("text-sm whitespace-pre-line leading-relaxed").mark(f"ask-card-text-{i}")


def export_button(df: pd.DataFrame) -> None:
    has_possible = "match" in df.columns and (df["match"] == "possible").any()
    if not has_possible:
        ui.button("Export", icon="download", on_click=lambda: download(df)) \
            .props("flat dense no-caps")
        return
    with ui.button("Export", icon="download").props("flat dense no-caps"):
        with ui.menu():
            ui.menu_item("Clear matches only",
                         on_click=lambda: download(df[df["match"] == "clear"]))
            ui.menu_item("Clear and possible matches", on_click=lambda: download(df))


def download(df: pd.DataFrame, filename: str = "ask_answer.xlsx") -> None:
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    ui.download.content(buf.getvalue(), filename)


def _when(asked: str) -> str:
    """When a question was last asked, as Recent shows it: the time today, else the date."""
    t = datetime.fromisoformat(asked).astimezone()
    return t.strftime("%H:%M") if t.date() == datetime.now().date() else t.strftime("%b %-d")


def view_href(question: ask.Question, title: str = "") -> str:
    href = f"{VIEW}?q={quote(json.dumps(ask_quick.question_to(question)))}"
    return href + (f"&title={quote(title)}" if title else "")


def view_page(q: str = "", title: str = "") -> None:
    """One answer, all of it, on a page of its own — still clickable."""
    with shell(HREF):
        if CONTEXT.project is None:
            return
        project = CONTEXT.require_project()
        try:
            question = ask_quick.question_from(json.loads(q))
            fields = ask.fields(project)
        except (ToolkitError, ValueError, KeyError) as e:
            guard(ToolkitError(f"Could not open that answer: {e}"))
            return
        results = _Results(project, fields, preview=False)
        results.draw()
        results.ask(question, title=title)


def register() -> None:
    ui.page(HREF, title="Ask — Transcript Toolkit")(ask_page)
    ui.page(VIEW, title="Answer — Transcript Toolkit")(view_page)
