#!/bin/zsh
# Çift tıkla: gerekiyorsa kurar, sonra uygulamayı açar.
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
if ! command -v ffmpeg >/dev/null; then
  echo "Video kaydı için ffmpeg gerekli. Kurmak için: brew install ffmpeg"; read -r "?Kapatmak için Enter'a bas."; exit 1
fi
if [[ ! -x .venv/bin/python ]]; then
  echo "İlk kurulum yapılıyor, birkaç dakika sürebilir..."
  if command -v uv >/dev/null; then
    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
  else
    python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
  fi || { rm -rf .venv; echo "Kurulum tamamlanamadı."; read -r "?Kapatmak için Enter'a bas."; exit 1; }
fi
exec .venv/bin/python uygulama.py "$@"
