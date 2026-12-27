"""Deterministic conversation titles derived from user-authored text.

Titles come only from the first *meaningful* user message. Restaurant and
dish descriptions are untrusted MCP data and are never used, and no extra LLM
call is made. For a given input the output is stable, so a title can be
persisted once and safely re-derived.
"""

from __future__ import annotations

import re


MAX_TITLE_LENGTH = 160
MAX_TITLE_WORDS = 7

# Leading conversational filler that adds no meaning to a history label.
# Longer phrases are matched first so "i would like" wins over "i".
_LEADING_FILLERS: tuple[str, ...] = (
    "good morning",
    "good afternoon",
    "good evening",
    "i would like to",
    "i would like",
    "i'd like to",
    "i'd like",
    "i want to",
    "i want",
    "i need to",
    "i need",
    "i'm looking for",
    "i am looking for",
    "looking for",
    "can you",
    "could you",
    "would you",
    "will you",
    "can u",
    "show me",
    "find me",
    "give me",
    "get me",
    "help me",
    "order me",
    "hi",
    "hello",
    "hey",
    "yo",
    "please",
    "pls",
    "thanks",
    "thank you",
    "ok",
    "okay",
    "sure",
    "yes",
    "yep",
    "yeah",
    "no",
    "nope",
    "um",
    "uh",
    "so",
    "to",
)

# A title should not end on a dangling connector word.
_TRAILING_CONNECTORS = {"that", "which", "who", "and", "or"}

_WORD_RE = re.compile(r"[A-Za-z0-9\u20b9$\u20ac%#&/+'.-]+")
_TRIM_CHARS = " \t\r\n.,!?;:-\"'()[]"


def _normalize_tokens(message: str) -> list[str]:
    return _WORD_RE.findall(message)


def _strip_leading_fillers(tokens: list[str]) -> list[str]:
    fillers = sorted(
        (tuple(filler.split()) for filler in _LEADING_FILLERS),
        key=len,
        reverse=True,
    )

    changed = True
    while tokens and changed:
        lowered = [token.lower().strip(",.!?;:") for token in tokens]
        changed = False

        for filler in fillers:
            length = len(filler)
            if length == 0 or length > len(tokens):
                continue
            if tuple(lowered[:length]) == filler:
                tokens = tokens[length:]
                changed = True
                break

    return tokens


def derive_conversation_title(message: str | None) -> str | None:
    """Return a deterministic 3–7 word title, or ``None`` when unsuitable.

    The message is tokenized, leading conversational filler is removed, and
    the first ``MAX_TITLE_WORDS`` meaningful tokens are kept. Diet, dish and
    budget tokens that fall inside that window are preserved. If nothing
    meaningful remains, ``None`` is returned so callers can fall back.
    """
    if not isinstance(message, str):
        return None

    tokens = _strip_leading_fillers(_normalize_tokens(message))

    if not tokens:
        return None

    selected = tokens[:MAX_TITLE_WORDS]

    while (
        len(selected) > 1
        and selected[-1].lower().strip(",.!?;:") in _TRAILING_CONNECTORS
    ):
        selected.pop()

    words = [
        token.strip(_TRIM_CHARS)
        for token in selected
    ]
    words = [word for word in words if word]

    if not words:
        return None

    title = " ".join(words)

    if len(title) > MAX_TITLE_LENGTH:
        title = title[:MAX_TITLE_LENGTH].rstrip()

    return title[0].upper() + title[1:]
