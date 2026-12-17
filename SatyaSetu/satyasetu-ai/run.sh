#!/usr/bin/env bash
# SatyaSetu AI - 1-click setup & launch (Linux / macOS)
# Creates a venv, installs dependencies, generates sample PDFs, builds the
# hybrid index and opens the Streamlit UI at http://localhost:8501
set -euo pipefail
cd "$(dirname "$0")"

echo "=============================================================="
echo "  SatyaSetu AI - Bridging Enterprise Knowledge with"
echo "                 Zero-Hallucination Truth."
echo "=============================================================="

# 1. Pick a Python between 3.10 and 3.13 (PyTorch wheels are required)
PY=""
for candidate in python3.12 python3.11 python3.13 python3.10 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && \
     "$candidate" -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)' 2>/dev/null; then
    PY="$candidate"; break
  fi
done
if [ -z "$PY" ]; then
  echo "ERROR: Python 3.10 - 3.13 is required. Install it from https://www.python.org/downloads/" >&2
  exit 1
fi
echo "[1/5] Using $($PY --version)"

# 2. Virtual environment + dependencies (installed once; delete .venv to reinstall)
if [ ! -x ".venv/bin/python" ]; then
  "$PY" -m venv .venv
fi
VPY=".venv/bin/python"
if [ ! -f ".venv/.satyasetu_deps" ] || [ requirements.txt -nt ".venv/.satyasetu_deps" ]; then
  echo "[2/5] Installing dependencies (first run takes a few minutes)..."
  "$VPY" -m pip install --upgrade pip --quiet
  if [ "$(uname -s)" = "Linux" ]; then
    # CPU-only PyTorch keeps the install small (~200 MB instead of ~2 GB of CUDA libs)
    "$VPY" -m pip install --quiet torch --index-url https://download.pytorch.org/whl/cpu
  fi
  "$VPY" -m pip install --quiet -r requirements.txt
  touch .venv/.satyasetu_deps
else
  echo "[2/5] Dependencies already installed."
fi

# 3. .env with the free Groq key
if [ ! -f .env ]; then
  cp .env.example .env
fi
if ! grep -Eq '^GROQ_API_KEY=.+' .env && ! grep -Eq '^GOOGLE_API_KEY=.+' .env; then
  echo
  echo "[3/5] No API key found in .env. Get a FREE key at https://console.groq.com/keys"
  read -r -p "      Paste your GROQ_API_KEY (or press Enter to add it later in the UI): " KEY || KEY=""
  if [ -n "$KEY" ]; then
    SATYA_KEY="$KEY" "$VPY" - <<'PYEOF'
import os, pathlib, re
p = pathlib.Path(".env")
key = os.environ["SATYA_KEY"].strip()
p.write_text(re.sub(r"(?m)^GROQ_API_KEY=.*$", lambda _m: "GROQ_API_KEY=" + key, p.read_text()))
PYEOF
    echo "      Saved to .env"
  fi
else
  echo "[3/5] API key found in .env"
fi

# 4. Sample data + index
echo "[4/5] Generating sample enterprise PDFs and evaluation dataset..."
"$VPY" scripts/generate_sample_data.py
if [ ! -f "qdrant_db/bm25_index.pkl" ]; then
  echo "      Building hybrid index (Qdrant dense + BM25)..."
  "$VPY" -m src.ingestion.indexer
else
  echo "      Index already exists (run: .venv/bin/python -m src.ingestion.indexer --reset to rebuild)"
fi

# 5. Launch UI
echo "[5/5] Launching SatyaSetu AI at http://localhost:8501  (Ctrl+C to stop)"
exec "$VPY" -m streamlit run ui/app.py --server.port 8501 --browser.gatherUsageStats false
