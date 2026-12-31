"""Read tag spans once for the strict translator and the permissive SWF layout projection."""
import re

_TAG_HEAD = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)")


def tag_end(text: str, start: int) -> int:
    quote = ""
    for pos in range(start + 1, len(text)):
        ch = text[pos]
        if ch == "<":
            return -1
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ">":
            return pos
    return -1


def tag_spans(text: str):
    offset = 0
    while match := _TAG_HEAD.search(text, offset):
        end = tag_end(text, match.start())
        if end < 0:
            offset = match.end()
            continue
        yield match.start(), end + 1, bool(match[1]), match[2].lower(), text[match.end():end]
        offset = end + 1


def strip_tags(text: str) -> str:
    if "<" not in text:
        return text
    parts = []
    last = 0
    for start, end, _, _, _ in tag_spans(text):
        parts.append(text[last:start])
        last = end
    parts.append(text[last:])
    return "".join(parts)
