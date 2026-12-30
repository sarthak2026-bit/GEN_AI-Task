# SatyaSetu AI - Bridging Enterprise Knowledge with Zero-Hallucination Truth.
# One image serves both the Streamlit UI (default) and the FastAPI service.
FROM python:3.11-slim

LABEL org.opencontainers.image.title="satyasetu-ai" \
      org.opencontainers.image.description="SatyaSetu AI - Self-Correcting Multi-Agent Enterprise RAG System"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    QDRANT_PATH=/app/storage/qdrant_db \
    BM25_PATH=/app/storage/bm25_index.pkl \
    SATYASETU_LIBRARY_DIR=/app/storage/library

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# CPU-only PyTorch first (avoids ~2 GB of CUDA libraries), then the rest.
COPY requirements.txt .
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements.txt

# Bake the embedding + reranker models into the image for fast, offline-capable starts.
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('BAAI/bge-small-en-v1.5'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')"

COPY . .
RUN python scripts/generate_sample_data.py \
    && useradd --create-home --uid 1000 satya \
    && mkdir -p /app/storage /app/results \
    && chown -R satya:satya /app
USER satya

EXPOSE 8501 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
  CMD curl -fs http://localhost:8501/_stcore/health || curl -fs http://localhost:8000/healthz || exit 1

# Default: build the index if missing, then start the Streamlit UI.
CMD ["sh", "-c", "[ -f \"$BM25_PATH\" ] || python -m src.ingestion.indexer; exec streamlit run ui/app.py --server.port 8501 --server.address 0.0.0.0 --browser.gatherUsageStats false"]
