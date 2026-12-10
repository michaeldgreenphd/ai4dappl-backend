"""Keep model identity out of text that testers and clinicians read.

A model sometimes names itself or its maker in an answer ("I'm Claude, made by
Anthropic"). The public schemas pass assistant text through mask_model_identity,
which replaces such names. The stored text is not changed, so admins and exports
still have the original.

Limits: the list of names is fixed and will go out of date, and a model can
reveal itself in other ways (style, a knowledge cutoff). Masking can also hide
an ordinary word that is spelled like a model name.
"""

import re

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
