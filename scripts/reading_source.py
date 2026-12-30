"""Read local articles and keep the location of explicitly marked words."""

import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

from vocabulary import literal_pattern, normalize, word_key

TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]+(?:['-][A-Za-z]+)*(?![A-Za-z0-9])")

ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "rev", "gen", "gov",
    "sen", "rep", "pres", "capt", "lt", "col", "fig", "figs", "eq", "eqs",
    "no", "nos", "vol", "vols", "ch", "pp", "ed", "eds", "al", "vs", "cf",
    "approx", "est", "inc", "ltd", "corp", "dept", "univ", "jan", "feb",
    "mar", "apr", "aug", "sep", "sept", "oct", "nov", "dec", "etc",
}
_DANGLING_END = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "by",
    "from", "and", "or", "but", "as", "into", "over", "under", "between",
}
_TERM_PUNCT = (".", ",", ";", ":", "?", "!", "-")


class ArticleHTML(HTMLParser):
    """Extract paragraphs and inline marks without loading links or scripts."""

    hidden = {"head", "script", "style", "nav", "aside", "footer", "noscript", "template"}
    blocks = {"p", "div", "li", "section", "article", "td", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0
        self.highlight = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.skip += 1
        if not self.skip:
            if tag == "br":
                self.parts.append("\n")
            elif tag in self.blocks:
                self.parts.append("\n\n")
            if tag in ("mark", "u"):
                if not self.highlight:
                    self.parts.append("==")
                self.highlight += 1

    def handle_endtag(self, tag):
        if not self.skip:
            if tag in self.blocks:
                self.parts.append("\n\n")
            if tag in ("mark", "u") and self.highlight:
                self.highlight -= 1
                if not self.highlight:
                    self.parts.append("==")
        if tag in self.hidden and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def dehyphenate(text):
    """Join words split by a line-end hyphen, preserving ==marks==."""
    text = re.sub(r"([A-Za-z]{2,})[-‐‑]==[ \t]*\n[ \t]*==([a-z]{2,})", r"\1\2", text)
    return re.sub(r"([A-Za-z]{2,})[-‐‑][ \t]*\n[ \t]*([a-z]{2,})", r"\1\2", text)


def _is_standalone_heading(line, next_line):
    plain = line.replace("==", "").strip()
    if not plain or len(plain) > 90:
        return False
    if plain.startswith("#"):
        return True
    if plain.endswith(_TERM_PUNCT):
        return False
    words = plain.split()
    if not (1 <= len(words) <= 12):
        return False
    next_plain = (next_line or "").replace("==", "").strip()
    if not next_plain or not (next_plain[0].isupper() or next_plain[0] in "\"'(["):
        return False
    alpha = [c for c in plain if c.isalpha()]
    if alpha and all(c.isupper() for c in alpha):
        return True
    if words[-1].lower().strip("\"'") in _DANGLING_END:
        return False
    if not (words[0][0].isupper() and words[-1][0].isupper()):
        return False
    long_words = [w for w in words if len(w.strip("\"'.,:")) >= 4]
    if not long_words:
        return True
    cap_ratio = sum(1 for w in long_words if w.lstrip("\"'")[0].isupper()) / len(long_words)
    return cap_ratio >= 0.6


def normalize_multiline(raw):
    """Normalize text while keeping paragraph breaks and standalone headings."""
    text = unicodedata.normalize("NFKC", raw).translate(str.maketrans("‘’‐‑“”", "''--\"\""))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = dehyphenate(text)
    raw_lines = [re.sub(r"[ \t\f\v]+", " ", ln).strip() for ln in text.split("\n")]

    blocks = []
    cur = []
    for i, line in enumerate(raw_lines):
        if not line:
            if cur:
                blocks.append(" ".join(cur))
                cur = []
            continue
        if not cur:
            next_nonempty = next((raw_lines[j] for j in range(i + 1, len(raw_lines)) if raw_lines[j]), "")
            if _is_standalone_heading(line, next_nonempty):
                blocks.append(line)
                continue
        cur.append(line)
    if cur:
        blocks.append(" ".join(cur))
    return "\n".join(blocks)


def read_source(path):
    if path == "-":
        return sys.stdin.read()
    source = Path(path)
    ext = source.suffix.lower()
    if ext in {".pdf", ".png", ".jpg", ".jpeg", ".heic", ".webp", ".tif", ".tiff"}:
        swift = shutil.which("swift")
        if not swift or sys.platform != "darwin":
            raise ValueError("This input needs macOS + Swift. Supply a checked UTF-8 transcript with ==marks== instead.")
        helper = Path(__file__).with_name("read_document.swift")
        cache = Path(tempfile.gettempdir()) / "toefl-doc2anki-swift"
        result = subprocess.run(
            [swift, "-module-cache-path", str(cache), str(helper), str(source.resolve(strict=True))],
            text=True, capture_output=True,
        )
        if result.returncode:
            raise ValueError(f"{result.stderr.strip()}\nCheck the image and supply a UTF-8 transcript with ==marks==.")
        return result.stdout
    text = source.read_text(encoding="utf-8-sig")
    if ext in {".html", ".htm"}:
        parser = ArticleHTML()
        parser.feed(text)
        parser.close()
        return "".join(parser.parts)
    return text


def occurrences(text, phrase):
    pattern = r"(?<![a-z0-9])" + literal_pattern(phrase) + r"(?![a-z0-9])"
    return [match.span() for match in re.finditer(pattern, text, flags=re.I)]


def parse_marks(raw, extra=()):
    """Return normalized text (keeping paragraph breaks) and exact spans.
    Never mark every matching token merely because another occurrence was highlighted."""
    parts = normalize_multiline(raw).split("==")
    if len(parts) % 2 == 0:
        raise ValueError("Unclosed ==highlight== in source")
    text = ""
    spans = set()
    for i, part in enumerate(parts):
        if i % 2:
            value = part.strip(" \t.,!?;:\"()[]")
            if not TOKEN.search(value):
                raise ValueError("Empty or unreadable ==highlight== in source")
            start = len(text) + part.index(value)
            spans.add((start, start + len(value)))
        text += part
    if not TOKEN.search(text):
        raise ValueError("No readable English text. Check OCR or supply a transcript.")
    leading = len(text) - len(text.lstrip())
    if leading:
        text = text.lstrip()
        spans = {(a - leading, b - leading) for a, b in spans}
    text = text.rstrip()
    for phrase in extra:
        value = normalize(phrase)
        hits = occurrences(text, value) if TOKEN.search(value) else []
        if not hits:
            raise ValueError(f"Marked text not found: {phrase!r}. Check the original or OCR.")
        spans.update(hits)
    return text, sorted(spans)


def _sentence_boundaries(para):
    """Return sorted (end_pos, next_start_pos) tuples for real sentence terminators."""
    bounds = []
    for match in re.finditer(r'([.?!])(["\')\]]*)(?=\s|$)', para):
        punct = match.group(1)
        end_pos = match.end()
        tail = para[end_pos:]
        next_match = re.match(r"\s+", tail)
        next_pos = end_pos + (next_match.end() if next_match else 0)
        next_char = para[next_pos] if next_pos < len(para) else ""

        if punct in ("?", "!"):
            if next_char and next_char.islower():
                continue
            bounds.append((end_pos, next_pos))
            continue

        # Period checks: skip ellipsis, abbreviations, initials, and lowercase continuations
        at_end = not next_char
        if not at_end:
            before = para[:match.start()]
            after_punct = para[match.start() + 1:]
            if before.endswith(".") or after_punct.startswith("."):
                if next_char.islower():
                    continue
            if re.search(r'(?:^|[\s(\["\'])(?:[A-Za-z]\.){1,}[A-Za-z]$', before):
                continue
            if re.search(r'(?:^|[\s(\["\'])[A-Z]$', before):
                continue
            word_match = re.search(r"([A-Za-z]+)$", before)
            if word_match and word_match.group(1).lower() in ABBREVIATIONS:
                continue
            if next_char.islower():
                continue
        bounds.append((end_pos, next_pos))
    return bounds


def source_sentence(text, start, end):
    """Keep the actual sentence bounded by paragraph breaks and abbreviations."""
    para_start = text.rfind("\n", 0, start) + 1
    para_end = text.find("\n", end)
    if para_end == -1:
        para_end = len(text)
    para = text[para_start:para_end]
    local_start = start - para_start
    local_end = end - para_start
    bounds = _sentence_boundaries(para)
    left = max((nxt for _, nxt in bounds if nxt <= local_start), default=0)
    right = min((ep for ep, _ in bounds if ep >= local_end), default=len(para))
    return normalize(para[left:right])


def marked_phrases(text, spans):
    return {word_key(text[a:b]) for a, b in spans}
