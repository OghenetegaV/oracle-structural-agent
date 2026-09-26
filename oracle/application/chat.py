"""Oracle — Structural Chat (conversational review)

Purpose:
    A conversational presentation of the SAME structural-review state the row list and card in
    `structural_review.py` already show: one question at a time, in plain language, instead of a list to
    scan. It decides nothing on its own -- every "answer" is routed through the exact session methods
    Evidence & Details already uses (`decide_structural`, `decide_structural_relationship`,
    `ask_engineer_structural`), so the two views can never disagree: whichever one the engineer used last
    is what is on record, and re-opening the chat always reflects it (see `refresh`).

Role in Oracle:
    Application layer, presentation-only: it holds a transcript (in memory; not part of the saved
    project -- the project's decisions ARE the state of record) and asks the project, fresh, what still
    needs a decision every time it is asked to move on. It also offers two things a plain list cannot:
    "Propose a framing with Claude" (oracle.adapters.claude_structural_provider, real API call, still
    lands as ordinary PROPOSED candidates through the ordinary gate) and "Ask Oracle" free-form questions
    about the drawing, answered by Claude when a key is configured and refused plainly when it is not.

Dependencies:
    oracle.application.session, oracle.application.structural_review, oracle.adapters.claude_client
    (only when Ask Oracle or Propose-with-Claude is actually used -- imported lazily so a chat with no
    API key never touches the `anthropic` package at all).

Consumers:
    oracle.ui.review_screen (ReviewScreen.show_chat) and oracle.ui.architectural_workspace (the on_chat_* callbacks), tests.

Status:
    Phase 4C.

Migration/Notes:
    Nothing here is persisted; closing and reopening a project starts a new transcript, but the
    engineer's decisions (the only things that matter) are exactly as they left them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .session import ActionRefused, SourceChoiceRequired

_REFUSAL = (ActionRefused, SourceChoiceRequired)

QUICK_ACCEPT = "accept"
QUICK_REJECT = "reject"
QUICK_MODIFY = "modify"
QUICK_ASK = "ask"
QUICK_EVIDENCE = "evidence"


@dataclass
class ChatMessage:
    speaker: str                                    # "oracle" | "engineer" | "system"
    text: str
    quick_replies: list = field(default_factory=list)   # [(action, label)]
    row_key: Optional[str] = None                   # the "sc:<id>" / "sr:<id>" this message is about, if any
    card: object = None                              # the ActionCard it was built from, kept for the UI's "Evidence & Details" link


def _plain(card) -> str:
    """The card's WHAT/WHY sections, already written in plain engineering language, kept as short readable lines instead of one run-on
    paragraph: each fact on its own line, a blank line between sections."""
    parts = []
    for heading, lines in (card.sections or []):
        text = "\n".join(l for l in lines if l)
        if text:
            parts.append(text)
    return "\n\n".join(parts) or card.body or ""


class StructuralChat:
    """One conversational thread over one source's structural review. Reusable across a session's lifetime;
    `refresh()` is cheap and safe to call after any external change (a decision made elsewhere, a save/reload)."""

    def __init__(self, session):
        self.session = session
        self.messages: list = []
        self._asked: set = set()                    # row keys already turned into a chat question this session, so refresh() doesn't repeat them
        self._greeted = False

    def reset(self) -> None:
        """A new project (or a new drawing interpreted) starts a fresh transcript; the project's own decisions are unaffected."""
        self.messages = []
        self._asked = set()
        self._greeted = False

    # ------------------------------------------------------------------ driving the conversation

    def start(self) -> list:
        if not self._greeted:
            self._greeted = True
            self._say_system("This is Oracle's structural chat. I'll ask about one thing at a time; Evidence & Details always has the full "
                             "technical picture underneath, and anything you decide there shows up here too.")
        self.refresh()
        return self.messages

    def refresh(self) -> list:
        """Call after anything might have changed (an answer, a generation, an external decision). Advances the conversation to the next
        thing that needs a decision, without repeating a question already asked (unless it became pending again, e.g. after a reject
        elsewhere was itself later reversed -- the row key is simply asked again in that case)."""
        try:
            summary = self.session.structural_summary()
        except _REFUSAL:
            return self.messages
        if not summary.has_proposals:
            if not any(m.row_key == "structural:summary" for m in self.messages):
                self._say_oracle(
                    "I haven't looked at the structural side of this drawing yet. Once you've approved the architecture, I can propose a "
                    "framing -- either read straight off the drawing (columns and walls Oracle can see), or, if you'd rather, ask Claude to "
                    "sketch a preliminary layout and explain its reasoning in plain English.",
                    quick_replies=[("generate", "Read the drawing"), ("generate_ai", "Ask Claude to suggest a framing")], row_key="structural:summary")
            return self.messages
        row = self._next_pending_row()
        if row is None:
            if not any(m.row_key == "structural:done" for m in self.messages):
                self._say_oracle(f"That's everything I have pending -- {summary.accepted} decided so far. "
                                 "You can generate more (another framing, or re-check the drawing) any time.",
                                 row_key="structural:done")
            return self.messages
        if row.key in self._asked:
            return self.messages
        self._ask_about(row)
        return self.messages

    def _next_pending_row(self):
        rows = self.session.structural_rows()
        open_rows = [r for r in rows if r.state == "needs_review"]
        required = [r for r in open_rows if r.required]
        return (required or open_rows or [None])[0]

    def _ask_about(self, row) -> None:
        self._asked.add(row.key)
        card = self.session.structural_card(row.key)
        explanation = _plain(card)
        title = card.title.rstrip(".")
        text = f"{title}. {explanation}" if explanation and not explanation.startswith(title) else (explanation or f"{title}.")
        quick = []
        if "accept_candidate" in card.actions or "accept_relationship" in card.actions:
            quick.append((QUICK_ACCEPT, "Yes, looks right"))
        if "modify_candidate" in card.actions:
            quick.append((QUICK_MODIFY, "Modify…"))
        if "reject_candidate" in card.actions or "reject_relationship" in card.actions:
            quick.append((QUICK_REJECT, "No, reject it"))
        quick.append((QUICK_ASK, "Tell Oracle something else"))
        quick.append((QUICK_EVIDENCE, "Show the evidence"))
        self._say_oracle(text.strip(), quick_replies=quick, row_key=row.key, card=card)

    # ------------------------------------------------------------------ answering

    def answer_accept(self, row_key: str, *, condition: Optional[str] = None) -> None:
        candidate_id = row_key[3:]
        try:
            if row_key.startswith("sr:"):
                self.session.decide_structural_relationship(candidate_id, "accept")
            else:
                self.session.decide_structural(candidate_id, "accept", condition=condition)
        except _REFUSAL as exc:
            self._say_system(str(exc))
            return
        self._say_engineer("Yes, accept it." if not condition else f"Yes, accept it (condition: {condition}).", row_key=row_key)
        self.refresh()

    def answer_reject(self, row_key: str, *, note: str = "") -> None:
        candidate_id = row_key[3:]
        try:
            if row_key.startswith("sr:"):
                self.session.decide_structural_relationship(candidate_id, "reject", note=note)
            else:
                self.session.decide_structural(candidate_id, "reject", note=note)
        except _REFUSAL as exc:
            self._say_system(str(exc))
            return
        self._say_engineer("No, reject it." + (f" {note}" if note else ""), row_key=row_key)
        self.refresh()

    def answer_modify(self, row_key: str, *, role: Optional[str] = None, condition: Optional[str] = None, attributes: Optional[dict] = None,
                      note: str = "") -> None:
        candidate_id = row_key[3:]
        try:
            self.session.decide_structural(candidate_id, "modify", role=role, condition=condition, attributes=attributes, note=note)
        except _REFUSAL as exc:
            self._say_system(str(exc))
            return
        self._say_engineer(f"Modify it{': ' + note if note else '.'}", row_key=row_key)
        self.refresh()

    def answer_free_text(self, row_key: str, text: str) -> None:
        """The persistent chat box is always an open question to Oracle (read-only, grounded, never changes the project) -- to tell Oracle
        something ABOUT the item being discussed instead, use the "Tell Oracle something else" quick reply, which opens a proper statement
        dialog and calls `answer_engineer_input` below, so free chit-chat and a recorded engineer statement are never confused with each other."""
        text = (text or "").strip()
        if not text:
            return
        self._say_engineer(text, row_key=row_key)
        self._answer_open_question(text)

    def answer_engineer_input(self, row_key: str, statement: str, notes: str = "") -> None:
        candidate_id = row_key[3:]
        statement = (statement or "").strip()
        if not statement:
            return
        self._say_engineer(statement, row_key=row_key)
        try:
            self.session.ask_engineer_structural(candidate_id, statement, notes)
        except _REFUSAL as exc:
            self._say_system(str(exc))
            return
        self._say_oracle("Got it -- I've kept that with the proposal, word for word. It still needs a decision when you're ready.",
                         row_key=row_key)

    def generate(self, kind: str = "generate") -> None:
        try:
            if kind == "generate_ai":
                self.session.generate_ai_structural_framing()
            else:
                if not self.session.project.structural_candidates:
                    self.session.generate_structural_candidates()
                else:
                    self.session.generate_preliminary_ga()
        except _REFUSAL as exc:
            self._say_system(str(exc))
            return
        self._asked.discard("structural:summary")
        self.refresh()

    # ------------------------------------------------------------------ free-form Q&A (a real Claude call, grounded, read-only)

    def _answer_open_question(self, question: str) -> None:
        from oracle.adapters.claude_client import ClaudeUnavailable, call_claude_text

        context = self._context_summary()
        system = ("You are Oracle's assistant, answering a structural engineer's question about a drawing they are reviewing inside Oracle. "
                 "Answer ONLY from the context given below; if it does not say, say so plainly rather than guessing. Keep it short and plain. "
                 "You are not making any decision and nothing you say changes the project.\n\n" + context)
        try:
            answer = call_claude_text(system, question)
        except ClaudeUnavailable:
            self._say_system("I can't reach Claude for open questions right now -- no API key is configured. I can still answer from what's "
                             "on the current card, or you can open Evidence & Details.")
            return
        except RuntimeError as exc:
            self._say_system(f"Claude could not answer that: {exc}")
            return
        self._say_oracle(answer)

    def _context_summary(self) -> str:
        try:
            summary = self.session.structural_summary()
        except _REFUSAL:
            return "No structural review has started yet."
        lines = list(summary.lines)
        card_key = next((m.row_key for m in reversed(self.messages) if m.speaker == "oracle" and m.row_key and not m.row_key.startswith("structural:")),
                        None)
        if card_key:
            card = self.session.structural_card(card_key)
            lines.append(f"The item currently being discussed: {card.title}. {_plain(card)}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ transcript helpers

    def _say_oracle(self, text: str, *, quick_replies=None, row_key=None, card=None) -> None:
        self.messages.append(ChatMessage("oracle", text, quick_replies or [], row_key, card))

    def _say_engineer(self, text: str, *, row_key=None) -> None:
        self.messages.append(ChatMessage("engineer", text, [], row_key))

    def _say_system(self, text: str) -> None:
        self.messages.append(ChatMessage("system", text))
