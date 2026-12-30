#!/usr/bin/env python3
"""Plan a reading batch from a local article, screenshot or marked transcript."""

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

from reading_source import TOKEN, marked_phrases, occurrences, parse_marks, read_source, source_sentence
from vocabulary import build_word_regex, existing_word_senses, existing_words, forms, literal_pattern, normalize, word_key

PER_THOUSAND = {"intensive": 25, "extensive": 10}
SCOPES = ("marked-only", "marked-first", "all")
# Only a starting point for an offline preview. The skill reviews the article
# and may propose any additional phrase, spelling or sense in --candidates.
ACADEMIC = set("""
accumulate address affect alter analyze approach assess assume attribute challenge
claim compare comprise conclude conduct confirm constitute constrain contribute
convey correlate decline demonstrate deposit derive determine diminish distinguish
distribute emerge emphasize enable encounter enhance erosion establish estimate
evaluate evidence evolve expand experiment explain expose factor fluctuate generate
hypothesis identify impact imply increase indicate influence initial interpret
investigate involve isolated maintain measure method migrate occur obtain observe
pattern persist predict prevailing primary process propose provide reduce reflect
region require research reveal sediment settlement significant similar source
suggest support sustain theory transfer underlying variation vary yield
""".split())
PHRASES = (
    "account for", "as a result", "attribute to", "be associated with",
    "bring about", "carry out", "come across", "contribute to", "depend on",
    "give rise to", "in contrast to", "in terms of", "lead to", "play a role in",
    "rely on", "result from", "result in", "take into account",
)
COMMON = set("""
about after again against almost along already also always among another around
because before being below between both could during each either every first from
further great have having here high however into itself just last later less many
might more most much must never often once only other over people quite rather
same should since some still such than that their them then there these they
thing think this those though through time under until very well were what when
where whether which while will with without would years your
""".split())


def suggestions(text, spans, known, mode, scope):
    """Rank a conservative draft. Do not guess headwords for unknown inflections."""
    roots = {}
    for word in sorted(known | ACADEMIC):
        if " " not in word:
            for form in forms(word):
                roots.setdefault(form, word)
    # Keep standalone adjectives such as 'prevailing' intact.
    roots.update({word: word for word in ACADEMIC | known})
    matches = {}
    prioritized = spans if scope != "all" else ()
    for a, b in prioritized:
        surface = text[a:b]
        key = word_key(surface)
        head = roots.get(key, key)
        if " " in key and key not in roots:
            head = next((p for p in PHRASES if build_word_regex(p).fullmatch(key)), key)
        matches[key] = (head, surface)
    if scope == "marked-only":
        return [{"word": w, "surface": s} for w, s in matches.values()]

    counts = Counter()
    samples = {}
    phrase_starts = set()
    for phrase in PHRASES:
        for hit in build_word_regex(phrase).finditer(text):
            counts[phrase] += 1
            samples.setdefault(phrase, hit.group())
            phrase_starts.update(token.start() for token in TOKEN.finditer(text, *hit.span()))
    for match in TOKEN.finditer(text):
        if match.start() in phrase_starts:
            continue
        token = match.group()
        raw = word_key(token)
        root = roots.get(raw, raw)
        if raw in COMMON or len(raw) < 5 or token.isupper():
            continue
        counts[root] += 1
        samples.setdefault(root, token)

    def rank(w):
        return (w in PHRASES, w in ACADEMIC, min(counts[w], 5))

    for w in sorted(counts, key=rank, reverse=True):
        if mode == "extensive" and w not in PHRASES and w not in ACADEMIC and counts[w] < 2:
            continue
        surface = samples[w]
        matches.setdefault(word_key(surface), (w, surface))
    return [{"word": w, "surface": s} for w, s in matches.values()]


def locate(proposal, text, spans):
    if isinstance(proposal, str):
        proposal = {"word": proposal}
    if not isinstance(proposal, dict) or not isinstance(proposal.get("word"), str):
        raise ValueError("Each candidate needs a word")
    word = normalize(proposal["word"])
    if not TOKEN.search(word) or any(c in word for c in "<>[]"):
        raise ValueError(f"Invalid headword: {word!r}")
    if any(not isinstance(proposal.get(k, ""), str) for k in ("surface", "sentence")):
        raise ValueError(f"{word}: surface and sentence must be text")
    surface = normalize(proposal.get("surface", ""))
    sentence = normalize(proposal.get("sentence", ""))
    adapted = proposal.get("adapted", False)
    if not isinstance(adapted, bool):
        raise ValueError(f"{word}: adapted must be true or false")
    pattern = build_word_regex(word)
    if surface and not pattern.fullmatch(surface):
        raise ValueError(f"{word}: check inflection of {surface!r}")
    hits = occurrences(text, surface) if surface else [m.span() for m in pattern.finditer(text)]
    if sentence:
        ranges = [m.span() for m in re.finditer(literal_pattern(sentence), text)]
        hits = [(a, b) for a, b in hits if any(i <= a and b <= j for i, j in ranges)]
    if not hits:
        raise ValueError(f"{word}: no matching occurrence in the source. Check surface, sentence or OCR.")
    start, end = next((hit for hit in hits if hit in spans), hits[0])
    return {
        "word": word, "surface": normalize(text[start:end]), "marked": (start, end) in spans,
        "sentence": sentence or source_sentence(text, start, end), "adapted": adapted,
    }


def make_plan(raw, *, mode="intensive", scope=None, max_words=None, marks=(), known=(), known_senses=None, candidates=None):
    text, spans = parse_marks(raw, marks)
    scope = scope or ("marked-only" if spans else "all")
    if scope != "all" and not spans:
        raise ValueError("No marks found. Check the original and supply ==highlights== or --mark. No full-page fallback.")
    count = len(TOKEN.findall(text))
    marked = marked_phrases(text, spans)
    limit = math.ceil(count * PER_THOUSAND[mode] / 1000)
    if scope == "marked-only":
        limit = len(marked)
    if scope == "marked-first":
        limit = len(marked) + 2
    if max_words is not None:
        if max_words < 1:
            raise ValueError("--max-words must be positive")
        limit = max_words

    automatic = candidates is None
    if automatic:
        candidates = suggestions(text, spans, set(known), mode, scope)
    if not isinstance(candidates, list):
        raise ValueError("--candidates expects a JSON array in priority order")
    located = [locate(candidate, text, spans) for candidate in candidates]
    if scope != "all":
        located.sort(key=lambda item: not item["marked"])
        missing = marked - {word_key(item["surface"]) for item in located if item["marked"]}
        if missing:
            raise ValueError(f"Missing marked candidates: {sorted(missing)}")

    selected, skipped = [], []
    seen = set()
    supplements = 0
    for item in located:
        key = word_key(item["word"])
        if scope == "marked-only" and not item["marked"]:
            reason = "not_marked"
        elif key in known or word_key(item["surface"]) in known:
            reason = "existing"
        elif key in seen:
            reason = "duplicate"
        elif len(selected) >= limit:
            reason = "limit"
        elif scope == "marked-first" and not item["marked"] and supplements >= 2:
            reason = "supplement_limit"
        else:
            selected.append(item)
            seen.add(key)
            supplements += int(not item["marked"])
            continue
        skipped_entry = {"word": item["word"], "reason": reason}
        if reason == "existing" and known_senses:
            senses = known_senses.get(key) or known_senses.get(word_key(item["surface"]))
            if senses:
                skipped_entry["known_senses"] = senses
                skipped_entry["surface"] = item["surface"]
                skipped_entry["sentence"] = item["sentence"]
        skipped.append(skipped_entry)

    return {
        "mode": mode, "scope": scope, "word_count": count, "limit": limit,
        "automatic": automatic, "source": raw.strip(), "extra_marks": list(marks),
        "marks": [text[a:b] for a, b in spans],
        "selected": selected, "skipped": skipped,
    }


def check_reading_items(items, plan):
    """Keep the new provenance data outside the existing Anki note schema."""
    if plan["scope"] not in SCOPES or plan["mode"] not in PER_THOUSAND:
        raise ValueError("Unknown reading mode or scope")
    text, spans = parse_marks(plan["source"], plan["extra_marks"])
    selected = {word_key(e["word"]): e for e in plan["selected"]}
    if (len(items) != len(selected) or len(selected) != len(plan["selected"])
            or {word_key(it["word"]) for it in items} != set(selected)):
        raise ValueError("Batch words must match the reading plan exactly. Replan if selection changed.")
    if len(items) > plan["limit"]:
        raise ValueError("Reading plan exceeds its word limit")
    if plan["scope"] == "marked-first" and sum(not t["marked"] for t in selected.values()) > 2:
        raise ValueError("Too many supplements for marked-first")
    for item in items:
        word = item["word"]
        target = selected[word_key(word)]
        if locate(target, text, spans) != target:
            raise ValueError(f"{word}: selection does not match the source")
        if plan["scope"] == "marked-only" and not target["marked"]:
            raise ValueError(f"{word}: outside the marked selection")
        pattern = build_word_regex(word)
        for i, sense in enumerate(item["senses"]):
            example = sense["ex_en"]
            bold = [normalize(part) for part in re.findall(r"<b>(.*?)</b>", example, flags=re.S)]
            if not any(pattern.fullmatch(part) for part in bold):
                raise ValueError(f"{word}: bold the entire target in English example {i + 1}")
            if i == 0 and not target["adapted"]:
                plain = normalize(re.sub(r"</?b>", "", example))
                if plain != normalize(target["sentence"]) or normalize(target["surface"]) not in bold:
                    raise ValueError(f"{word}: first example must use the selected source sentence and form")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="TXT / MD / HTML / PDF / screenshot, or - for stdin")
    parser.add_argument("--output", required=True, type=Path, help="Output reading plan JSON")
    parser.add_argument("--mode", choices=PER_THOUSAND, default="intensive")
    parser.add_argument("--scope", choices=SCOPES, help="Default: marked-only with marks, otherwise all")
    parser.add_argument("--max-words", type=int, help="Explicit ceiling instead of the length-based default")
    parser.add_argument("--mark", action="append", default=[], help="Exact visible selection, repeatable")
    parser.add_argument("--candidates", type=Path, help="Reviewed JSON shortlist in priority order")
    parser.add_argument(
        "--existing-json",
        action="append",
        default=[],
        help="Read-only word list, batch JSON, or Anki MCP find_notes/notes_info JSON (repeatable)",
    )
    parser.add_argument("--existing-apkg", help="Read-only Word .apkg")
    args = parser.parse_args()
    try:
        inputs = (args.source, args.candidates, *args.existing_json, args.existing_apkg)
        if any(args.output.resolve() == Path(p).resolve() for p in inputs if p):
            raise ValueError("The reading plan must be separate from the source, candidates and vocabulary.")
        candidates = None
        if args.candidates:
            candidates = json.loads(args.candidates.read_text(encoding="utf-8-sig"))
            if not isinstance(candidates, list):
                raise ValueError("--candidates expects an array")
        plan = make_plan(
            read_source(args.source), mode=args.mode, scope=args.scope,
            max_words=args.max_words, marks=args.mark, candidates=candidates,
            known=existing_words(args.existing_json, args.existing_apkg),
            known_senses=existing_word_senses(args.existing_json),
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{plan['mode']} / {plan['scope']} | {plan['word_count']} tokens | "
          f"{len(plan['selected'])} selected (limit {plan['limit']}) | "
          f"{dict(Counter(e['reason'] for e in plan['skipped']))}")
    print(", ".join(e["word"] for e in plan["selected"]) or "No new words. Skip package creation.")
    polysemy = [e["word"] for e in plan["skipped"] if e.get("known_senses")]
    if polysemy:
        print(f"Existing words to check for new senses: {', '.join(polysemy)}")


if __name__ == "__main__":
    main()
