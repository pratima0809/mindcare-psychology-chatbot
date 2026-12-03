FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/app/.cache/huggingface

WORKDIR /app

# Install CPU-only PyTorch first to avoid ~2.5GB of unused CUDA libraries on Render.
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch && \
    pip install --no-cache-dir -r requirements.txt

# Pre-download all-MiniLM-L6-v2 during image build so container startup is fast.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

# Copy application code and tracked starter documents.
COPY app/ ./app/
COPY ingestion/ ./ingestion/
COPY rag/ ./rag/
COPY admin/ ./admin/
COPY static/ ./static/
COPY data/documents/ ./data/documents/
COPY tests/ ./tests/

RUN mkdir -p /app/data/chroma

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
