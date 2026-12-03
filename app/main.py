"""FastAPI application entrypoint serving the Chat API, Admin APIs, and static UI."""

from __future__ import annotations

import json
import re
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import timezone

import edge_tts
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from admin.auth import get_admin_from_request
from admin.routes import router as admin_router
from app.config import settings
from app.database import get_db, get_runtime_settings, init_db
from app.models import Category, ChatLog, Document
from ingestion.vector_store import vector_store
from rag.llm import is_llm_configured
from rag.pipeline import handle_chat


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Psychology Support RAG Chatbot",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(admin_router)
app.mount(
    "/static",
    StaticFiles(directory=str(settings.base_dir / "static")),
    name="static",
)


@app.middleware("http")
async def disable_static_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith(("/static", "/admin")):
        response.headers["Cache-Control"] = "no-store"
    return response


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    session_id: str | None = None


ALLOWED_TTS_VOICES = {
    "en-US-AvaNeural",
    "en-US-AriaNeural",
    "en-US-AndrewNeural",
    "en-GB-SoniaNeural",
}

_TTS_CACHE: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_TTS_CACHE_MAX = 64


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    voice: str = "en-US-AvaNeural"


EMOJI_PATTERN = re.compile(
    r"[\U0001F1E0-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B50\u2B55\u200D\uFE0E\uFE0F\u20E3]+"
)


def _clean_text_for_tts(raw: str) -> str:
    text = EMOJI_PATTERN.sub(" ", raw)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"(^|\s)_([^_]+)_", r"\1\2", text)
    text = re.sub(r"[#>*]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:3000]


def _get_cached_tts(voice: str, clean_text: str) -> bytes | None:
    key = (voice, clean_text)
    audio = _TTS_CACHE.get(key)
    if audio is not None:
        _TTS_CACHE.move_to_end(key)
    return audio


def _put_cached_tts(voice: str, clean_text: str, data: bytes) -> None:
    if not data:
        return
    key = (voice, clean_text)
    _TTS_CACHE[key] = data
    _TTS_CACHE.move_to_end(key)
    while len(_TTS_CACHE) > _TTS_CACHE_MAX:
        _TTS_CACHE.popitem(last=False)


async def _stream_tts_bytes(voice: str, clean_text: str):
    cached = _get_cached_tts(voice, clean_text)
    if cached is not None:
        yield cached
        return

    communicate = edge_tts.Communicate(clean_text, voice=voice, rate="+0%")
    collected = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            data = chunk["data"]
            collected.extend(data)
            yield data
    if collected:
        _put_cached_tts(voice, clean_text, bytes(collected))


@app.get("/api/tts/stream")
async def stream_speech(
    text: str = Query(..., min_length=1, max_length=1500),
    voice: str = Query(default="en-US-AvaNeural"),
):
    """Stream neural MP3 audio immediately as chunks arrive from edge-tts."""
    active_voice = voice if voice in ALLOWED_TTS_VOICES else "en-US-AvaNeural"
    clean_text = _clean_text_for_tts(text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="No speakable text provided.")
    return StreamingResponse(
        _stream_tts_bytes(active_voice, clean_text),
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/tts")
async def synthesize_speech(payload: TTSRequest):
    """Synthesize calm, natural neural voice audio (MP3) with in-memory LRU cache."""
    voice = payload.voice if payload.voice in ALLOWED_TTS_VOICES else "en-US-AvaNeural"
    clean_text = _clean_text_for_tts(payload.text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="No speakable text provided.")

    cached = _get_cached_tts(voice, clean_text)
    if cached is not None:
        return Response(content=cached, media_type="audio/mpeg")

    try:
        communicate = edge_tts.Communicate(clean_text, voice=voice, rate="+0%")
        audio_bytes = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_bytes.extend(chunk["data"])
        if not audio_bytes:
            raise RuntimeError("Empty audio stream returned.")
        data = bytes(audio_bytes)
        _put_cached_tts(voice, clean_text, data)
        return Response(content=data, media_type="audio/mpeg")
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Neural voice synthesis unavailable: {exc}",
        ) from exc


@app.get("/api/health")
def health_check():
    return {
        "status": "ok",
        "indexed_chunks": vector_store.count(),
        "llm_provider": settings.llm_provider,
        "llm_configured": is_llm_configured(),
    }


@app.get("/api/public/info")
def public_info(db: Session = Depends(get_db)):
    """Public metadata for the chat UI sidebar, starter topics, and crisis modal."""
    categories = db.query(Category).order_by(Category.id.asc()).all()
    counts = dict(
        db.query(Document.category_id, func.count(Document.id))
        .group_by(Document.category_id)
        .all()
    )
    runtime = get_runtime_settings(db)
    return {
        "categories": [
            {"id": c.id, "name": c.name, "document_count": counts.get(c.id, 0)}
            for c in categories
        ],
        "helpline_text": runtime["helpline_text"],
        "similarity_threshold": float(runtime["similarity_threshold"]),
        "fallback_enabled": runtime["fallback_enabled"].lower() == "true",
        "llm_provider": settings.llm_provider,
        "llm_configured": is_llm_configured(),
        "indexed_chunks": vector_store.count(),
        "total_documents": db.query(Document).count(),
    }


@app.post("/api/chat")
def chat_endpoint(payload: ChatRequest, db: Session = Depends(get_db)):
    session_id = (payload.session_id or "").strip() or uuid.uuid4().hex

    # Fetch recent non-crisis turns in this session to preserve conversation context.
    recent_logs = (
        db.query(ChatLog)
        .filter(ChatLog.session_id == session_id, ChatLog.crisis_triggered.is_(False))
        .order_by(ChatLog.id.desc())
        .limit(3)
        .all()
    )
    history: list[dict[str, str]] = []
    for past in reversed(recent_logs):
        history.append({"role": "user", "content": past.user_message})
        history.append({"role": "assistant", "content": past.answer})

    runtime = get_runtime_settings(db)
    result = handle_chat(
        payload.message,
        history=history,
        similarity_threshold=float(runtime["similarity_threshold"]),
        fallback_enabled=runtime["fallback_enabled"].lower() == "true",
        system_prompt=runtime["system_prompt"],
        helpline_text=runtime["helpline_text"],
    )

    log_entry = ChatLog(
        session_id=session_id,
        user_message=payload.message.strip(),
        answer=result.answer,
        matched_category=result.matched_category,
        score=result.score,
        sources_json=json.dumps(result.sources),
        fallback_used=result.fallback_used,
        crisis_triggered=result.crisis_triggered,
    )
    db.add(log_entry)
    db.commit()

    return {
        "session_id": session_id,
        "answer": result.answer,
        "matched_category": result.matched_category,
        "score": result.score,
        "sources": result.sources,
        "fallback_used": result.fallback_used,
        "crisis_triggered": result.crisis_triggered,
        "mode": result.mode,
    }


@app.get("/api/chat/history/{session_id}")
def chat_history(session_id: str, db: Session = Depends(get_db)):
    logs = (
        db.query(ChatLog)
        .filter(ChatLog.session_id == session_id)
        .order_by(ChatLog.timestamp.asc(), ChatLog.id.asc())
        .all()
    )
    return {
        "session_id": session_id,
        "exchanges": [
            {
                "user_message": row.user_message,
                "answer": row.answer,
                "matched_category": row.matched_category,
                "score": row.score,
                "sources": json.loads(row.sources_json or "[]"),
                "fallback_used": row.fallback_used,
                "crisis_triggered": row.crisis_triggered,
                "timestamp": (
                    row.timestamp.replace(tzinfo=timezone.utc).isoformat()
                    if row.timestamp.tzinfo is None
                    else row.timestamp.isoformat()
                ),
            }
            for row in logs
        ],
    }


# ---------------------------------------------------------------------------
# HTML Page Routes
# ---------------------------------------------------------------------------


@app.get("/")
def serve_chat_ui():
    return FileResponse(settings.base_dir / "static" / "index.html")


@app.get("/admin/login")
def serve_admin_login():
    return FileResponse(settings.base_dir / "static" / "admin" / "login.html")


@app.get("/admin")
def serve_admin_panel(request: Request, db: Session = Depends(get_db)):
    if not get_admin_from_request(request, db):
        return RedirectResponse(url="/admin/login", status_code=302)
    return FileResponse(settings.base_dir / "static" / "admin" / "index.html")
