"""Chinese caption segmentation and conservative, editable SRT I/O.

ASR words are indivisible timing units. We never invent intermediate word
timestamps, stretch a cue into the following silence, or rewrite edited SRT text.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Iterable

MAX_SECONDS = 100 * 60 * 60 - 0.001
MAX_SRT_BYTES = 8 * 1024 * 1024
MAX_CUES = 100_000
MAX_CUE_CHARS = 10_000
PAUSE_SECONDS = 0.45
_STRONG_END = re.compile(r"[。！？!?；;]$")
_SOFT_END = re.compile(r"[，,、：:]$")
_ASCII_END = re.compile(r"[A-Za-z0-9_./:+%#@=\-]$")
_ASCII_START = re.compile(r"^[A-Za-z0-9_./:+%#@=\-]")
_TIME = r"(\d{2}):(\d{2}):(\d{2}),(\d{3})"
_TIMING = re.compile(rf"^\s*{_TIME}\s+-->\s+{_TIME}\s*$")

try:
    from opencc import OpenCC

    _OPENCC = OpenCC("t2s")
except ImportError:
    _OPENCC = None


def _time(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) and 0 <= result <= MAX_SECONDS else None


def _text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    result = re.sub(r"\s+", " ", value).strip()
    return _OPENCC.convert(result) if _OPENCC is not None else result


def _finish_text(value: str) -> str:
    # Chinese captions usually do not need a comma/full stop at every cut.
    # Keep English periods: stripping one could alter a technical identifier.
    return value.strip().rstrip("，,、。；;").strip()


def _join(left: str, right: str, leading_space: bool = False) -> str:
    if not left:
        return right
    # Preserve an actual English word boundary, without inserting spaces
    # between Chinese words or splitting a token such as llms.txt.
    space = " " if leading_space and _ASCII_END.search(left) and _ASCII_START.search(right) else ""
    return left + space + right


def _has_speech(text: str) -> bool:
    # Percent signs are read aloud and can carry their own ASR duration.
    return any(character.isalnum() for character in text) or text in {"%", "％"}


def _units(words: Any) -> list[dict[str, Any]]:
    if not isinstance(words, list):
        return []
    result: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    leading_punctuation = ""
    for word in words:
        if not isinstance(word, dict):
            continue
        raw = word.get("word", "")
        text = _text(raw)
        start, end = _time(word.get("start")), _time(word.get("end"))
        if not text:
            continue
        space = bool(raw and raw[0].isspace())
        if not _has_speech(text):
            # MLX can assign zero duration to punctuation. Keep its wording,
            # but do not let punctuation itself extend a spoken interval.
            if pending:
                pending[-1]["text"] += text
            elif result:
                result[-1]["text"] += text
            else:
                leading_punctuation += text
            continue
        if start is None or end is None or end < start:
            # Returning no units makes the caller preserve the whole segment;
            # dropping a nonempty word would silently remove spoken content.
            return []
        unit = {"start": start, "end": end, "text": text, "space": space}
        if end == start:
            # DTW alignment, rounded to hundredths by MLX, can give a Chinese
            # character no duration. Attach it only at a genuine shared edge.
            if result and not pending and abs(start - result[-1]["end"]) <= 1e-6:
                result[-1]["text"] = _join(result[-1]["text"], text, space)
            else:
                pending.append(unit)
            continue
        if pending:
            if any(abs(item["start"] - start) > 1e-6 for item in pending):
                return []
            text = _join(_joined(pending), text, space)
            space = pending[0]["space"]
            pending = []
        if leading_punctuation:
            text = leading_punctuation + text
            leading_punctuation = ""
        if result:
            previous = result[-1]
            if end <= previous["end"]:
                return []
            # Consecutive ASCII pieces can be one technical identifier. A
            # real pause still wins; it must not create a long silent caption.
            joined_identifier = (
                not space
                and _ASCII_END.search(previous["text"])
                and _ASCII_START.search(text)
                and start - previous["end"] < PAUSE_SECONDS
            )
            if joined_identifier:
                previous["text"] += text
                previous["end"] = max(previous["end"], end)
                continue
            start = max(start, previous["end"])
        if end > start:
            result.append({"start": start, "end": end, "text": text, "space": space})
    return [] if pending else result


def _joined(units: list[dict[str, Any]]) -> str:
    text = ""
    for unit in units:
        text = _join(text, unit["text"], unit["space"])
    return text


def _segmented(units: list[dict[str, Any]], max_chars: int, max_duration: float) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def emit(count: int | None = None) -> None:
        nonlocal pending
        selected = pending if count is None else pending[:count]
        pending = [] if count is None else pending[count:]
        text = _finish_text(_joined(selected))
        if selected and text and _has_speech(text):
            cues.append({"start": selected[0]["start"], "end": selected[-1]["end"], "text": text, "_space": selected[0]["space"]})

    for unit in units:
        if pending and unit["start"] - pending[-1]["end"] >= PAUSE_SECONDS:
            emit()
        pending.append(unit)
        # An indivisible word may exceed the limit. Keeping its true interval
        # is safer than distributing its characters across fabricated times.
        while len(pending) > 1 and (
            len(_joined(pending)) > max_chars
            or pending[-1]["end"] - pending[0]["start"] > max_duration
        ):
            if (
                (_STRONG_END.search(pending[-1]["text"]) or _SOFT_END.search(pending[-1]["text"]))
                and len(_joined(pending)) <= max_chars + max(2, round(max_chars * 0.25))
                and pending[-1]["end"] - pending[0]["start"] <= max_duration
            ):
                # Do not strand the last character of a clause merely to
                # satisfy an approximate line-length preference.
                break
            cut = len(pending) - 1
            # Prefer an earlier clause boundary to cutting the middle of a
            # Chinese phrase simply because the next word exceeds the budget.
            for position in range(len(pending) - 2, -1, -1):
                prefix = pending[: position + 1]
                if len(_joined(prefix)) >= min(6, max_chars) and (
                    _STRONG_END.search(prefix[-1]["text"])
                    or _SOFT_END.search(prefix[-1]["text"])
                ):
                    cut = position + 1
                    break
            emit(cut)
        if pending and _STRONG_END.search(pending[-1]["text"]):
            emit()
        elif pending and _SOFT_END.search(pending[-1]["text"]) and len(_joined(pending)) >= min(10, max_chars):
            emit()
    if pending:
        emit()
    return cues


def _merge_short_cues(cues: list[dict[str, Any]], max_chars: int, max_duration: float) -> list[dict[str, Any]]:
    """Absorb fleeting tail fragments without moving any audio boundary."""
    merged = [dict(cue) for cue in cues]
    soft_chars = max_chars + max(2, round(max_chars * 0.25))
    soft_duration = max_duration + min(0.8, max_duration * 0.25)

    def combine(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any] | None:
        gap = right["start"] - left["end"]
        text = _join(left["text"], right["text"], right.get("_space", False))
        if not 0 <= gap < 0.2 - 1e-7:
            return None
        if len(text) > soft_chars or right["end"] - left["start"] > soft_duration:
            return None
        return {"start": left["start"], "end": right["end"], "text": text, "_space": left.get("_space", False)}

    index = 0
    while index < len(merged):
        cue = merged[index]
        if cue["end"] - cue["start"] < 0.65 or len(cue["text"]) <= 2:
            # Length-limit tails normally belong to the preceding sentence.
            joined = combine(merged[index - 1], cue) if index else None
            if joined is not None:
                merged[index - 1 : index + 1] = [joined]
                index = max(0, index - 1)
                continue
            joined = combine(cue, merged[index + 1]) if index + 1 < len(merged) else None
            if joined is not None:
                merged[index : index + 2] = [joined]
                continue
        index += 1
    return [{"start": cue["start"], "end": cue["end"], "text": cue["text"]} for cue in merged]


def cues_from_result(result: dict[str, Any], max_chars: int = 22, max_duration: float = 4.5) -> list[dict[str, Any]]:
    """Convert MLX Whisper output to monotonic, non-overlapping caption cues.

    Length/duration are soft limits: an untimed segment or indivisible ASR word
    is kept intact. Invalid entries are dropped, and overlapping intervals are
    trimmed forward without extending any end timestamp.
    """
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 1 <= max_chars <= 1000:
        raise ValueError("每条字幕字数应为 1–1000 的整数")
    duration = _time(max_duration)
    if isinstance(max_duration, bool) or duration is None or duration <= 0:
        raise ValueError("字幕最长时长必须是有效的正数")
    if not isinstance(result, dict):
        raise ValueError("识别结果必须是字典")
    segments = result.get("segments", [])
    if not isinstance(segments, list):
        raise ValueError("识别结果中的 segments 必须是列表")
    cues: list[dict[str, Any]] = []
    last_end = 0.0
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        words = _units(segment.get("words"))
        if words:
            candidates = _segmented(words, max_chars, duration)
        else:
            text = _finish_text(_text(segment.get("text", "")))
            start, end = _time(segment.get("start")), _time(segment.get("end"))
            candidates = [{"start": start, "end": end, "text": text}] if text and _has_speech(text) and start is not None and end is not None else []
        for cue in candidates:
            start = max(last_end, cue["start"])
            end = cue["end"]
            if end <= start:
                continue
            cues.append({"start": start, "end": end, "text": cue["text"], "_space": cue.get("_space", False)})
            last_end = end
            if len(cues) > MAX_CUES:
                raise ValueError("字幕条数过多")
    return _merge_short_cues(cues, max_chars, duration)


def _validate(cues: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    last_end = 0.0
    for index, cue in enumerate(cues, 1):
        if index > MAX_CUES:
            raise ValueError("字幕条数过多")
        if not isinstance(cue, dict):
            raise ValueError(f"第 {index} 条字幕格式无效")
        start, end = _time(cue.get("start")), _time(cue.get("end"))
        text = cue.get("text")
        if start is None or end is None or end <= start:
            raise ValueError(f"第 {index} 条字幕时间无效；结束时间必须晚于开始时间")
        if start < last_end - 0.0000001:
            raise ValueError(f"第 {index} 条字幕与上一条重叠或时间逆序")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"第 {index} 条字幕文字为空")
        if len(text) > MAX_CUE_CHARS or "\x00" in text:
            raise ValueError(f"第 {index} 条字幕文字过长或含无效字符")
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if any(not line.strip() for line in text.split("\n")):
            raise ValueError(f"第 {index} 条字幕正文中含空行；请删除空行")
        result.append({"start": start, "end": end, "text": text})
        last_end = end
    return result


def _format_time(milliseconds: int) -> str:
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def write_srt(cues: Iterable[dict[str, Any]], path: str | Path) -> None:
    """Write UTF-8 SRT after validating every cue (empty input is allowed)."""
    blocks: list[str] = []
    for index, cue in enumerate(_validate(cues), 1):
        start, end = round(cue["start"] * 1000), round(cue["end"] * 1000)
        if end <= start:
            raise ValueError(f"第 {index} 条字幕持续时间不足 1 毫秒")
        blocks.append(f"{index}\n{_format_time(start)} --> {_format_time(end)}\n{cue['text']}")
    payload = ("\n\n".join(blocks) + "\n") if blocks else ""
    if len(payload.encode("utf-8")) > MAX_SRT_BYTES:
        raise ValueError("字幕文件超过 8 MiB")
    Path(path).write_text(payload, encoding="utf-8")


def _parse_time(groups: tuple[str, ...], cue_number: int) -> float:
    hours, minutes, seconds, millis = map(int, groups)
    if minutes > 59 or seconds > 59:
        raise ValueError(f"第 {cue_number} 条字幕时间码超范围（分和秒必须为 00–59）")
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


def read_srt(path: str | Path) -> list[dict[str, Any]]:
    """Read edited UTF-8/UTF-8-BOM SRT, preserving multiline caption text.

    Reject malformed timestamps, duplicate/reversed numbering, empty captions,
    overlapping/reversed intervals, and unbounded input with useful errors.
    """
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_SRT_BYTES + 1)
    if len(data) > MAX_SRT_BYTES:
        raise ValueError("字幕文件超过 8 MiB")
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
    except UnicodeDecodeError as error:
        raise ValueError("字幕文件必须使用 UTF-8 编码保存") from error
    if not text:
        return []
    blocks = re.split(r"\n(?:[ \t]*\n)+", text)
    if len(blocks) > MAX_CUES:
        raise ValueError("字幕条数过多")
    cues: list[dict[str, Any]] = []
    previous_number = 0
    for position, block in enumerate(blocks, 1):
        lines = block.strip().split("\n")
        if len(lines) < 3 or not re.fullmatch(r"[0-9]{1,9}", lines[0].strip()):
            raise ValueError(f"第 {position} 个字幕块格式无效；应为序号、时间码、字幕文字")
        number = int(lines[0].strip())
        if number <= previous_number:
            raise ValueError(f"字幕序号 {number} 重复或逆序")
        previous_number = number
        match = _TIMING.fullmatch(lines[1])
        if match is None:
            raise ValueError(f"第 {number} 条字幕时间码无效，应为 00:00:00,000 --> 00:00:01,000")
        groups = match.groups()
        cues.append({
            "start": _parse_time(groups[:4], number),
            "end": _parse_time(groups[4:], number),
            "text": "\n".join(line.rstrip() for line in lines[2:]).strip(),
        })
    return _validate(cues)


def write_txt(cues: Iterable[dict[str, Any]], path: str | Path) -> None:
    """Write one caption per paragraph without modifying edited wording."""
    texts = [cue["text"] for cue in _validate(cues)]
    Path(path).write_text("\n".join(texts) + ("\n" if texts else ""), encoding="utf-8")
