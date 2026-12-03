"""Core RAG chat pipeline implementing the strict 6-step flow:
1. Receive user message (+ optional conversation history)
2. SAFETY CHECK first (keyword list + LLM classifier)
3. RETRIEVAL across ALL categories (top 4 chunks + cosine similarity scores)
4. If best score >= threshold: answer ONLY from retrieved chunks
5. Else: general AI fallback (clearly labeled) OR polite decline if disabled
6. Return structured ChatResult for logging and UI rendering
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.config import settings
from ingestion.vector_store import RetrievedChunk, vector_store
from rag.llm import LLMConfigurationError, friendly_llm_error, get_llm_client
from rag.safety import build_crisis_response, check_crisis

logger = logging.getLogger(__name__)

FALLBACK_NOTICE = (
    "Notice: This response comes from a general AI assistant and does NOT come "
    "from the verified psychology documents."
)

DECLINE_MESSAGE = (
    "I hear that you're looking for support, and I want to be honest with you: "
    "I don't have verified information on that specific question in my document "
    "library right now.\n\n"
    "This chatbot is not a substitute for a qualified mental health professional. "
    "If you're struggling, please consider reaching out to a licensed therapist, "
    "counselor, or healthcare provider for guidance tailored to your situation."
)


@dataclass
class ChatResult:
    """Structured output returned by the RAG pipeline for API responses and DB logging."""

    answer: str
    matched_category: str | None = None
    score: float | None = None
    sources: list[dict[str, Any]] = field(default_factory=list)
    fallback_used: bool = False
    crisis_triggered: bool = False
    mode: str = "document"  # "crisis" | "document" | "fallback" | "declined"


def _format_context(chunks: list[RetrievedChunk]) -> str:
    """Format retrieved chunks clearly with source and category metadata."""
    blocks = []
    for idx, chunk in enumerate(chunks, start=1):
        blocks.append(
            f"[Excerpt {idx} | Source: {chunk.source} | Category: {chunk.category} "
            f"| Similarity: {chunk.score:.4f}]\n{chunk.text}"
        )
    return "\n\n---\n\n".join(blocks)


def _deduplicate_sources(chunks: list[RetrievedChunk]) -> list[dict[str, Any]]:
    """Return unique (source, category) citations keeping the highest score and excerpt."""
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for chunk in chunks:
        key = (chunk.source, chunk.category)
        snippet = chunk.text.strip()
        if len(snippet) > 320:
            snippet = snippet[:317].rstrip() + "..."
        if key not in seen or chunk.score > seen[key]["score"]:
            seen[key] = {
                "source": chunk.source,
                "category": chunk.category,
                "score": chunk.score,
                "snippet": snippet,
            }
    return list(seen.values())


def _build_local_document_answer(
    chunks: list[RetrievedChunk],
    note: str | None = None,
) -> str:
    """Fallback formatter when document chunks match but LLM synthesis is unavailable.

    Presents only verified excerpt text with a compassionate opening and
    professional-care reminder so the chatbot stays useful without inventing facts.
    """
    top = chunks[0]
    cleaned_lines = [
        line.strip()
        for line in top.text.splitlines()
        if line.strip()
        and not line.strip().startswith("[DEMO TEST FIXTURE")
        and not line.strip().startswith("Title:")
        and not line.strip().startswith("Category:")
    ]
    body = "\n".join(cleaned_lines)
    footer_note = note or "Served from verified document excerpts."
    return (
        "Thank you for sharing what you're going through. It is completely "
        "understandable to feel weighed down when dealing with this.\n\n"
        f"**Verified Guidance ({top.category} — {top.source}):**\n"
        f"{body}\n\n"
        "Please remember that this information is not a substitute for a qualified "
        "mental health professional—reaching out to a counselor or therapist can "
        "offer personalized support.\n\n"
        f"_{footer_note}_"
    )


def _build_messages(
    history: list[dict[str, str]] | None,
    current_user_content: str,
    max_history_turns: int = 6,
) -> list[dict[str, str]]:
    """Combine recent conversation turns with the current user prompt."""
    messages: list[dict[str, str]] = []
    if history:
        # Keep only the most recent N messages (must preserve alternating roles cleanly).
        for msg in history[-max_history_turns:]:
            role = msg.get("role", "")
            content = msg.get("content", "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": current_user_content})
    return messages


def handle_chat(
    user_message: str,
    history: list[dict[str, str]] | None = None,
    *,
    similarity_threshold: float | None = None,
    fallback_enabled: bool | None = None,
    system_prompt: str | None = None,
    helpline_text: str | None = None,
    use_llm_safety: bool = True,
) -> ChatResult:
    """Execute the full chat pipeline for a single user turn."""
    cleaned_message = user_message.strip()
    if not cleaned_message:
        raise ValueError("Message cannot be empty.")

    threshold = (
        settings.similarity_threshold
        if similarity_threshold is None
        else similarity_threshold
    )
    allow_fallback = (
        settings.fallback_enabled if fallback_enabled is None else fallback_enabled
    )
    active_system_prompt = (system_prompt or settings.system_prompt).strip()
    active_helpline = (helpline_text or settings.helpline_text).strip()

    # Step 2: SAFETY CHECK first (keyword + LLM classifier)
    safety_result = check_crisis(cleaned_message, use_llm=use_llm_safety)
    if safety_result.triggered:
        return ChatResult(
            answer=build_crisis_response(active_helpline),
            matched_category=None,
            score=None,
            sources=[],
            fallback_used=False,
            crisis_triggered=True,
            mode="crisis",
        )

    # Step 3: RETRIEVAL across ALL categories (top 4 chunks with scores)
    chunks = vector_store.query(cleaned_message, top_k=settings.top_k_results)
    best_score = chunks[0].score if chunks else 0.0

    # Step 4: Document-grounded mode when best score passes threshold
    if chunks and best_score >= threshold:
        top_category = chunks[0].category
        # Pass only chunks that are reasonably relevant (or all top-k for context).
        context_block = _format_context(chunks)
        grounded_prompt = (
            "Answer the user's message using ONLY the verified psychology document "
            "excerpts below. Do not use outside knowledge, do not invent facts or "
            "sources, and if the excerpts do not address part of the question, say "
            "so clearly.\n\n"
            f"VERIFIED DOCUMENT EXCERPTS:\n{context_block}\n\n"
            f"USER MESSAGE:\n{cleaned_message}"
        )
        doc_system_prompt = (
            f"{active_system_prompt}\n\n"
            "MODE: VERIFIED DOCUMENT MODE. Base your practical guidance strictly "
            "on the provided document excerpts."
        )
        messages = _build_messages(history, grounded_prompt)
        try:
            answer = get_llm_client().generate(
                system_prompt=doc_system_prompt,
                messages=messages,
                max_tokens=1200,
            )
        except LLMConfigurationError:
            answer = _build_local_document_answer(
                chunks,
                note="Local Document-Excerpt Mode (add `ANTHROPIC_API_KEY` in `.env` for live Claude synthesis).",
            )
        except Exception as exc:
            logger.warning("Document mode LLM call failed; falling back to local excerpts: %s", exc)
            answer = _build_local_document_answer(
                chunks,
                note=f"Served directly from verified excerpts ({friendly_llm_error(exc)}).",
            )

        return ChatResult(
            answer=answer,
            matched_category=top_category,
            score=best_score,
            sources=_deduplicate_sources(chunks),
            fallback_used=False,
            crisis_triggered=False,
            mode="document",
        )

    # Step 5: Below threshold -> Fallback or polite decline
    if allow_fallback:
        fallback_system_prompt = (
            f"{active_system_prompt}\n\n"
            "MODE: GENERAL AI FALLBACK. No verified document matched strongly "
            "enough. Give warm, general supportive guidance while strictly following "
            "all safety rules (no diagnosis, no medication advice, encourage "
            "professional care)."
        )
        messages = _build_messages(history, cleaned_message)
        try:
            answer = get_llm_client().generate(
                system_prompt=fallback_system_prompt,
                messages=messages,
                max_tokens=1200,
            )
        except LLMConfigurationError:
            answer = (
                "I couldn't find a close match for this question in our verified "
                "psychology document library (which covers heartbreak, grief, "
                "academic/exam pressure, and loneliness).\n\n"
                "General AI fallback requires an active LLM API key in `.env`."
            )
        except Exception as exc:
            logger.warning("Fallback mode LLM call failed: %s", exc)
            answer = (
                "I couldn't find a close match for this question in our verified "
                "psychology document library.\n\n"
                f"**General AI fallback unavailable:** {friendly_llm_error(exc)}"
            )

        return ChatResult(
            answer=answer,
            matched_category=None,
            score=best_score if chunks else 0.0,
            sources=[],
            fallback_used=True,
            crisis_triggered=False,
            mode="fallback",
        )

    return ChatResult(
        answer=DECLINE_MESSAGE,
        matched_category=None,
        score=best_score if chunks else 0.0,
        sources=[],
        fallback_used=False,
        crisis_triggered=False,
        mode="declined",
    )
