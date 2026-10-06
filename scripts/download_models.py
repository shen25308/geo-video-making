#!/usr/bin/env python3
"""Download optional model assets; never commit model weights."""
import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
RVM_URL = "https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx"
RVM_SHA = "88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rvm", action="store_true")
    p.add_argument("--asr", help="例如 small；需要 requirements-asr.txt")
    a = p.parse_args()
    if not (a.rvm or a.asr):
        p.error("请选择 --rvm 或 --asr small")
    if a.rvm:
        target = ROOT / "studio/.models/rvm/rvm_mobilenetv3_fp32.onnx"
        if not target.exists() or sha(target) != RVM_SHA:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
                pending = Path(scratch) / target.name
                with urlopen(RVM_URL, timeout=120) as response, pending.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
                if sha(pending) != RVM_SHA:
                    raise RuntimeError("RVM 下载校验失败")
                pending.replace(target)
        print("RVM 模型校验通过")
    if a.asr:
        from faster_whisper import download_model
        path = download_model(a.asr, cache_dir=str(ROOT / ".cache/whisper"))
        print(f"语音识别模型已准备：{path}")


if __name__ == "__main__":
    main()
