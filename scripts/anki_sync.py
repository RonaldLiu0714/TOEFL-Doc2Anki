#!/usr/bin/env python3
"""Standalone AnkiConnect v6 helper for live dedup, leech export, and audio sync."""

import argparse
import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from vocabulary import normalize, word_key

DEFAULT_URL = "http://127.0.0.1:8765"
DEFAULT_TIMEOUT = 5


def ankiconnect(action, params=None, url=DEFAULT_URL, timeout=DEFAULT_TIMEOUT):
    payload = {"action": action, "version": 6}
    if params is not None:
        payload["params"] = params
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach AnkiConnect at {url}. Make sure Anki desktop is running with "
            f"AnkiConnect (addon 2055492159) installed. Details: {exc}"
        ) from exc
    if body.get("error"):
        raise RuntimeError(f"AnkiConnect error in {action!r}: {body['error']}")
    return body.get("result")


def _atomic_write_json(path, data):
    target = Path(path).absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = os.path.join(folder, "out.json")
        Path(tmp).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)


def _deck_query(deck_name):
    escaped = deck_name.replace('"', '\\"')
    return f'deck:"{escaped}"'


def _field_val(note_info, name):
    fields = note_info.get("fields") or {}
    if name in fields:
        return fields[name].get("value", "")
    # Fallback: first field by order for Word
    if name == "Word" and fields:
        first = min(fields.values(), key=lambda f: f.get("order", 0))
        return first.get("value", "")
    return ""


def _notes_for_deck(deck_name, url, timeout):
    nids = ankiconnect("findNotes", {"query": _deck_query(deck_name)}, url=url, timeout=timeout) or []
    if not nids:
        return []
    return ankiconnect("notesInfo", {"notes": nids}, url=url, timeout=timeout) or []


def cmd_ping(args):
    version = ankiconnect("version", url=args.url, timeout=args.timeout)
    word_nids = ankiconnect("findNotes", {"query": _deck_query(args.word_deck)}, url=args.url, timeout=args.timeout) or []
    word_cids = ankiconnect("findCards", {"query": _deck_query(args.word_deck)}, url=args.url, timeout=args.timeout) or []
    out_nids = ankiconnect("findNotes", {"query": _deck_query(args.output_deck)}, url=args.url, timeout=args.timeout) or []
    out_cids = ankiconnect("findCards", {"query": _deck_query(args.output_deck)}, url=args.url, timeout=args.timeout) or []
    print(f"AnkiConnect v{version} reachable at {args.url}")
    print(f"{args.word_deck}: {len(word_nids)} notes, {len(word_cids)} cards")
    print(f"{args.output_deck}: {len(out_nids)} notes, {len(out_cids)} cards")


def cmd_export_known(args):
    notes = _notes_for_deck(args.deck, args.url, args.timeout)
    unique = {}
    for n in notes:
        w = normalize(_field_val(n, "Word"))
        if w:
            unique.setdefault(word_key(w), w)
    words = [unique[k] for k in sorted(unique)]
    _atomic_write_json(args.output, words)
    print(f"Exported {len(words)} unique word(s) from {args.deck!r} to {args.output}")


def cmd_export_leeches(args):
    cids = ankiconnect("findCards", {"query": _deck_query(args.deck)}, url=args.url, timeout=args.timeout) or []
    cards = ankiconnect("cardsInfo", {"cards": cids}, url=args.url, timeout=args.timeout) or [] if cids else []
    nid_list = sorted({c["note"] for c in cards if "note" in c})
    notes_by_id = {}
    if nid_list:
        for info in ankiconnect("notesInfo", {"notes": nid_list}, url=args.url, timeout=args.timeout) or []:
            notes_by_id[info["noteId"]] = info

    out_notes = _notes_for_deck(args.output_deck, args.url, args.timeout)
    out_words = {word_key(_field_val(n, "Word")) for n in out_notes if _field_val(n, "Word").strip()}

    tag_filter = None
    if args.tag and args.tag.strip().lower() not in ("all", "*"):
        tag_filter = {t.strip().upper() for t in args.tag.split(",") if t.strip()}

    rows_by_nid = {}
    for c in cards:
        nid = c.get("note")
        note = notes_by_id.get(nid)
        if not note:
            continue
        lapses = int(c.get("lapses", 0))
        reps = int(c.get("reps", 0))
        factor = c.get("factor", 0)
        tags = note.get("tags") or []
        upper_tags = {t.upper() for t in tags}
        is_leech_tag = args.include_leech_tag and ("LEECH" in upper_tags)
        if lapses < args.min_lapses and not is_leech_tag:
            continue
        if tag_filter and not (upper_tags & tag_filter):
            continue
        w = normalize(_field_val(note, "Word"))
        if not w:
            continue
        existing = rows_by_nid.get(nid)
        if existing is None or lapses > existing["lapses"]:
            rows_by_nid[nid] = {
                "word": w,
                "nid": nid,
                "tags": tags,
                "lapses": lapses,
                "reps": reps,
                "factor": factor,
                "has_output": word_key(w) in out_words,
            }

    results = sorted(rows_by_nid.values(), key=lambda r: (-r["lapses"], r["word"].lower()))
    _atomic_write_json(args.output, results)
    print(f"Exported {len(results)} leech candidate(s) from {args.deck!r} to {args.output}")


def cmd_sync_audio(args):
    if not args.to_json and not args.to_output_deck:
        raise ValueError("Specify --to-json PATH and/or --to-output-deck")

    word_notes = _notes_for_deck(args.word_deck, args.url, args.timeout)
    audio_map = {}
    for n in word_notes:
        w = _field_val(n, "Word")
        audio = _field_val(n, "Audio").strip()
        if w.strip() and audio:
            audio_map[word_key(w)] = audio

    if args.to_json:
        p = Path(args.to_json)
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, list):
            raise ValueError(f"{args.to_json} must be a JSON array")
        filled = 0
        for entry in data:
            if not isinstance(entry, dict) or not entry.get("word"):
                continue
            if (entry.get("audio") or "").strip():
                continue
            sound = audio_map.get(word_key(entry["word"]))
            if sound:
                entry["audio"] = sound
                filled += 1
        if args.apply:
            _atomic_write_json(p, data)
            print(f"APPLIED: filled audio for {filled} entry(ies) in {args.to_json}")
        else:
            print(f"DRY-RUN: would fill audio for {filled} entry(ies) in {args.to_json} (add --apply to write)")

    if args.to_output_deck:
        out_notes = _notes_for_deck(args.output_deck, args.url, args.timeout)
        updates = []
        for n in out_notes:
            if _field_val(n, "Audio").strip():
                continue
            w = _field_val(n, "Word")
            sound = audio_map.get(word_key(w))
            if sound:
                updates.append((n["noteId"], w, sound))
        if args.apply:
            for nid, _w, sound in updates:
                ankiconnect(
                    "updateNoteFields",
                    {"note": {"id": nid, "fields": {"Audio": sound}}},
                    url=args.url,
                    timeout=args.timeout,
                )
            print(f"APPLIED: updated Audio on {len(updates)} note(s) in {args.output_deck!r}")
        else:
            sample = ", ".join(w for _, w, _ in updates[:8])
            suffix = f" ({sample}{'...' if len(updates) > 8 else ''})" if sample else ""
            print(f"DRY-RUN: would update Audio on {len(updates)} note(s) in {args.output_deck!r}{suffix} (add --apply to write)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help=f"AnkiConnect URL (default: {DEFAULT_URL})")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ping = sub.add_parser("ping", help="Check AnkiConnect connection and deck counts")
    p_ping.add_argument("--word-deck", default="Word")
    p_ping.add_argument("--output-deck", default="Word Output")
    p_ping.set_defaults(func=cmd_ping)

    p_known = sub.add_parser("export-known", help="Export unique Word entries for --existing-json")
    p_known.add_argument("--deck", default="Word")
    p_known.add_argument("--output", required=True)
    p_known.set_defaults(func=cmd_export_known)

    p_leech = sub.add_parser("export-leeches", help="Export high-lapse words for upgrade/output review")
    p_leech.add_argument("--deck", default="Word")
    p_leech.add_argument("--output-deck", default="Word Output")
    p_leech.add_argument("--min-lapses", type=int, default=3)
    p_leech.add_argument("--tag", default=None, help="Optional tag filter (e.g. B, or all)")
    p_leech.add_argument("--include-leech-tag", action="store_true", help="Include notes tagged 'leech' regardless of lapse count")
    p_leech.add_argument("--output", required=True)
    p_leech.set_defaults(func=cmd_export_leeches)

    p_audio = sub.add_parser("sync-audio", help="Copy [sound:...] Audio tags from Word deck to JSON or Word Output deck")
    p_audio.add_argument("--word-deck", default="Word")
    p_audio.add_argument("--output-deck", default="Word Output")
    p_audio.add_argument("--to-json", help="Fill empty 'audio' fields in a local JSON array")
    p_audio.add_argument("--to-output-deck", action="store_true", help="Fill empty Audio fields in Word Output deck")
    p_audio.add_argument("--apply", action="store_true", help="Actually apply changes (default is dry-run)")
    p_audio.set_defaults(func=cmd_sync_audio)

    args = parser.parse_args()
    try:
        args.func(args)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
