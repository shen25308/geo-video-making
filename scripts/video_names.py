"""One batch number names its ZIP and all four video variants."""
import re

LEGACY_FILES = (
    "01-original.mp4",
    "02-office-comic-088.mp4",
    "03-study-bubble-093.mp4",
    "04-plants-electric-096.mp4",
)


def parse_start_number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("批次编号必须是正整数，由用户指定")
    if not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise ValueError("批次编号必须是正整数，由用户指定（例如 8）")
    return int(value)


def expected_files(start_number):
    start = parse_start_number(start_number)
    return tuple(f"{start}.{variant}.mp4" for variant in range(1, 5))


def archive_name(start_number):
    return f"{parse_start_number(start_number)}.zip"


def validate_names(names, start_number=None, allow_legacy=False):
    names = tuple(names)
    if len(names) != 4 or len(set(names)) != 4:
        raise ValueError("必须恰好包含四个不重复的 MP4")
    if start_number is not None:
        expected = expected_files(start_number)
    elif allow_legacy and set(names) == set(LEGACY_FILES):
        return LEGACY_FILES
    else:
        if any(not re.fullmatch(r"[1-9][0-9]*\.[1-4]\.mp4", name) for name in names):
            raise ValueError("MP4 必须使用批次号.版本号，例如 8.1.mp4")
        expected = expected_files(int(names[0].split('.')[0]))
    if set(names) != set(expected):
        raise ValueError(f"四个 MP4 必须属于同一指定批次的版本 1–4，预期：{', '.join(expected)}")
    return expected
