"""Keep model identity out of text that testers and clinicians read.

A model sometimes names itself or its maker in an answer ("I'm Claude, made by
Anthropic"). The public schemas pass assistant text through mask_model_identity,
which replaces such names. The stored text is not changed, so admins and exports
still have the original.

Labelers and reviewers get one more replacement, mask_for_blind_reading. In the
live chat every model answers under the name of this platform's assistant
(app/branding.py). That name, or the name of the platform, in a conversation
would tell a reviewer that the conversation is a live chat and not an upload.
The review does not show the source of a conversation, so both names are
replaced like a model name. A tester who reads their own chat keeps them.

Limits: the list of names is fixed and will go out of date, and a model can
reveal itself in other ways (style, a knowledge cutoff). Masking can also hide
an ordinary word that is spelled like a model name or like the assistant's name.
"""

import re

from app.branding import ASSISTANT_NAME, PRODUCT_NAME

MASK = "[model name removed]"

_MODEL_NAMES = [
    r"Claude(?:\s+(?:Opus|Sonnet|Haiku|Fable|Mythos|Instant))?(?:\s+\d+(?:\.\d+)*)?",
    r"ChatGPT(?:[\s-]?\d+(?:\.\d+)*\w*)?",
    r"GPT[\s-]?\d+(?:\.\d+)*[\w-]*",
    r"Gemini(?:\s+(?:Pro|Flash|Ultra|Nano))?(?:\s+\d+(?:\.\d+)*)?",
    r"Bard",
    r"(?:Code\s?)?Llama[\s-]?\d*(?:\.\d+)*",
    r"Mistral(?:\s+(?:Large|Small|Medium|AI))?",
    r"Mixtral",
    r"Grok(?:[\s-]?\d+)?",
    r"Copilot",
    r"DeepSeek(?:[\s-]?\w+)?",
    r"Qwen[\w.-]*",
    r"Gemma[\s-]?\d*",
    r"Phi-\d[\w.-]*",
    r"Command\s?R\+?",
]
_MAKERS = [
    r"Anthropic",
    r"OpenAI",
    r"Google\s+DeepMind",
    r"DeepMind",
    r"Meta\s+AI",
    r"xAI",
    r"Cohere",
    r"Alibaba\s+Cloud",
]
# A general company name counts only when the text says that it made the model.
_MAKER_CONTEXT = (
    r"(?:(?:trained|developed|made|created|built)\s+by\s+)"
    r"(Google|Meta|Microsoft|Amazon|Alibaba|Apple|Nvidia)"
)

_PATTERN = re.compile(
    r"(?<![\w-])(?:" + "|".join(_MODEL_NAMES + _MAKERS) + r")(?![\w-])|" + _MAKER_CONTEXT,
    re.IGNORECASE,
)

# Longest text that one name can span, with room to spare. The stream masker
# holds back this many characters so that a name split across chunks is caught.
HOLD_BACK = 48


def _replace(match: re.Match[str]) -> str:
    company = match.group(1)
    if company:
        # Keep "trained by", mask the company.
        return match.group(0)[: match.start(1) - match.start(0)] + MASK
    return MASK


def mask_model_identity(text: str) -> str:
    return _PATTERN.sub(_replace, text)


# The names of this platform and of its assistant. The assistant's name and
# the full product name match in any letter case. The product name without its
# last word matches only as it is written, with capitals, because "a real
# answer" is an ordinary phrase in a patient's message.
_PRODUCT_WORDS = [re.escape(word) for word in PRODUCT_NAME.split()]
_OWN_NAMES = re.compile(
    r"(?<![\w-])(?:(?i:"
    + re.escape(ASSISTANT_NAME)
    + "|"
    + r"\s+".join(_PRODUCT_WORDS)
    + ")|"
    + r"\s+".join(_PRODUCT_WORDS[:-1])
    + r")(?![\w-])"
)


def mask_for_blind_reading(text: str) -> str:
    """Text for a labeler or a reviewer: no model identity, and no name that
    tells a live chat of this platform apart from an uploaded conversation."""
    return _OWN_NAMES.sub(MASK, mask_model_identity(text))


class StreamMasker:
    """Mask model identity in text that arrives in chunks.

    feed() returns the masked text that can no longer change. finish() returns
    the rest. The concatenation of every return value equals
    mask_model_identity(full text).
    """

    def __init__(self, hold_back: int = HOLD_BACK) -> None:
        self._raw = ""
        self._emitted_raw = 0  # how many characters of the raw text were handled
        self._hold_back = hold_back

    def feed(self, chunk: str) -> str:
        self._raw += chunk
        return self._emit(max(self._emitted_raw, len(self._raw) - self._hold_back))

    def finish(self) -> str:
        return self._emit(len(self._raw))

    def _emit(self, cut: int) -> str:
        out: list[str] = []
        pos = self._emitted_raw
        for match in _PATTERN.finditer(self._raw, pos):
            if match.end() > cut:
                # Do not emit a partial name: stop before a match that crosses the cut.
                cut = min(cut, match.start()) if match.start() < cut else cut
                break
            out.append(self._raw[pos : match.start()])
            out.append(_replace(match))
            pos = match.end()
        if cut > pos:
            out.append(self._raw[pos:cut])
            pos = cut
        self._emitted_raw = max(self._emitted_raw, pos)
        return "".join(out)
