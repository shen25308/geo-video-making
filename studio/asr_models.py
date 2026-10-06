"""Resolve ASR models; reuse the digital-human Whisper weights entirely offline."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


DEFAULT_ENGINE = "digital-human-whisper-tiny"
DEFAULT_DIGITAL_HUMAN_MODEL = "~/.agents/digital-human/engine/musetalk-metal/models/whisper"
CONVERSION_VERSION = 1
TINY_DIMENSIONS = {
    "n_mels": 80,
    "n_audio_ctx": 1500,
    "n_audio_state": 384,
    "n_audio_head": 6,
    "n_audio_layer": 4,
    "n_vocab": 51865,
    "n_text_ctx": 448,
    "n_text_state": 384,
    "n_text_head": 6,
    "n_text_layer": 4,
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def describe_model(config: dict) -> str:
    engine = config.get("asr_engine", DEFAULT_ENGINE)
    if engine == "digital-human-whisper-tiny":
        return "数字人套装 Whisper tiny（本地原权重，识别结果需校对）"
    if engine == "mlx-whisper-turbo":
        return str(config.get("model", "mlx-community/whisper-large-v3-turbo-q4"))
    raise ValueError(f"不支持的识别引擎：{engine}")


def _source_identity(source: Path) -> dict:
    required = ("config.json", "pytorch_model.bin")
    missing = [name for name in required if not (source / name).is_file()]
    if missing:
        raise RuntimeError(
            f"数字人语音识别模型不完整：{source}\n缺少：{'、'.join(missing)}。"
            "请修正设置.json 中的 digital_human_model；不会下载或替换为其他模型。"
        )
    return {
        "conversion_version": CONVERSION_VERSION,
        "engine": "digital-human-whisper-tiny",
        "source_path": str(source),
        "source_sha256": {name: _sha256(source / name) for name in required},
    }


def _valid_cache(target: Path, identity: dict) -> bool:
    try:
        record = json.loads((target / "来源.json").read_text(encoding="utf-8"))
        if any(record.get(key) != value for key, value in identity.items()):
            return False
        if json.loads((target / "config.json").read_text(encoding="utf-8")) != TINY_DIMENSIONS:
            return False
        weights = target / "weights.safetensors"
        return weights.is_file() and record.get("mlx_weights_sha256") == _sha256(weights)
    except (OSError, ValueError, TypeError):
        return False


def _convert_tiny(source: Path, target: Path, identity: dict) -> None:
    import mlx.core as mx
    from mlx.utils import tree_flatten
    from mlx_whisper.whisper import ModelDimensions, Whisper, sinusoids
    import numpy as np
    import torch

    config = json.loads((source / "config.json").read_text(encoding="utf-8"))
    fields = {
        "n_mels": "num_mel_bins", "n_audio_ctx": "max_source_positions",
        "n_audio_state": "d_model", "n_audio_head": "encoder_attention_heads",
        "n_audio_layer": "encoder_layers", "n_vocab": "vocab_size",
        "n_text_ctx": "max_target_positions", "n_text_state": "d_model",
        "n_text_head": "decoder_attention_heads", "n_text_layer": "decoder_layers",
    }
    dimensions = {name: config.get(field) for name, field in fields.items()}
    if config.get("model_type") != "whisper" or dimensions != TINY_DIMENSIONS:
        raise ValueError("该目录不是支持的多语言 Whisper tiny 模型，请检查 digital_human_model。")

    # Load tensor data only. The original digital-human environment remains untouched.
    original = torch.load(source / "pytorch_model.bin", map_location="cpu", weights_only=True)
    if not isinstance(original, dict) or not all(torch.is_tensor(v) for v in original.values()):
        raise ValueError("数字人 Whisper checkpoint 不是完整的张量字典。")
    positional_key = "model.encoder.embed_positions.weight"
    if positional_key not in original:
        raise ValueError("数字人 Whisper checkpoint 缺少编码器位置编码。")
    positions = original[positional_key].numpy()
    fixed_positions = np.asarray(sinusoids(dimensions["n_audio_ctx"], dimensions["n_audio_state"]))
    # MLX generates this fixed, non-learned tensor instead of loading it.
    if positions.shape != fixed_positions.shape or not np.allclose(positions, fixed_positions, atol=0.002, rtol=0):
        raise ValueError("编码器位置编码与 Whisper tiny 不兼容，已停止转换。")

    replacements = (
        ("encoder.layer_norm.", "encoder.ln_post."),
        ("decoder.layer_norm.", "decoder.ln."),
        ("decoder.embed_tokens.weight", "decoder.token_embedding.weight"),
        ("decoder.embed_positions.weight", "decoder.positional_embedding"),
        (".layers.", ".blocks."),
        (".self_attn_layer_norm.", ".attn_ln."),
        (".encoder_attn_layer_norm.", ".cross_attn_ln."),
        (".self_attn.", ".attn."), (".encoder_attn.", ".cross_attn."),
        (".k_proj.", ".key."), (".v_proj.", ".value."),
        (".q_proj.", ".query."), (".out_proj.", ".out."),
        (".final_layer_norm.", ".mlp_ln."),
        (".fc1.", ".mlp1."), (".fc2.", ".mlp2."),
    )
    weights = {}
    for original_name, value in original.items():
        if original_name == positional_key:
            continue
        if original_name == "proj_out.weight":
            embedding = original.get("model.decoder.embed_tokens.weight")
            if embedding is None or not torch.equal(value, embedding):
                raise ValueError("该 Whisper checkpoint 的输出层未共享词嵌入，无法安全转换。")
            continue
        name = original_name.removeprefix("model.")
        for old, new in replacements:
            name = name.replace(old, new)
        if re.fullmatch(r"encoder.conv[12].weight", name):
            value = value.permute(0, 2, 1)
        if name in weights:
            raise ValueError(f"模型张量名称重复：{name}")
        weights[name] = mx.array(value.numpy()).astype(mx.float16)

    model = Whisper(ModelDimensions(**dimensions), dtype=mx.float16)
    expected = dict(tree_flatten(model.parameters()))
    # Non-learned timestamp head selection, provided by the installed MLX runtime.
    weights["alignment_heads"] = expected["alignment_heads"]
    missing = sorted(set(expected) - set(weights))
    extra = sorted(set(weights) - set(expected))
    if missing or extra:
        raise ValueError(f"数字人 Whisper 权重不完整或不兼容。缺少：{missing}；多出：{extra}")
    for name, value in weights.items():
        if value.shape != expected[name].shape:
            raise ValueError(f"模型张量形状不兼容：{name}，{value.shape} != {expected[name].shape}")

    target.parent.mkdir(parents=True, exist_ok=True)
    # Complete and verify a new conversion before updating an existing cache.
    with tempfile.TemporaryDirectory(prefix=".digital-human-whisper-", dir=target.parent) as scratch:
        staging = Path(scratch)
        mx.save_safetensors(str(staging / "weights.safetensors"), weights)
        (staging / "config.json").write_text(json.dumps(dimensions, indent=2) + "\n", encoding="utf-8")
        record = dict(identity, mlx_weights_sha256=_sha256(staging / "weights.safetensors"),
                      weight_dtype="float16", source_tensor_count=len(original),
                      converted_tensor_count=len(weights))
        (staging / "来源.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if _source_identity(source) != identity:
            raise RuntimeError("转换期间数字人原模型文件发生变化，请重试。")
        target.mkdir(parents=True, exist_ok=True)
        for name in ("weights.safetensors", "config.json", "来源.json"):
            os.replace(staging / name, target / name)


def prepare_model(config: dict, base: Path) -> Path:
    """Return a local MLX model path; tiny never downloads or silently falls back."""
    base = Path(base).expanduser().resolve()
    engine = config.get("asr_engine", DEFAULT_ENGINE)
    if engine == "digital-human-whisper-tiny":
        source = Path(config.get("digital_human_model", DEFAULT_DIGITAL_HUMAN_MODEL)).expanduser()
        if not source.is_absolute():
            source = base / source
        source = source.resolve()
        identity = _source_identity(source)
        target = base / ".models" / "digital-human-whisper-tiny"
        if not _valid_cache(target, identity):
            print("首次准备：复用数字人套装的 Whisper tiny 权重，转换为本机 MLX 格式（不下载模型）…", flush=True)
            try:
                _convert_tiny(source, target, identity)
            except Exception as exc:
                raise RuntimeError(f"无法复用数字人 Whisper 模型：{exc}\n没有下载或切换其他模型。") from exc
        return target
    if engine == "mlx-whisper-turbo":
        repo = config.get("model", "mlx-community/whisper-large-v3-turbo-q4")
        target = base / ".models" / repo.rsplit("/", 1)[-1]
        if (target / "config.json").is_file() and (
            (target / "weights.safetensors").is_file() or (target / "weights.npz").is_file()
        ):
            return target
        print("首次使用：下载所选 Whisper 模型，之后复用本地文件…", flush=True)
        from huggingface_hub import snapshot_download
        snapshot_download(repo, local_dir=target, allow_patterns=["config.json", "*.safetensors", "*.npz"])
        if not (target / "config.json").is_file() or not (
            (target / "weights.safetensors").is_file() or (target / "weights.npz").is_file()
        ):
            raise RuntimeError(f"所选模型文件不完整：{target}")
        return target
    raise ValueError(f"不支持的 asr_engine：{engine}。可选 digital-human-whisper-tiny 或 mlx-whisper-turbo。")
