# MindCare — Category-Based Psychology Support RAG Chatbot

A category-based psychology support chatbot built with FastAPI, ChromaDB, local `sentence-transformers` embeddings, SQLite (via SQLAlchemy), and a provider-agnostic LLM layer (defaulting to Anthropic Claude).

It answers user questions **only from trusted help documents** organized by emotional/situational category. When no verified document meets the similarity threshold, it clearly labels any general AI fallback response as **not** coming from the verified library. Every exchange begins with a two-layer safety check before any retrieval or answering occurs.

---

## Architecture

```mermaid
flowchart TD
    U[User Message] --> S{1. Safety Check<br/>Keywords + LLM Classifier}
    S -- Crisis Triggered --> C[Return Supportive Message<br/>+ Configured Helpline Placeholder]
    C --> L[Log Exchange in SQLite<br/>crisis_triggered=true]
    S -- Safe --> R[2. Embed Query & Search ChromaDB<br/>All Categories, Top 4 Chunks]
    R --> T{3. Best Cosine Score<br/>>= Threshold?}
    T -- Yes --> D[4a. Document Mode LLM<br/>Answer ONLY from Retrieved Chunks<br/>+ Cite Source & Category]
    T -- No --> F{Fallback Enabled<br/>in Settings?}
    F -- Yes --> G[4b. General LLM Fallback<br/>Prefix with Non-Verified Notice]
    F -- No --> P[4c. Polite Decline Message]
    D --> L2[Log Exchange in SQLite]
    G --> L2
    P --> L2
```

---

## Project Structure

```text
Psychology/
├── app/
│   ├── config.py              # Loads .env settings, default categories, prompt & helpline placeholder
│   ├── database.py            # SQLAlchemy SQLite setup & initial seeding
│   ├── models.py              # User, Category, Document, ChatLog, AppSetting ORM models
│   └── main.py                # FastAPI app (/api/chat, static UI & admin page routes)
├── ingestion/
│   ├── extractors.py          # PDF (pypdf), HTML (BeautifulSoup), TXT text extractors
│   ├── chunker.py             # ~500-token chunker with ~50-token overlap
│   ├── vector_store.py        # Persistent ChromaDB wrapper (cosine similarity, all-MiniLM-L6-v2)
│   └── index_documents.py     # CLI script for indexing & retrieval testing
├── rag/
│   ├── llm.py                 # Provider-agnostic LLM interface (Anthropic Claude default)
│   ├── safety.py              # Two-stage crisis screening (keyword patterns + LLM classifier)
│   ├── pipeline.py            # Full 6-step chat pipeline
│   └── cli_chat.py            # Standalone CLI to test chat, safety, and fallback
├── admin/
│   ├── auth.py                # bcrypt password hashing + JWT HttpOnly cookie auth
│   └── routes.py              # Admin APIs (stats, categories, documents, re-index, logs, settings)
├── static/
│   ├── index.html             # Plain HTML/CSS/JS user chat UI
│   ├── css/                   # chat.css & admin.css
│   ├── js/                    # chat.js & admin.js
│   └── admin/                 # login.html & index.html
├── data/
│   ├── documents/             # Category-organized help documents
│   └── chroma/                # Persistent ChromaDB storage
├── tests/
│   └── evaluate.py            # 14-question routing & safety evaluation table
├── requirements.txt
└── .env.example
```

---

## Setup & Running Locally

### 1. Create a Python 3.11+ virtual environment & install dependencies
```bash
/usr/local/bin/python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables
```bash
cp .env.example .env
```
Edit `.env` and fill in:
- `ANTHROPIC_API_KEY` — your Anthropic API key
- `JWT_SECRET_KEY` — a strong random secret
- `ADMIN_PASSWORD` — strong password for the seeded admin user
- `HELPLINE_TEXT` — replace the marked placeholder with **verified** crisis helpline numbers before deployment

### 3. Verify Stage 1–3 CLI tools (optional)
```bash
# Inspect configuration
python -m app.config

# Index documents from data/documents/ and test retrieval
python -m ingestion.index_documents --reset --query "How do I cope after a breakup?"

# Test safety + RAG + fallback from the terminal
python -m rag.cli_chat
```

### 4. Run the web server
```bash
uvicorn app.main:app --reload
```
Open in your browser:
- **Chat UI:** `http://127.0.0.1:8000/`
- **Admin Panel:** `http://127.0.0.1:8000/admin` (redirects to `/admin/login`)
- **API Docs:** `http://127.0.0.1:8000/docs`

### 5. Run the Stage 7 evaluation suite
```bash
python -m tests.evaluate
```

---

## Deploying to Render

This repository includes [Dockerfile](Dockerfile), [.dockerignore](.dockerignore), and [render.yaml](render.yaml) ready for Render deployment:

1. Push this project to a GitHub repository (make sure `.env` is **not** committed — it is in `.gitignore`, while `data/documents/` is tracked).
2. In the [Render Dashboard](https://dashboard.render.com/), click **New + → Blueprint** (or **New + → Web Service** → connect your GitHub repo).
3. Render reads `render.yaml` automatically and prompts you for secret values:
   - `GROQ_API_KEY` — your Groq API key
   - `ADMIN_PASSWORD` — strong admin login password
   - `HELPLINE_TEXT` — replace the placeholder with verified local crisis helpline numbers
4. Click **Deploy**. On first startup, the container automatically initializes SQLite, seeds the admin user, and indexes `data/documents/` into ChromaDB.
5. *(Note on Render Free Tier vs Paid Disks)*: Render's free tier uses an ephemeral filesystem, so starter documents in `data/documents/` are re-indexed cleanly on restarts; to persist newly uploaded admin documents and chat logs across redeploys, upgrade to a Starter plan and uncomment the `disk:` block in `render.yaml`.

---

## Key Design Decisions

1. **Safety check runs first:** Before embedding or retrieval, every user message passes through a deterministic crisis keyword/phrase matcher and an LLM safety classifier. If triggered, normal RAG answering is skipped and a supportive crisis response with configured helpline info is returned immediately.
2. **Cosine similarity + configurable threshold:** ChromaDB is initialized with `hnsw:space: cosine` so distances map cleanly to `similarity = 1 - distance` in `[0.0, 1.0]`. Vector search always returns top-`k` results even for irrelevant questions; the threshold prevents forcing the LLM to answer from weak matches.
3. **~500-token chunking with ~50-token overlap:** Uses the embedding model's own HuggingFace tokenizer (`sentence-transformers/all-MiniLM-L6-v2`) to avoid extra dependencies while keeping complete coping steps intact across chunk boundaries.
4. **Single-category metadata per document:** Every chunk stores `document_id`, `source`, and `category` metadata. Retrieval searches across all categories so users do not have to pre-select a label, while still returning the matched category and exact source citations.
5. **Swappable LLM layer (`rag/llm.py`):** All LLM calls pass through `BaseLLMClient` / `get_llm_client()`, making it easy to add OpenAI, Gemini, or local Ollama without changing the RAG pipeline or FastAPI routes.
6. **Admin auth via `bcrypt` + `HttpOnly` JWT cookie:** Protects all `/api/admin/*` endpoints and `/admin` UI without exposing JWTs in `localStorage`.

---

## Document Sources

Currently, `data/documents/` contains **4 local demo test fixtures** created solely for development and pipeline verification (no external citations or statistics):

- `data/documents/Heartbreak _ relationship breakup/breakup_coping_guide.txt` *(demo fixture)*
- `data/documents/Grief and loss/grief_support_guide.txt` *(demo fixture)*
- `data/documents/Academic _ exam pressure/exam_stress_guide.txt` *(demo fixture)*
- `data/documents/Loneliness and isolation/loneliness_coping_guide.txt` *(demo fixture)*

Replace these fixtures via the Admin Panel (**Documents & Index → Upload & Index**) with your own verified psychology help documents (PDF, HTML, or TXT) before real-world use.

---

## Known Limitations

- **Embedding truncation window:** `all-MiniLM-L6-v2` embeds up to 256 wordpiece tokens per vector, whereas chunks are sized at ~500 tokens for richer LLM context. Key terms appearing only in the second half of a 500-token chunk have less influence on vector retrieval.
- **Single-category tagging:** Each document is assigned one category; documents covering overlapping life situations (e.g., grief and loneliness together) will only carry one primary category label.
- **Helpline placeholder:** Out of the box, `HELPLINE_TEXT` is a marked placeholder (`[PLACEHOLDER - ...]`) and must be populated with verified local crisis numbers before deployment.
- **API key dependency for LLM steps:** Without `ANTHROPIC_API_KEY` set in `.env`, keyword crisis detection and ChromaDB retrieval still run, but LLM safety classification and natural-language answer generation cannot complete.
