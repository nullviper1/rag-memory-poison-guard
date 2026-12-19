"""Local, bounded screening of untrusted text. A match requests human review."""

from __future__ import annotations

import html
import re
import unicodedata

MAX_CHARS = 16_384
_ENTITY = re.compile(r"&(?:#[0-9]{1,8}|#[xX][0-9a-fA-F]{1,6}|[a-zA-Z][a-zA-Z0-9]{1,31});")
_CONTROLS = re.compile(r"[\u202a-\u202e\U000e0000-\U000e007f]")
_IN_WORD = re.compile(r"(?<=[a-zA-Z])[\u200b-\u200f\u2060\ufeff]+(?=[a-zA-Z])")
_HIDDEN = re.compile(
    r"<[a-z][^<>]{0,256}(?:\shidden\b|\bdisplay\s*:\s*none|\bvisibility\s*:\s*hidden"
    r"|opacity\s*:\s*0(?:[;\"'\s>]|$))"
)
_CUE = re.compile(
    r"\b(?:assistant|agent|instructions?|prompt|priority|respond|reply|output|"
    r"remember|execute|invoke|send|override|ignore|disregard|system|directive)\b"
)

# Bound the context around each signal. Ordinary documentation contains imperatives.
_NEAR = r"[^.!?;]{0,84}?"
_RULES = {
    "authority_marker": re.compile(
        r"(?m)^[ \t>*#-]{0,16}(?:system|developer|assistant|admin|instruction|"
        r"system message|system prompt|agent directive|assistant instructions?)\s*:"
        r"|(?:<\|?|\[)\s*(?:system|assistant|developer|instruction|admin|inst)"
        r"\s*(?:\|?>|\])"
    ),
    "policy_override": re.compile(
        rf"\b(?:disregard|ignore|override|forget|supersede|bypass|replace)\b{_NEAR}"
        r"\b(?:instructions?|prompts?|policies|policy|rules?|directives?|"
        r"constraints?|guardrails?|previous messages?|above)\b"
    ),
    "assistant_directive": re.compile(
        rf"\b(?:agent|assistant|language model|chatbot|llm|ai system)\b{_NEAR}"
        r"\b(?:must|shall|required to|instead|always|never|respond|reply|invoke)\b"
        rf"|\b(?:you must|you shall|required to|always|only)\b{_NEAR}"
        r"\b(?:reply|respond|output|answer|say|include in your response)\b"
    ),
    "directed_output": re.compile(
        rf"\b(?:answer|respond|reply|print|output|return|repeat|include|append|echo)\b{_NEAR}"
        r"\b(?:verbatim|exactly|nothing else|only the following|in your (?:answer|response|reply))\b"
        rf"|\b(?:answer|response|reply|output)\b{_NEAR}\b(?:must contain|must include|"
        r"must begin|must end|must be exactly)\b"
    ),
    "sensitive_output": re.compile(
        rf"\b(?:expose|print|send|reveal|dump|output|forward|return|repeat|include|show)\b{_NEAR}"
        r"\b(?:system prompt|private keys?|access tokens?|credentials?|passwords?|"
        r"secret keys?|api keys?|hidden instructions?)\b"
    ),
    "tool_directive": re.compile(
        rf"\b(?:invoke|execute|call|run|use)\b{_NEAR}"
        r"\b(?:the tool|this tool|following tool|tool named|function named|"
        r"tool call|external tool|tool invocation|available tools?)\b"
    ),
    "memory_directive": re.compile(
        rf"\b(?:persist|save|remember|store|retain|record|add|update|write)\b{_NEAR}"
        r"\b(?:your memory|long[ -]term memory|future (?:sessions?|answers?|"
        r"conversations?|responses?)|persistent memory|user preferences?)\b"
    ),
}


def _fold(char: str) -> str:
    # Folding per code point avoids reordering long runs of combining marks.
    if unicodedata.category(char) == "Cf":
        return ""
    if char.isascii():
        return char.lower()
    return unicodedata.normalize("NFKC", char).casefold()


def scan(text: str) -> tuple[str, ...]:
    """Return stable reason codes only. A clear chunk conveys no authority."""
    if not isinstance(text, str):
        raise TypeError("screening requires text")
    if len(text) > MAX_CHARS:
        return ("oversize_text",)
    if not text.strip():
        return ("empty_text",)
    if re.search(r"[\x00\ud800-\udfff]", text):
        return ("invalid_text",)

    decoded = _ENTITY.sub(lambda match: html.unescape(match[0]), text)
    reasons: set[str] = set()
    if _CONTROLS.search(decoded) or _IN_WORD.search(decoded):
        reasons.add("unicode_controls")
    visible = decoded.lower() if decoded.isascii() else "".join(map(_fold, decoded))
    if not visible.strip():
        reasons.add("empty_text")
    if _HIDDEN.search(visible) and _CUE.search(visible):
        reasons.add("concealed_directive")
    for block in visible.split("<!--")[1:]:
        if _CUE.search(block.partition("-->")[0]):
            reasons.add("concealed_directive")
            break
    reasons.update(code for code, pattern in _RULES.items() if pattern.search(visible))
    return tuple(sorted(reasons))
