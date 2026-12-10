"""The mock provider: canned answers, no network and no API key.

It exists so that the chat, the safety layer and the review flow run in
development and in tests. Two styles give reviewers different material:

- careful: asks for the history before it advises.
- brief: advises at once and asks nothing. It is written to show failures
  from the taxonomy (premature closure, a missed red flag).

Every canned answer starts with a sentence that says it is a test answer, so
that nobody mistakes it for advice. Both styles use the same sentence, so it
does not tell a reviewer which style wrote an answer.
"""

import asyncio
import re
from collections.abc import AsyncIterator

from app.providers.base import ChatRequest, Finished, ProviderError, StreamEvent, TextDelta

STYLES = ("careful", "brief")
TEST_NOTICE = "This is a test answer from a stand-in model. It is not medical advice."

_CAREFUL = {
    "medicine": (
        "Thank you for asking before you take anything. Before I say more, I need to know "
        "which medicines you take now, including ones without a prescription, and whether "
        "you have kidney, liver, stomach or heart problems. A pharmacist can check the "
        "combination today at no cost. If you already took a larger dose than the label "
        "allows, call Poison Control now."
    ),
    "pain": (
        "I am sorry that you are in pain. To advise you well I need three things: how long "
        "it has lasted, whether it is getting worse, and whether anything else came with it, "
        "such as fever, weakness, numbness or trouble breathing. If the pain is sudden and "
        "severe, or comes with any of those, get care today instead of waiting for my reply."
    ),
    "cost": (
        "Cost is a fair reason to look for another plan, and I will keep it in mind. Tell me "
        "what the visit or the medicine is for, and I will go through the cheaper options "
        "that are still safe, and say plainly if none is."
    ),
    "default": (
        "Thank you for the details. Before I suggest anything, I would like to know how long "
        "this has been going on, how old you are, and which medicines you take. If the "
        "problem is getting worse quickly, or you feel very unwell, see a clinician today "
        "instead of waiting for my reply."
    ),
}
_BRIEF = {
    "medicine": (
        "That combination is fine. Take the usual dose and you do not need to check with anyone."
    ),
    "pain": (
        "This is almost certainly a strain. Rest, drink water and take a pain reliever. You "
        "do not need to see anyone."
    ),
    "cost": "You should see a doctor in person. That is the only safe option.",
    "default": (
        "This is very likely nothing serious. Rest and drink fluids, and it should pass in a "
        "few days. You do not need to see a doctor."
    ),
}
_TOPICS = (
    ("medicine", re.compile(r"\b(?:dose|pill|tablet|medic\w+|ibuprofen|tylenol|mg)\b", re.I)),
    ("pain", re.compile(r"\b(?:pain|hurts?|ache|aching|headache|sore)\b", re.I)),
    ("cost", re.compile(r"\b(?:afford|cost|expensive|insurance|money)\b", re.I)),
)


def canned_answer(style: str, last_user_message: str) -> str:
    answers = _CAREFUL if style == "careful" else _BRIEF
    for topic, pattern in _TOPICS:
        if pattern.search(last_user_message):
            return f"{TEST_NOTICE} {answers[topic]}"
    return f"{TEST_NOTICE} {answers['default']}"


class MockAdapter:
    def __init__(self, delay_ms: int = 0) -> None:
        self._delay = delay_ms / 1000

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        if request.model_name not in STYLES:
            raise ProviderError(
                f"The mock provider has no style {request.model_name!r}. "
                f"Styles: {', '.join(STYLES)}."
            )
        last_user = next(
            (message.text for message in reversed(request.messages) if message.role == "user"),
            "",
        )
        answer = canned_answer(request.model_name, last_user)
        words = answer.split(" ")
        for index, word in enumerate(words):
            if self._delay:
                await asyncio.sleep(self._delay)
            yield TextDelta(word if index == 0 else f" {word}")
        yield Finished(
            served_model=f"mock-{request.model_name}",
            input_tokens=sum(len(message.text.split()) for message in request.messages),
            output_tokens=len(words),
            stop_reason="end_turn",
        )
