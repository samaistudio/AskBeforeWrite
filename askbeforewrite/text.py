"""Everything that has to do with text written by strangers."""

import html
import re
import unicodedata

LIMIT = 4000
_BLOCK = re.compile(r"<\s*(br|/p|/div|/li|/tr|/h\d)\b[^>]*>", re.I)
_DROP = re.compile(r"<(script|style)\b.*?</\1\s*>|<!--.*?-->", re.I | re.S)
_TAG = re.compile(r"<[^>]*>")
_NUMBER = re.compile(r"\d+(?:[., '\u00a0\u202f]\d+)*")


def invisible(char):
    """Control characters, zero width characters, direction marks and similar."""
    return char not in "\n\t" and unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs", "Cn")


def clean(value, is_html=False, limit=LIMIT):
    """Plain, visible text. HTML is reduced to its text, hidden characters are removed."""
    text = str(value or "")
    if is_html:
        text = html.unescape(_TAG.sub("", _BLOCK.sub("\n", _DROP.sub("", text))))
    text = "".join(c for c in text.replace("\r\n", "\n").replace("\r", "\n") if not invisible(c)).strip()
    return text if len(text) <= limit else text[:limit] + " [cut here, the text is longer]"


def mixed_alphabets(value):
    """True if one word mixes Latin with Cyrillic or Greek letters, a common trick in addresses."""
    for word in re.findall(r"[^\W\d_]+", value):
        scripts = {unicodedata.name(c, "").split(" ")[0] for c in word}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK"}:
            return True
    return False


def _squash(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum() or c in "@+")


def _numbers(text):
    """Every number in a text, reading 1.250,50 and 1,250.50 and 1 250.5 the same way."""
    found = set()
    for token in _NUMBER.findall(text):
        digits = re.sub(r"\D", "", token)
        found.add(float(digits))
        parts = re.split(r"\D", token)
        if len(parts) > 1 and len(parts[-1]) <= 2:
            found.add(float("".join(parts[:-1]) + "." + parts[-1]))
    return found


def appears_in(value, kind, text):
    """Does this new value stand in that text? None means the value is too common to say."""
    if kind in ("integer", "float", "monetary"):
        if abs(value) < 100:
            return None
        return float(abs(value)) in _numbers(text)
    if kind == "date":
        year, month, day = value[:10].split("-")
        forms = {value[:10], f"{day}.{month}.{year}", f"{int(day)}.{int(month)}.{year}", f"{day}/{month}/{year}"}
        return any(form in text for form in forms)
    if kind in ("char", "text"):
        needle = _squash(value)
        return needle in _squash(text) if len(needle) >= 5 else None
    return None
