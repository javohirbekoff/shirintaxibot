import re
import unicodedata


def clean_text(raw: str | None, min_length: int, max_length: int) -> str | None:
    if not raw:
        return None
    text = unicodedata.normalize("NFC", raw)
    text = re.sub(r"\s+", " ", text)
    text = "".join(char for char in text if not unicodedata.category(char).startswith("C"))
    text = text.strip()
    if min_length <= len(text) <= max_length:
        return text
    return None


def parse_phone(raw: str | None) -> str | None:
    if not raw or len(raw) > 40:
        return None
    text = unicodedata.normalize("NFKC", raw).strip()
    if not re.fullmatch(r"\+?[0-9][0-9 ().\-]*", text):
        return None

    digits = re.sub(r"[^0-9]", "", text)
    if text.startswith("+"):
        if digits.startswith("998") and len(digits) != 12:
            return None
    elif len(digits) == 9:
        digits = f"998{digits}"
    elif not (len(digits) == 12 and digits.startswith("998")):
        return None

    if re.fullmatch(r"[1-9][0-9]{6,14}", digits):
        return f"+{digits}"
    return None
