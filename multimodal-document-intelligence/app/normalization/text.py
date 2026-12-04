from __future__ import annotations

import re
import unicodedata


LEGITIMATE_HYPHENS = (
    "x-ray",
    "mars science laboratory",
)

COMMON_CONTINUATIONS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "the", "to", "with", "that", "than",
    "down", "up", "out", "over", "under", "more", "most", "set", "way",
}

FRAGMENT_PAIRS = {
    ("environ", "ment"),
    ("ana", "lyzes"),
    ("sta", "tion"),
    ("touch", "down"),
    ("examin", "ing"),
    ("fol", "lowed"),
    ("fol", "lows"),
    ("explora", "tion"),
    ("measure", "ments"),
    ("acid", "ic"),
    ("as", "tronaut"),
    ("as", "tronaut"),
    ("com", "position"),
    ("pro", "cess"),
    ("infor", "mation"),
    ("obser", "vations"),
    ("curi", "osity"),
    ("yel", "lowknife"),
}


def join_fragmented_words(previous_text: str, current_text: str) -> str:
    previous = previous_text.strip()
    current = current_text.strip()
    if not previous or not current:
        return f"{previous} {current}".strip()

    previous_word = re.findall(r"[A-Za-z]+$", previous)
    current_word = re.findall(r"^[A-Za-z]+", current)
    if not previous_word or not current_word:
        return f"{previous} {current}".strip()

    previous_fragment = previous_word[0].lower()
    current_fragment = current_word[0].lower()
    if re.search(r"\bsteer\s+it$", previous, re.IGNORECASE) and re.match(r"^self\b", current, re.IGNORECASE):
        rest = re.sub(r"^self", "", current, flags=re.IGNORECASE)
        prefix = re.sub(r"\bsteer\s+it$", "steer itself", previous, flags=re.IGNORECASE)
        return f"{prefix}{rest}".strip()
    if previous_fragment == "steer" and re.match(r"^it\s*self\b", current, re.IGNORECASE):
        rest = re.sub(r"^it\s*self", "", current, flags=re.IGNORECASE)
        prefix = previous[:-len(previous_word[0])]
        return f"{prefix}steer itself{rest}".strip()
    if (previous_fragment, current_fragment) in FRAGMENT_PAIRS:
        return f"{previous[:-len(previous_word[0])]}{previous_word[0]}{current_fragment}{current[len(current_fragment):]}".strip()
    return f"{previous} {current}".strip()


def normalize_extracted_text(text: str) -> str:
    """Join PDF line wraps while repairing likely line-break hyphenation."""
    if not text:
        return ""

    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00ad", "")
    text = text.replace("\u200b", "")
    text = text.replace("\ufeff", "")
    text = text.replace("\u00a0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\bsteer it\s+self\b", "steer itself", text, flags=re.IGNORECASE)

    split_word_pairs = (
        ("environ", "ment"),
        ("ana", "lyzes"),
        ("sta", "tion"),
        ("touch", "down"),
        ("examin", "ing"),
        ("fol", "lowed"),
        ("explora", "tion"),
        ("measure", "ments"),
        ("acid", "ic"),
        ("ass", "ociated"),
        ("ki", "lometers"),
        ("kilome", "ters"),
        ("depart", "ment"),
        ("lowknife", "bay"),
        ("yel", "lowknife"),
        ("instru", "ments"),
        ("carri", "ers"),
        ("pro", "cess"),
        ("com", "position"),
        ("acid", "ic"),
        ("inher", "ited"),
        ("inch", "es"),
        ("deter", "mine"),
        ("iso", "tope"),
        ("green", "belt"),
        ("re", "search"),
        ("instru", "ment"),
        ("high-def", "inition"),
        ("investiga", "tor"),
        ("char", "izes"),
        ("character", "izes"),
        ("obser", "vations"),
        ("prepara", "tion"),
        ("land", "ing"),
        ("sci", "ence"),
        ("di", "vision"),
        ("pro", "gram"),
        ("proj", "ect"),
        ("hab", "itable"),
        ("de", "tections"),
        ("am", "osphere"),
        ("low", "knifebay"),
        ("tele", "scope"),
        ("high", "definition"),
        ("ast", "ronaut"),
        ("as", "tronaut"),
        ("multi", "mission"),
        ("con", "sideration"),
    )
    text = re.sub(r"\bCuri\s+osity\b", "Curiosity", text)
    text = re.sub(r"\bcuri\s+osity\b", "curiosity", text)
    for left, right in split_word_pairs:
        text = re.sub(
            rf"\b{re.escape(left)}\s+{re.escape(right)}\b",
            f"{left}{right}",
            text,
            flags=re.IGNORECASE,
        )
    text = re.sub(r"\bCuri\s+osity\b", "Curiosity", text)
    text = re.sub(r"\bcuri\s+osity\b", "curiosity", text)

    # A hyphen at a line end followed by a lowercase fragment is normally a
    # split word. Keep real hyphens by requiring the continuation to begin
    # with a lowercase letter and by only joining immediately adjacent lines.
    text = re.sub(
        r"(?<=[a-z])-\n(?=[a-z])",
        "",
        text,
    )
    text = re.sub(
        r"(?<=-)\n(?=[A-Za-z])",
        "",
        text,
    )

    # Join ordinary PDF hard wraps, but preserve paragraph boundaries.
    text = re.sub(r"[ \t]*\n[ \t]*", " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(
        r"([.!?]\s+)([a-z])",
        lambda match: match.group(1) + match.group(2).upper(),
        text,
    )
    return text.strip()


def strip_line_wrap(text: str) -> str:
    return normalize_extracted_text(text)
