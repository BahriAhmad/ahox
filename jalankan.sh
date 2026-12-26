#!/usr/bin/env bash
# Jalankan AHOX versi instan di browser. Pertama kali: pasang pustaka otomatis. Berhenti: Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")"
command -v ffmpeg >/dev/null || { echo "ffmpeg belum terpasang. Pasang dulu, lalu ulangi." >&2; exit 1; }
if ! .venv/bin/python -c "import streamlit, cv2, reedsolo, cryptography, skimage, pandas" 2>/dev/null; then
  echo "Menyiapkan pustaka (sekali saja, beberapa menit)..."
  [ -x .venv/bin/python ] || python3 -m venv .venv
  if command -v uv >/dev/null; then uv pip install -p .venv -r requirements.txt
  else .venv/bin/python -m pip install -r requirements.txt; fi
fi
# showEmailPrompt=false: lewati pertanyaan email Streamlit yang menahan start pertama
exec .venv/bin/python -m streamlit run app_instan.py --server.showEmailPrompt false "$@"
