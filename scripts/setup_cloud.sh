#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" == "Linux" ]]; then
  if [[ "$(id -u)" == "0" ]]; then
    apt-get update -qq
    apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk python3-venv
  else
    sudo apt-get update -qq
    sudo apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk python3-venv
  fi
elif [[ "$(uname -s)" == "Darwin" ]]; then
  command -v ffmpeg >/dev/null || { echo '请先安装 FFmpeg：brew install ffmpeg'; exit 1; }
else
  echo '自动安装支持 Ubuntu/Debian Linux 和 macOS。'; exit 1
fi
geo_python="$(command -v python3.12 || command -v python3)"
"$geo_python" -c 'import sys; assert (3, 11) <= sys.version_info[:2] <= (3, 12), "请在云端环境中选择 Python 3.12（也支持 3.11）"'
"$geo_python" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
if [[ "${1:-}" == "--with-asr" ]]; then
  .venv/bin/python -m pip install -r requirements-asr.txt
  .venv/bin/python scripts/download_models.py --rvm --asr small
else
  .venv/bin/python -m pip install -r requirements.txt
  .venv/bin/python scripts/download_models.py --rvm
fi
.venv/bin/python -m unittest discover -s tests -v
echo '环境已准备好；运行时使用 .venv/bin/python make_video.py。'
