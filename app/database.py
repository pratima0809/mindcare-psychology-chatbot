"""SQLAlchemy engine, session factory, and database initialization helpers."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import (
    DEFAULT_CATEGORIES,
    settings,
)

# SQLite requires check_same_thread=False when shared across FastAPI worker threads.
connect_args = (
    {"check_same_thread": False}
    if settings.database_url.startswith("sqlite")
    else {}
)

engine = create_engine(settings.database_url, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Declarative base for all SQLAlchemy ORM models."""


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_runtime_settings(db: Session) -> dict[str, str]:
    """Read runtime-editable settings from SQLite with config.py fallbacks."""
    from app.models import AppSetting

    defaults = {
        "similarity_threshold": str(settings.similarity_threshold),
        "fallback_enabled": "true" if settings.fallback_enabled else "false",
        "system_prompt": settings.system_prompt,
        "helpline_text": settings.helpline_text,
    }
    rows = db.query(AppSetting).all()
    for row in rows:
        defaults[row.key] = row.value
    return defaults


def init_db() -> None:
    """Create database tables and seed defaults (categories, settings, admin)."""
    from admin.auth import hash_password
    from app.models import AppSetting, Category, Document, User
    from ingestion.extractors import SUPPORTED_EXTENSIONS, extract_text
    from ingestion.index_documents import resolve_category_name
    from ingestion.vector_store import vector_store

    settings.ensure_directories()
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        # 1. Seed default categories if none exist yet.
        if db.query(Category).count() == 0:
            for name in DEFAULT_CATEGORIES:
                db.add(Category(name=name))
            db.commit()

        # 2. Seed runtime settings if missing.
        default_settings = {
            "similarity_threshold": str(settings.similarity_threshold),
            "fallback_enabled": "true" if settings.fallback_enabled else "false",
            "system_prompt": settings.system_prompt,
            "helpline_text": settings.helpline_text,
        }
        existing_keys = {row.key for row in db.query(AppSetting).all()}
        for key, value in default_settings.items():
            if key not in existing_keys:
                db.add(AppSetting(key=key, value=value))
        db.commit()

        # 3. Seed or sync the admin user from .env so password/username edits take effect on restart.
        admin_user = db.query(User).filter(User.is_admin.is_(True)).first()
        if admin_user is None:
            db.add(
                User(
                    username=settings.admin_username.strip(),
                    password_hash=hash_password(settings.admin_password),
                    is_admin=True,
                )
            )
            db.commit()
        else:
            from admin.auth import verify_password

            target_username = settings.admin_username.strip()
            changed = False
            if admin_user.username != target_username:
                admin_user.username = target_username
                changed = True
            if not verify_password(settings.admin_password, admin_user.password_hash):
                admin_user.password_hash = hash_password(settings.admin_password)
                changed = True
            if changed:
                db.commit()

        # 4. Sync pre-existing files in data/documents/ on first startup if DB has 0 docs.
        if db.query(Document).count() == 0 and settings.documents_dir.exists():
            # Clear any leftover CLI-only chunks so Chroma stays 1:1 with SQLite Document IDs.
            vector_store.reset_collection()
            categories_by_name = {
                c.name: c for c in db.query(Category).all()
            }
            for cat_dir in sorted(settings.documents_dir.iterdir()):
                if not cat_dir.is_dir():
                    continue
                cat_name = resolve_category_name(cat_dir.name)
                category = categories_by_name.get(cat_name)
                if not category:
                    category = Category(name=cat_name)
                    db.add(category)
                    db.commit()
                    db.refresh(category)
                    categories_by_name[cat_name] = category

                for file_path in sorted(cat_dir.iterdir()):
                    if (
                        not file_path.is_file()
                        or file_path.suffix.lower() not in SUPPORTED_EXTENSIONS
                    ):
                        continue
                    try:
                        text = extract_text(file_path)
                    except Exception:
                        continue
                    doc = Document(
                        filename=file_path.name,
                        original_name=file_path.name,
                        file_path=str(file_path.resolve()),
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
                        text=text,
                    )
                    doc.chunk_count = chunks
                    db.commit()
