"""Word matching and read-only vocabulary lookups shared by both CLIs."""

import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
import zipfile
from functools import lru_cache
from pathlib import Path


def normalize(text):
    text = unicodedata.normalize("NFKC", text).translate(str.maketrans("‘’‐‑“”", "''--\"\""))
    return " ".join(text.split())


def word_key(text):
    return normalize(text).casefold()


# Expand a proposed headword in the forward direction. Never strip endings
# from a source token indiscriminately (e.g. underlying, prevailing).
CLOSED_IRREGULAR = {
    "be": ("be", "is", "am", "are", "was", "were", "been", "being"),
    "have": ("have", "has", "had", "having"),
    "do": ("do", "does", "did", "done", "doing"),
    "go": ("go", "goes", "went", "gone", "going"),
}

IRREGULAR = {
    "arise": "arose arisen", "bear": "bore borne born", "beat": "beaten",
    "become": "became", "be": "is am are was were been being",
    "begin": "began begun", "bet": "bet", "bid": "bid bidden",
    "bind": "bound", "bite": "bit bitten", "bleed": "bled",
    "blow": "blew blown", "break": "broke broken", "breed": "bred",
    "bring": "brought", "broadcast": "broadcast", "build": "built",
    "burst": "burst", "buy": "bought", "cast": "cast",
    "catch": "caught", "choose": "chose chosen", "cling": "clung",
    "come": "came", "cost": "cost", "creep": "crept", "cut": "cut",
    "deal": "dealt", "dig": "dug", "do": "does did done",
    "draw": "drew drawn", "drive": "drove driven", "dwell": "dwelt",
    "eat": "ate eaten", "fall": "fell fallen", "feed": "fed",
    "feel": "felt", "find": "found", "flee": "fled", "flow": "flowed",
    "fly": "flew flown", "forbid": "forbade forbidden",
    "foresee": "foresaw foreseen", "forget": "forgot forgotten",
    "forgive": "forgave forgiven", "forsake": "forsook forsaken",
    "freeze": "froze frozen", "get": "got gotten", "give": "gave given",
    "go": "goes went gone", "grind": "ground", "grow": "grew grown",
    "hang": "hung", "have": "has had", "hear": "heard",
    "hide": "hid hidden", "hit": "hit", "hold": "held", "hurt": "hurt",
    "keep": "kept", "kneel": "knelt", "knit": "knit",
    "know": "knew known", "lay": "laid", "lead": "led", "leap": "leapt",
    "leave": "left", "lend": "lent", "let": "let", "lie": "lay lain",
    "light": "lit", "lose": "lost", "make": "made", "mean": "meant",
    "meet": "met", "mislead": "misled", "outgrow": "outgrew outgrown",
    "overcome": "overcame", "overtake": "overtook overtaken",
    "pay": "paid", "prove": "proven", "put": "put", "quit": "quit",
    "read": "read", "rid": "rid", "ride": "rode ridden",
    "ring": "rang rung", "rise": "rose risen", "run": "ran",
    "saw": "sawn", "say": "said", "see": "saw seen", "seek": "sought",
    "sell": "sold", "send": "sent", "set": "set", "sew": "sewn",
    "shake": "shook shaken", "shed": "shed", "shine": "shone",
    "shoot": "shot", "show": "shown", "shrink": "shrank shrunk",
    "shut": "shut", "sing": "sang sung", "sink": "sank sunk",
    "sit": "sat", "slay": "slew slain", "sleep": "slept",
    "slide": "slid", "sling": "slung", "slit": "slit", "smell": "smelt",
    "sow": "sown", "speak": "spoke spoken", "spell": "spelt",
    "spend": "spent", "spill": "spilt", "spin": "spun", "spit": "spat",
    "split": "split", "spread": "spread", "spring": "sprang sprung",
    "stand": "stood", "steal": "stole stolen", "stick": "stuck",
    "sting": "stung", "stink": "stank stunk", "stride": "strode stridden",
    "strike": "struck stricken", "string": "strung",
    "strive": "strove striven", "swear": "swore sworn", "sweep": "swept",
    "swell": "swollen", "swim": "swam swum", "swing": "swung",
    "take": "took taken", "teach": "taught", "tear": "tore torn",
    "tell": "told", "think": "thought", "thrive": "throve thriven",
    "throw": "threw thrown", "thrust": "thrust", "tread": "trod trodden",
    "undergo": "underwent undergone", "underlie": "underlay underlain",
    "understand": "understood", "undertake": "undertook undertaken",
    "uphold": "upheld", "wake": "woke woken", "wear": "wore worn",
    "weave": "wove woven", "weep": "wept", "wet": "wet", "win": "won",
    "wind": "wound", "withdraw": "withdrew withdrawn",
    "withhold": "withheld", "withstand": "withstood", "wring": "wrung",
    "write": "wrote written",
    # Academic Latin/Greek & irregular plurals
    "alga": "algae", "appendix": "appendices", "bacterium": "bacteria",
    "calf": "calves", "child": "children", "criterion": "criteria",
    "curriculum": "curricula", "datum": "data", "focus": "foci",
    "foot": "feet", "formula": "formulae", "fungus": "fungi",
    "goose": "geese", "half": "halves", "index": "indices",
    "larva": "larvae", "leaf": "leaves", "locus": "loci", "man": "men",
    "matrix": "matrices", "medium": "media", "mouse": "mice",
    "nucleus": "nuclei", "ox": "oxen", "phenomenon": "phenomena",
    "radius": "radii", "self": "selves", "shelf": "shelves",
    "species": "species", "stimulus": "stimuli", "stratum": "strata",
    "tooth": "teeth", "vertebra": "vertebrae", "vertex": "vertices",
    "wolf": "wolves", "woman": "women",
}

SEPARABLE_PREPS = {
    "into", "out", "up", "down", "off", "on", "in", "over", "away", "back",
    "about", "aside", "apart", "forth", "through", "forward", "to", "from",
    "for", "with",
}

_CLAUSE_BREAK = r"(?:and|or|but|that|which|who|while|because|although|if|when|where)\b"
_GAP_WORD = rf"\s+(?!{_CLAUSE_BREAK})[a-z0-9]+(?:['’-][a-z0-9]+)*"
_MOD_WORD = r"\s+[a-z]+(?:-[a-z]+)?"

DERIV_GENERAL_SUFFIXES = (
    "ly", "ment", "ness", "ful", "less", "ship", "hood", "ward", "wards",
    "s", "es", "ed", "ing", "er", "or", "al", "ic", "ical", "ive", "ous",
    "able", "ible", "ist", "ism", "ize", "ise", "ation", "ition", "ion",
    "ity", "ance", "ence", "ant", "ent",
)
DERIV_VOWEL_SUFFIXES = (
    "ion", "ation", "ition", "sion", "ity", "ety", "ive", "ative", "ory",
    "ary", "ous", "ious", "eous", "able", "ible", "ance", "ence", "ancy",
    "ency", "ant", "ent", "al", "ial", "ic", "ical", "er", "or", "ist",
    "ism", "ize", "ise", "ify", "ing", "ed", "es", "y",
)
DERIV_FALSE_POSITIVES = {
    "several", "general", "natural", "central", "federal", "mineral",
    "material", "personal", "original", "regional", "national", "seasonal",
    "cultural", "economic", "historic", "physical", "chemical", "critical",
    "practical", "political", "potential", "essential", "different",
    "important", "significant", "following", "including", "according",
}


def forms(w):
    if w in CLOSED_IRREGULAR:
        return set(CLOSED_IRREGULAR[w])
    result = {w, *IRREGULAR.get(w, "").split()}
    if w.endswith("sis"):
        result.add(w[:-2] + "es")
    if re.search(r"[^aeiou]y$", w):
        result.update(w[:-1] + suffix for suffix in ("ies", "ied", "ier", "iest"))
    else:
        result.add(w + ("es" if w.endswith(("s", "x", "z", "ch", "sh")) else "s"))
        result.add(w + ("d" if w.endswith("e") else "ed"))
    stem = w[:-1] if w.endswith("e") and not w.endswith(("ee", "oe", "ye")) else w
    result.add((w[:-2] + "y" if w.endswith("ie") else stem) + "ing")
    result.update(stem + ending for ending in ("er", "est"))
    if re.search(r"[^aeiou][aeiou][bcdfghjklmnpqrstvz]$", w):
        result.update(w + w[-1] + suffix for suffix in ("ed", "ing", "er", "est"))
    if w.endswith("ic"):
        result.update((w + "ked", w + "king"))
    return result


def literal_pattern(text):
    escaped = re.escape(text).replace(r"\ ", r"\s+").replace("'", "['’‘]").replace(r"\-", "[-‐‑]")
    return escaped


def _word_alt(word):
    return "(?:" + "|".join(literal_pattern(f) for f in sorted(forms(word), key=len, reverse=True)) + ")"


@lru_cache(maxsize=2048)
def build_word_regex(word):
    """Match a headword, its inflections, and common flexible phrase patterns."""
    parts = word_key(word).split()
    if not parts:
        raise ValueError("Empty word")
    variants = {" ".join([form, *parts[1:]]) for form in forms(parts[0])}
    if len(parts) > 1:
        variants.update(" ".join([*parts[:-1], form]) for form in forms(parts[-1]))
    patterns = [literal_pattern(v) for v in sorted(variants, key=len, reverse=True)]
    if len(parts) >= 2:
        head = _word_alt(parts[0])
        tail = _word_alt(parts[-1])
        # Article + optional 0-2 modifiers (e.g. "plays a crucial role in")
        for i in range(1, len(parts) - 1):
            if parts[i] in ("a", "an", "the"):
                article = "(?:a|an)" if parts[i] in ("a", "an") else "the"
                prefix_parts = [head] + [literal_pattern(p) for p in parts[1:i]]
                suffix_parts = [literal_pattern(p) for p in parts[i + 1:-1]] + [tail]
                patterns.append(
                    r"\s+".join(prefix_parts)
                    + r"\s+" + article
                    + f"(?:{_MOD_WORD}){{0,2}}?"
                    + r"\s+" + r"\s+".join(suffix_parts)
                )
        # Copula + optional adverbs (e.g. "is closely associated with")
        if parts[0] == "be":
            rest = [literal_pattern(p) for p in parts[1:-1]] + ([tail] if len(parts) > 2 else [literal_pattern(parts[1])])
            patterns.append(head + f"(?:{_GAP_WORD}){{0,2}}?" + r"\s+" + r"\s+".join(rest))
        # Separable verb/adverb/object gap (e.g. "took these factors into account", "carried it out")
        elif parts[1] in SEPARABLE_PREPS:
            max_gap = 3 if len(parts) >= 3 else 2
            rest = [literal_pattern(p) for p in parts[1:-1]] + ([tail] if len(parts) > 2 else [literal_pattern(parts[1])])
            patterns.append(head + f"(?:{_GAP_WORD}){{0,{max_gap}}}?" + r"\s+" + r"\s+".join(rest))
    alternatives = "|".join(patterns)
    return re.compile(r"(?<![a-z0-9])(?:" + alternatives + r")(?![a-z0-9])", re.I)


@lru_cache(maxsize=2048)
def build_derivative_regex(word):
    """Match inflections and common derivational family members for single words (>=5 chars)."""
    w = word_key(word)
    if not w or " " in w or len(w) < 5:
        return None
    candidates = set(forms(w))
    for suffix in DERIV_GENERAL_SUFFIXES:
        candidates.add(w + suffix)
    clipped_stems = []
    if w.endswith(("e", "y")) and len(w) >= 6:
        clipped_stems.append(w[:-1])
    if w.endswith(("ate", "ize", "ise", "ify", "ing", "ion", "ive", "ous")) and len(w) >= 8:
        clipped_stems.append(w[:-3])
    if w.endswith(("ed", "al", "ic")) and len(w) >= 7:
        clipped_stems.append(w[:-2])
    base_word_endings = ("ing", "ed", "er", "or", "al", "ic", "ly", "ive", "ous", "ion", "ity", "ment", "ness")
    for stem in clipped_stems:
        if len(stem) < 5:
            continue
        if w.endswith(base_word_endings):
            candidates.add(stem)
        for suffix in DERIV_VOWEL_SUFFIXES:
            candidates.add(stem + suffix)
        if stem.endswith(("t", "d", "s")):
            candidates.update((stem + "ion", stem + "sion", stem + "ive"))
    filtered = {
        c for c in candidates
        if c == w or c not in DERIV_FALSE_POSITIVES
    }
    alternatives = "|".join(literal_pattern(v) for v in sorted(filtered, key=len, reverse=True))
    return re.compile(r"(?<![a-z0-9])(?:" + alternatives + r")(?![a-z0-9])", re.I)


def load_existing_words(apkg_path):
    with zipfile.ZipFile(apkg_path) as archive:
        if "collection.anki21b" in archive.namelist():
            zstd = shutil.which("zstd")
            if not zstd:
                raise ValueError("Reading collection.anki21b requires zstd on PATH")
            db = subprocess.run(
                [zstd, "-d", "-c"], input=archive.read("collection.anki21b"),
                stdout=subprocess.PIPE, check=True,
            ).stdout
        else:
            name = "collection.anki21" if "collection.anki21" in archive.namelist() else "collection.anki2"
            db = archive.read(name)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "existing.db"
        path.write_bytes(db)
        # A packaged database can retain the WAL flag without its sidecars.
        con = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            # Word is field 0 of both of this project's note types.
            return {word_key(row[0].split("\x1f", 1)[0]) for row in con.execute("SELECT flds FROM notes")}
        finally:
            con.close()


def _iter_json_paths(json_path):
    if not json_path:
        return []
    if isinstance(json_path, (str, Path)):
        return [json_path]
    return list(json_path)


def _extract_note_first_field(note_obj):
    fields = note_obj.get("fields") or {}
    if "Word" in fields and isinstance(fields["Word"], dict):
        return fields["Word"].get("value", "")
    if fields:
        first = min(
            (v for v in fields.values() if isinstance(v, dict)),
            key=lambda f: f.get("order", 0),
            default=None,
        )
        if first is not None:
            return first.get("value", "")
    return None


def _extract_words_from_json_payload(data, source_label):
    words = []
    if isinstance(data, list):
        for index, entry in enumerate(data):
            word = entry.get("word") if isinstance(entry, dict) else entry
            if not isinstance(word, str) or not word.strip():
                raise ValueError(f"Invalid word in {source_label} at index {index}")
            words.append(word_key(word))
        return words
    if isinstance(data, dict):
        if isinstance(data.get("noteLabels"), list):
            for index, entry in enumerate(data["noteLabels"]):
                word = entry.get("firstField") if isinstance(entry, dict) else None
                if not isinstance(word, str) or not word.strip():
                    raise ValueError(f"Invalid noteLabels entry in {source_label} at index {index}")
                words.append(word_key(word))
            return words
        if isinstance(data.get("notes"), list):
            for index, entry in enumerate(data["notes"]):
                word = _extract_note_first_field(entry) if isinstance(entry, dict) else None
                if not isinstance(word, str) or not word.strip():
                    raise ValueError(f"Invalid notes entry in {source_label} at index {index}")
                words.append(word_key(word))
            return words
    raise ValueError(
        f"--existing-json expects a JSON array of words/records or an Anki MCP "
        f"find_notes (noteLabels) / notes_info (notes) object: {source_label}"
    )


def existing_words(json_path=None, apkg_path=None):
    words = load_existing_words(apkg_path) if apkg_path else set()
    for path in _iter_json_paths(json_path):
        entries = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        words.update(_extract_words_from_json_payload(entries, path))
    return words


def existing_word_senses(json_path=None):
    """Extract concise core senses from read-only master JSON files for polysemy checks."""
    senses_map = {}
    for path in _iter_json_paths(json_path):
        entries = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            word = entry.get("word")
            core = entry.get("core")
            if not isinstance(word, str) or not word.strip() or not isinstance(core, list):
                continue
            concise = []
            for c in core:
                if not isinstance(c, dict):
                    continue
                pos = " ".join(str(c.get("pos", "")).split())
                gloss = " ".join(str(c.get("gloss", "")).split())
                label = f"{pos} {gloss}".strip()
                if label:
                    concise.append(label)
            if concise:
                senses_map[word_key(word)] = concise
    return senses_map
