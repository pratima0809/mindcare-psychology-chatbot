"""Admin API routes for auth, categories, documents, logs, stats, and settings."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from admin.auth import (
    COOKIE_NAME,
    create_access_token,
    get_current_admin,
    verify_password,
)
from app.config import settings
from app.database import get_db, get_runtime_settings
from app.models import AppSetting, Category, ChatLog, Document, User
from ingestion.extractors import SUPPORTED_EXTENSIONS, extract_text
from ingestion.vector_store import vector_store

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _iso_utc(dt: datetime) -> str:
    """Ensure SQLite naive UTC datetimes serialize with explicit +00:00 offset."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.isoformat()


# ---------------------------------------------------------------------------
# Request / Response Schemas
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str
    password: str


class CategoryPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)


class SettingsPayload(BaseModel):
    similarity_threshold: float = Field(..., ge=0.0, le=1.0)
    fallback_enabled: bool
    system_prompt: str = Field(..., min_length=10)
    helpline_text: str = Field(..., min_length=5)


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = (
        db.query(User)
        .filter(User.username == payload.username.strip(), User.is_admin.is_(True))
        .first()
    )
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    token = create_access_token(user.username)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=settings.jwt_expire_minutes * 60,
        path="/",
    )
    return {"username": user.username, "authenticated": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"authenticated": False}


@router.get("/me")
def me(admin: User = Depends(get_current_admin)):
    return {"username": admin.username, "is_admin": admin.is_admin}


# ---------------------------------------------------------------------------
# Dashboard Stats
# ---------------------------------------------------------------------------


@router.get("/stats")
def get_stats(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    total_chats = db.query(ChatLog).count()
    crisis_chats = db.query(ChatLog).filter(ChatLog.crisis_triggered.is_(True)).count()
    fallback_chats = db.query(ChatLog).filter(ChatLog.fallback_used.is_(True)).count()
    document_chats = (
        db.query(ChatLog)
        .filter(
            ChatLog.crisis_triggered.is_(False),
            ChatLog.fallback_used.is_(False),
            ChatLog.matched_category.is_not(None),
        )
        .count()
    )
    declined_chats = max(0, total_chats - crisis_chats - fallback_chats - document_chats)

    doc_pct = round((document_chats / total_chats) * 100, 1) if total_chats else 0.0
    fallback_pct = round((fallback_chats / total_chats) * 100, 1) if total_chats else 0.0
    crisis_pct = round((crisis_chats / total_chats) * 100, 1) if total_chats else 0.0

    category_rows = (
        db.query(ChatLog.matched_category, func.count(ChatLog.id))
        .filter(ChatLog.matched_category.is_not(None))
        .group_by(ChatLog.matched_category)
        .all()
    )
    chats_per_category = {cat: count for cat, count in category_rows}

    return {
        "total_chats": total_chats,
        "document_chats": document_chats,
        "fallback_chats": fallback_chats,
        "crisis_chats": crisis_chats,
        "declined_chats": declined_chats,
        "document_pct": doc_pct,
        "fallback_pct": fallback_pct,
        "crisis_pct": crisis_pct,
        "chats_per_category": chats_per_category,
        "total_documents": db.query(Document).count(),
        "total_categories": db.query(Category).count(),
        "total_chunks": vector_store.count(),
    }


# ---------------------------------------------------------------------------
# Categories CRUD
# ---------------------------------------------------------------------------


@router.get("/categories")
def list_categories(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    categories = db.query(Category).order_by(Category.id.asc()).all()
    counts = dict(
        db.query(Document.category_id, func.count(Document.id))
        .group_by(Document.category_id)
        .all()
    )
    return [
        {
            "id": cat.id,
            "name": cat.name,
            "document_count": counts.get(cat.id, 0),
            "created_at": _iso_utc(cat.created_at),
        }
        for cat in categories
    ]


@router.post("/categories", status_code=status.HTTP_201_CREATED)
def create_category(
    payload: CategoryPayload,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    name = payload.name.strip()
    existing = db.query(Category).filter(func.lower(Category.name) == name.lower()).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Category '{name}' already exists.",
        )
    category = Category(name=name)
    db.add(category)
    db.commit()
    db.refresh(category)
    return {"id": category.id, "name": category.name, "document_count": 0}


@router.put("/categories/{category_id}")
def rename_category(
    category_id: int,
    payload: CategoryPayload,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    category = db.query(Category).filter(Category.id == category_id).first()
    if not category:
        raise HTTPException(status_code=404, detail="Category not found.")

    new_name = payload.name.strip()
    duplicate = (
        db.query(Category)
        .filter(func.lower(Category.name) == new_name.lower(), Category.id != category_id)
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Category '{new_name}' already exists.",
        )

    old_name = category.name
    category.name = new_name
    db.commit()
    # Keep ChromaDB chunk metadata aligned with the renamed category.
    updated_chunks = vector_store.rename_category(old_name, new_name)
    return {
        "id": category.id,
        "name": category.name,
        "updated_chunks": updated_chunks,
    }


@router.delete("/categories/{category_id}")
def delete_category(
    category_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    category = db.query(Category).filter(Category.id == category_id).first()
    if not category:
        raise HTTPException(status_code=404, detail="Category not found.")

    assigned_count = (
        db.query(Document).filter(Document.category_id == category_id).count()
    )
    if assigned_count > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Cannot delete '{category.name}' while {assigned_count} document(s) "
                "are assigned to it. Delete those documents first."
            ),
        )

    db.delete(category)
    db.commit()
    return {"deleted": True, "id": category_id}


# ---------------------------------------------------------------------------
# Documents Management & Re-indexing
# ---------------------------------------------------------------------------


@router.get("/documents")
def list_documents(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    docs = db.query(Document).order_by(Document.uploaded_at.desc()).all()
    return [
        {
            "id": doc.id,
            "original_name": doc.original_name,
            "category_id": doc.category_id,
            "category": doc.category.name if doc.category else "Unknown",
            "chunk_count": doc.chunk_count,
            "uploaded_at": _iso_utc(doc.uploaded_at),
        }
        for doc in docs
    ]


@router.post("/documents/upload", status_code=status.HTTP_201_CREATED)
async def upload_document(
    category_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    category = db.query(Category).filter(Category.id == category_id).first()
    if not category:
        raise HTTPException(status_code=404, detail="Selected category does not exist.")

    original_name = Path(file.filename or "document.txt").name
    suffix = Path(original_name).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{suffix}'. Upload PDF, HTML, or TXT.",
        )

    settings.ensure_directories()
    stored_name = f"{uuid.uuid4().hex[:10]}_{original_name}"
    target_path = settings.documents_dir / stored_name
    content_bytes = await file.read()
    target_path.write_bytes(content_bytes)

    try:
        extracted_text = extract_text(target_path)
    except ValueError as exc:
        target_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    doc = Document(
        filename=stored_name,
        original_name=original_name,
        file_path=str(target_path.resolve()),
        category_id=category.id,
        chunk_count=0,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    chunks = vector_store.index_document(
        doc_id=doc.id,
        source_name=doc.original_name,
        category=category.name,
        text=extracted_text,
    )
    doc.chunk_count = chunks
    db.commit()

    return {
        "id": doc.id,
        "original_name": doc.original_name,
        "category": category.name,
        "chunk_count": doc.chunk_count,
    }


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    vector_store.delete_document_chunks(doc.id)
    Path(doc.file_path).unlink(missing_ok=True)
    db.delete(doc)
    db.commit()
    return {"deleted": True, "id": doc_id}


@router.post("/documents/reindex")
def reindex_all_documents(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    """Rebuild the entire ChromaDB collection from all saved document records."""
    vector_store.reset_collection()
    docs = db.query(Document).all()
    indexed_docs = 0
    total_chunks = 0
    skipped: list[str] = []

    for doc in docs:
        file_path = Path(doc.file_path)
        if not file_path.exists():
            doc.chunk_count = 0
            skipped.append(doc.original_name)
            continue
        text = extract_text(file_path)
        chunks = vector_store.index_document(
            doc_id=doc.id,
            source_name=doc.original_name,
            category=doc.category.name if doc.category else "Uncategorized",
            text=text,
        )
        doc.chunk_count = chunks
        indexed_docs += 1
        total_chunks += chunks

    db.commit()
    return {
        "reindexed_documents": indexed_docs,
        "total_chunks": total_chunks,
        "skipped_missing_files": skipped,
    }


# ---------------------------------------------------------------------------
# Chat Logs & Full Conversation View
# ---------------------------------------------------------------------------


@router.get("/logs")
def list_chat_logs(
    fallback_used: bool | None = Query(default=None),
    crisis_triggered: bool | None = Query(default=None),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    query = db.query(ChatLog)
    if fallback_used is not None:
        query = query.filter(ChatLog.fallback_used.is_(fallback_used))
    if crisis_triggered is not None:
        query = query.filter(ChatLog.crisis_triggered.is_(crisis_triggered))
    if category:
        query = query.filter(ChatLog.matched_category == category)
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            ChatLog.user_message.ilike(term) | ChatLog.answer.ilike(term)
        )

    logs = query.order_by(ChatLog.timestamp.desc()).limit(limit).all()
    return [
        {
            "id": log.id,
            "session_id": log.session_id,
            "timestamp": _iso_utc(log.timestamp),
            "user_message": log.user_message,
            "answer": log.answer,
            "matched_category": log.matched_category,
            "score": log.score,
            "sources": json.loads(log.sources_json or "[]"),
            "fallback_used": log.fallback_used,
            "crisis_triggered": log.crisis_triggered,
        }
        for log in logs
    ]


@router.get("/logs/session/{session_id}")
def get_session_conversation(
    session_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    logs = (
        db.query(ChatLog)
        .filter(ChatLog.session_id == session_id)
        .order_by(ChatLog.timestamp.asc(), ChatLog.id.asc())
        .all()
    )
    if not logs:
        raise HTTPException(status_code=404, detail="Conversation session not found.")
    return {
        "session_id": session_id,
        "exchanges": [
            {
                "id": log.id,
                "timestamp": _iso_utc(log.timestamp),
                "user_message": log.user_message,
                "answer": log.answer,
                "matched_category": log.matched_category,
                "score": log.score,
                "sources": json.loads(log.sources_json or "[]"),
                "fallback_used": log.fallback_used,
                "crisis_triggered": log.crisis_triggered,
            }
            for log in logs
        ],
    }


# ---------------------------------------------------------------------------
# Runtime Settings
# ---------------------------------------------------------------------------


@router.get("/settings")
def get_admin_settings(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    raw = get_runtime_settings(db)
    return {
        "similarity_threshold": float(raw["similarity_threshold"]),
        "fallback_enabled": raw["fallback_enabled"].lower() == "true",
        "system_prompt": raw["system_prompt"],
        "helpline_text": raw["helpline_text"],
    }


@router.put("/settings")
def update_admin_settings(
    payload: SettingsPayload,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
):
    updates = {
        "similarity_threshold": str(round(payload.similarity_threshold, 4)),
        "fallback_enabled": "true" if payload.fallback_enabled else "false",
        "system_prompt": payload.system_prompt.strip(),
        "helpline_text": payload.helpline_text.strip(),
    }
    for key, value in updates.items():
        row = db.query(AppSetting).filter(AppSetting.key == key).first()
        if row:
            row.value = value
        else:
            db.add(AppSetting(key=key, value=value))
    db.commit()
    return {
        "similarity_threshold": float(updates["similarity_threshold"]),
        "fallback_enabled": payload.fallback_enabled,
        "system_prompt": updates["system_prompt"],
        "helpline_text": updates["helpline_text"],
    }
