@echo off
REM SatyaSetu AI - 1-click setup & launch (Windows)
REM Creates a venv, installs dependencies, generates sample PDFs, builds the
REM hybrid index and opens the Streamlit UI at http://localhost:8501
setlocal EnableExtensions
cd /d "%~dp0"
set PYTHONUTF8=1

echo ==============================================================
echo   SatyaSetu AI - Bridging Enterprise Knowledge with
echo                  Zero-Hallucination Truth.
echo ==============================================================

if exist ".venv\Scripts\python.exe" goto :venv_ready

REM 1. Pick a Python between 3.10 and 3.13 (PyTorch wheels are required)
set "PY="
for %%V in (3.12 3.11 3.13 3.10) do call :try_py %%V
if not defined PY (
  python -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo ERROR: Python 3.10 - 3.13 is required. Install Python 3.12 from https://www.python.org/downloads/
  pause
  exit /b 1
)
echo [1/5] Creating virtual environment with: %PY%
%PY% -m venv .venv
if errorlevel 1 (
  echo ERROR: could not create the virtual environment.
  pause
  exit /b 1
)

:venv_ready
set "VPY=.venv\Scripts\python.exe"

REM 2. Dependencies (installed once; delete .venv to reinstall)
if exist ".venv\.satyasetu_deps" goto :deps_ready
echo [2/5] Installing dependencies (first run takes a few minutes)...
"%VPY%" -m pip install --upgrade pip --quiet
"%VPY%" -m pip install --quiet -r requirements.txt
if errorlevel 1 (
  echo ERROR: dependency installation failed. See the messages above.
  pause
  exit /b 1
)
type nul > ".venv\.satyasetu_deps"
goto :env_step
:deps_ready
echo [2/5] Dependencies already installed.

:env_step
REM 3. .env with the free Groq key
if not exist ".env" copy /y ".env.example" ".env" >nul
findstr /r /c:"^GROQ_API_KEY=..*" ".env" >nul 2>&1 && goto :key_ready
findstr /r /c:"^GOOGLE_API_KEY=..*" ".env" >nul 2>&1 && goto :key_ready
echo.
echo [3/5] No API key found in .env. Get a FREE key at https://console.groq.com/keys
set "SATYA_KEY="
set /p "SATYA_KEY=      Paste your GROQ_API_KEY (or press Enter to add it later in the UI): "
if not defined SATYA_KEY goto :data_step
"%VPY%" -c "import os,pathlib,re; p=pathlib.Path('.env'); k=os.environ['SATYA_KEY'].strip(); p.write_text(re.sub(r'(?m)^GROQ_API_KEY=.*$', lambda m: 'GROQ_API_KEY='+k, p.read_text()))"
echo       Saved to .env
goto :data_step
:key_ready
echo [3/5] API key found in .env

:data_step
REM 4. Sample data + index
echo [4/5] Generating sample enterprise PDFs and evaluation dataset...
"%VPY%" scripts\generate_sample_data.py
if errorlevel 1 (
  echo ERROR: sample data generation failed.
  pause
  exit /b 1
)
if exist "qdrant_db\bm25_index.pkl" (
  echo       Index already exists ^(run: .venv\Scripts\python -m src.ingestion.indexer --reset to rebuild^)
) else (
  echo       Building hybrid index ^(Qdrant dense + BM25^)...
  "%VPY%" -m src.ingestion.indexer
  if errorlevel 1 (
    echo ERROR: indexing failed.
    pause
    exit /b 1
  )
)

REM 5. Launch UI
echo [5/5] Launching SatyaSetu AI at http://localhost:8501  (Ctrl+C to stop)
"%VPY%" -m streamlit run ui\app.py --server.port 8501 --browser.gatherUsageStats false
pause
exit /b 0

:try_py
if defined PY goto :eof
py -%1 -c "import sys" >nul 2>&1 && set "PY=py -%1"
goto :eof
