#!/bin/zsh
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
python3 scripts/download_results.py
open downloads
echo '下载完成。按回车关闭。'
read -r answer
