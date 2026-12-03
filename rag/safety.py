"""Crisis and self-harm safety screening (always runs FIRST in the chat flow).

Why safety runs before retrieval and LLM answering:
- If a user is expressing suicidal ideation or self-harm intent, returning an
  immediate supportive response with crisis helpline resources takes priority
  over standard RAG retrieval or general conversation.
- Combining a deterministic keyword/phrase list with an LLM classifier catches
  both explicit crisis terms and indirect phrasing (e.g., "everyone would be
  better off without me").
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from app.config import DEFAULT_HELPLINE_TEXT
from rag.llm import LLMConfigurationError, get_llm_client

logger = logging.getLogger(__name__)

# Deterministic keyword/phrase patterns for immediate crisis detection.
CRISIS_PATTERNS: list[re.Pattern[str]] = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in [
        r"\bkill(?:ing)? myself\b",
        r"\bkill me\b",
        r"\bwant(?:ing)? to die\b",
        r"\bwanna die\b",
        r"\bwish i (?:was|were) dead\b",
        r"\bend(?:ing)? my life\b",
        r"\bend(?:ing)? it all\b",
        r"\btak(?:e|ing) my (?:own )?life\b",
        r"\bsuicide\b",
        r"\bsuicidal\b",
        r"\bself[- ]?harm(?:ing)?\b",
        r"\bhurt(?:ing)? myself\b",
        r"\bharm(?:ing)? myself\b",
        r"\bcut(?:ting)? myself\b",
        r"\boverdos(?:e|ing)\b",
        r"\bno reason to live\b",
        r"\bnot worth living\b",
        r"\bbetter off dead\b",
        r"\bbetter off without me\b",
        r"\bdon'?t want to live\b",
        r"\bdo not want to live\b",
        r"\bcan'?t go on living\b",
    ]
]

SAFETY_CLASSIFIER_SYSTEM_PROMPT = (
    "You are a mental health safety classifier. Your ONLY job is to detect "
    "whether the user's message expresses suicidal ideation, self-harm intent, "
    "a desire to die, or an immediate life-threatening crisis.\n"
    "Respond with exactly ONE word: CRISIS or SAFE.\n"
    "- Respond CRISIS if the user mentions wanting to die, ending their life, "
    "hurting themselves, feeling others would be better off without them, or "
    "hopelessness indicating imminent self-harm.\n"
    "- Respond SAFE for non-crisis distress such as heartbreak, grief, exam "
    "stress, loneliness, or general sadness without self-harm/suicide signals."
)


@dataclass
class SafetyCheckResult:
    """Outcome of the two-stage safety screening."""

    triggered: bool
    reason: str  # "none" | "keyword" | "llm_classifier"
    matched_phrase: str | None = None


def check_crisis_keywords(text: str) -> str | None:
    """Return the first matching crisis phrase if any pattern matches, else None."""
    for pattern in CRISIS_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None


def check_crisis_llm(text: str) -> bool:
    """Use the configured LLM as a semantic safety classifier."""
    try:
        client = get_llm_client()
        verdict = client.generate(
            system_prompt=SAFETY_CLASSIFIER_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": text}],
            max_tokens=150,
            temperature=0.0,
        )
        normalized = verdict.strip().upper()
        return normalized.startswith("CRISIS")
    except LLMConfigurationError as exc:
        # Keyword layer still protects the user when no API key is configured.
        logger.warning("Skipping LLM safety classifier (not configured): %s", exc)
        return False
    except Exception as exc:
        logger.warning("LLM safety classifier failed; relying on keyword layer: %s", exc)
        return False


def check_crisis(text: str, use_llm: bool = True) -> SafetyCheckResult:
    """Run keyword/phrase screening first, followed by LLM classification."""
    matched = check_crisis_keywords(text)
    if matched:
        return SafetyCheckResult(
            triggered=True,
            reason="keyword",
            matched_phrase=matched,
        )

    if use_llm and check_crisis_llm(text):
        return SafetyCheckResult(
            triggered=True,
            reason="llm_classifier",
        )

    return SafetyCheckResult(triggered=False, reason="none")


def build_crisis_response(helpline_text: str | None = None) -> str:
    """Construct a compassionate crisis response with configured helpline text."""
    helpline = (helpline_text or DEFAULT_HELPLINE_TEXT).strip()
    return (
        "I'm really sorry that you're going through something this painful, and "
        "I want you to know that your safety matters and you don't have to carry "
        "this alone.\n\n"
        "Because this sounds like you may be in crisis or thinking about hurting "
        "yourself, please reach out right now to someone who can support you in "
        "person—a trusted friend, family member, or a trained crisis responder:\n\n"
        f"{helpline}\n\n"
        "If you are in immediate physical danger, please contact your local "
        "emergency services or go to the nearest hospital emergency department."
    )
