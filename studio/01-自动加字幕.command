#!/bin/zsh

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
script_dir="${0:A:h}"
python_bin="$script_dir/.venv/bin/python"

finish() {
  local result_code="$1"
  print
  read -r "?按回车关闭此窗口…"
  exit "$result_code"
}

cd -- "$script_dir" || { print -u2 "无法进入工作流文件夹。"; finish 1; }
print "完整口播工作流 · 全文字幕 → 选择背景 → 左右镜像 → 0.93 倍速；新背景先预览"
if [[ ! -x "$python_bin" ]]; then
  print -u2 "缺少本机运行环境：.venv/bin/python。请恢复完整工作流文件夹或完成环境配置后重试。"
  finish 1
fi
if [[ ! -f "$script_dir/workflow.py" || ! -f "$script_dir/设置.json" ]]; then
  print -u2 "工作流文件不完整：需要 workflow.py 和 设置.json，请恢复文件后重试。"
  finish 1
fi
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  print -u2 "缺少 FFmpeg 或 ffprobe。请先完成 FFmpeg 配置后重试；本入口不会自动安装软件。"
  finish 1
fi
if ! "$python_bin" -c 'import importlib.util, sys; sys.exit(0 if all(importlib.util.find_spec(m) for m in ("mlx_whisper", "PIL")) else 1)'; then
  print -u2 "运行环境缺少 mlx-whisper 或 Pillow，请修复 .venv 依赖后重试。"
  finish 1
fi

"$python_bin" -u "$script_dir/workflow.py" run --choose --choose-background --reveal
result_code=$?
if (( result_code != 0 )); then
  print -u2 "未完成，请查看上方错误信息。"
fi
finish "$result_code"
