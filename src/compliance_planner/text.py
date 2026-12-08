import re

_SPACES = re.compile(r"[ \t\r\f\v\u00a0]+")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_NEWLINES = re.compile(r"\s*\n\s*")


def normalize_text(raw: str) -> str:
    text = raw.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = _HYPHEN_BREAK.sub(r"\1\2", text)  
    text = _SPACES.sub(" ", text)
    text = _NEWLINES.sub(" ", text)           
    return text.strip()