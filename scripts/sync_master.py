#!/usr/bin/env python3
"""Opt-in helper to merge verified batches into vocab_master.json and track coverage."""

import argparse
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

from vocabulary import existing_words, word_key


def _parse_tags(raw):
    if not raw:
        return set()
    val = raw.strip().lower()
    if val in ("all", "*"):
        return {"A", "B", "C"}
    tags = {t.strip().upper() for t in raw.split(",") if t.strip()}
    for t in tags:
        if t not in ("A", "B", "C"):
            raise ValueError(f"Invalid tag filter: {t!r}")
    return tags


def _atomic_write_json(path, data):
    target = Path(path).absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = os.path.join(folder, "out.json")
        Path(tmp).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)


def _load_list(path, missing_ok=False):
    p = Path(path)
    if missing_ok and not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError(f"{path} must be a JSON array")
    return data


def _validate_batch(batch):
    seen = set()
    for idx, entry in enumerate(batch):
        if not isinstance(entry, dict):
            raise ValueError(f"Batch entry {idx} must be an object")
        w = entry.get("word")
        tag = entry.get("tag")
        if not isinstance(w, str) or not w.strip():
            raise ValueError(f"Batch entry {idx} missing non-empty 'word'")
        if tag not in ("A", "B", "C"):
            raise ValueError(f"{w}: invalid tag {tag!r}")
        k = word_key(w)
        if k in seen:
            raise ValueError(f"Duplicate word in batch: {w}")
        seen.add(k)


def cmd_merge(args):
    master = _load_list(args.master, missing_ok=True)
    batch = _load_list(args.batch)
    _validate_batch(batch)
    output_tags = _parse_tags(args.output_tags)
    batch_id = args.batch_id or Path(args.batch).stem

    plan_meta = None
    if args.reading_plan:
        plan = json.loads(Path(args.reading_plan).read_text(encoding="utf-8-sig"))
        plan_meta = {
            "mode": plan.get("mode"),
            "scope": plan.get("scope"),
            "word_count": plan.get("word_count"),
        }

    index = {word_key(e["word"]): i for i, e in enumerate(master) if isinstance(e, dict) and e.get("word")}
    added = 0
    skipped = 0
    updated = 0

    for item in batch:
        k = word_key(item["word"])
        new_rec = dict(item)
        new_rec["batch"] = batch_id
        if args.source:
            new_rec["source"] = args.source
        if plan_meta:
            new_rec["reading_plan"] = plan_meta
        has_out = new_rec.get("tag") in output_tags if output_tags else bool(new_rec.get("has_output", False))
        new_rec["has_output"] = has_out

        if k in index:
            if args.update_existing:
                old = master[index[k]]
                if "nid" in old and "nid" not in new_rec:
                    new_rec["nid"] = old["nid"]
                if old.get("audio") and not new_rec.get("audio"):
                    new_rec["audio"] = old["audio"]
                if old.get("has_output"):
                    new_rec["has_output"] = True
                master[index[k]] = new_rec
                updated += 1
            else:
                skipped += 1
        else:
            master.append(new_rec)
            index[k] = len(master) - 1
            added += 1

    action = "DRY-RUN" if args.dry_run else "MERGED"
    if not args.dry_run:
        _atomic_write_json(args.master, master)
    print(
        f"{action}: added={added}, skipped={skipped}, updated={updated}, "
        f"total={len(master)} ({args.master})"
    )


def cmd_status(args):
    master = _load_list(args.master)
    need_tags = _parse_tags(args.need_output)
    tags = Counter(e.get("tag", "?") for e in master)
    levels = Counter(e.get("level", "?") for e in master)
    with_audio = sum(1 for e in master if (e.get("audio") or "").strip())
    with_output = sum(1 for e in master if e.get("has_output") is True)
    missing_output = [
        e for e in master
        if e.get("tag") in need_tags and e.get("has_output") is not True
    ]

    print(f"Total words: {len(master)}")
    print(f"Tags: {dict(sorted(tags.items()))}")
    print(f"Levels: {dict(sorted(levels.items()))}")
    print(f"Audio coverage: {with_audio}/{len(master)} ({len(master) - with_audio} missing)")
    print(f"Output coverage (all): {with_output}/{len(master)}")
    print(f"Missing output for {sorted(need_tags)}: {len(missing_output)}")

    if args.export_missing:
        # Strip master-only tracking fields before writing a batch-compatible JSON
        export_items = [
            {k: v for k, v in e.items() if k not in ("batch", "source", "has_output", "reading_plan")}
            for e in missing_output
        ]
        _atomic_write_json(args.export_missing, export_items)
        print(f"Exported {len(export_items)} missing-output item(s) to {args.export_missing}")


def cmd_mark_output(args):
    master = _load_list(args.master)
    tags = _parse_tags(args.tags)
    from_words = existing_words(args.from_json, args.from_apkg) if (args.from_json or args.from_apkg) else set()
    if not tags and not from_words:
        raise ValueError("Specify at least one of --from-apkg, --from-json, or --tags")

    changed = 0
    for entry in master:
        if not isinstance(entry, dict) or not entry.get("word"):
            continue
        match = False
        if from_words and word_key(entry["word"]) in from_words:
            match = True
        if tags and entry.get("tag") in tags:
            match = True
        if match and entry.get("has_output") is not True:
            entry["has_output"] = True
            changed += 1

    action = "DRY-RUN" if args.dry_run else "UPDATED"
    if not args.dry_run:
        _atomic_write_json(args.master, master)
    print(f"{action}: marked {changed} word(s) with has_output=true ({args.master})")


def _parse_mcp_notes_file(path):
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    rows = []
    if isinstance(data, dict) and isinstance(data.get("notes"), list):
        for n in data["notes"]:
            if not isinstance(n, dict):
                continue
            fields = n.get("fields") or {}
            word = ""
            if "Word" in fields and isinstance(fields["Word"], dict):
                word = str(fields["Word"].get("value", "")).strip()
            elif fields:
                first = min(
                    (v for v in fields.values() if isinstance(v, dict)),
                    key=lambda f: f.get("order", 0),
                    default=None,
                )
                if first is not None:
                    word = str(first.get("value", "")).strip()
            if not word:
                continue
            audio = None
            if "Audio" in fields and isinstance(fields["Audio"], dict):
                audio = str(fields["Audio"].get("value", "")).strip()
            nid = n.get("noteId")
            rows.append({"nid": nid if isinstance(nid, int) else None, "word": word, "audio": audio})
        return rows
    if isinstance(data, dict) and isinstance(data.get("noteLabels"), list):
        for item in data["noteLabels"]:
            if not isinstance(item, dict):
                continue
            word = str(item.get("firstField", "")).strip()
            if not word:
                continue
            nid = item.get("noteId")
            rows.append({"nid": nid if isinstance(nid, int) else None, "word": word, "audio": None})
        return rows
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str) and item.strip():
                rows.append({"nid": None, "word": item.strip(), "audio": None})
            elif isinstance(item, dict) and isinstance(item.get("word"), str) and item["word"].strip():
                nid = item.get("nid")
                audio = item.get("audio")
                rows.append({
                    "nid": nid if isinstance(nid, int) else None,
                    "word": item["word"].strip(),
                    "audio": str(audio).strip() if isinstance(audio, str) else None,
                })
        return rows
    raise ValueError(f"Unsupported notes file format: {path}")


def cmd_reconcile_mcp(args):
    if not args.word_notes and not args.output_notes:
        raise ValueError("Specify at least one of --word-notes or --output-notes")

    master = _load_list(args.master)
    index = {word_key(e["word"]): i for i, e in enumerate(master) if isinstance(e, dict) and e.get("word")}
    parts = []

    if args.word_notes:
        live_words = {}
        for path in args.word_notes:
            for row in _parse_mcp_notes_file(path):
                k = word_key(row["word"])
                prev = live_words.get(k)
                if prev is None:
                    live_words[k] = dict(row)
                else:
                    if row["nid"] is not None:
                        prev["nid"] = row["nid"]
                    if row["audio"] is not None and (row["audio"] or prev["audio"] is None):
                        prev["audio"] = row["audio"]

        nid_updated = 0
        audio_filled = 0
        audio_overwritten = 0
        for k, row in live_words.items():
            idx = index.get(k)
            if idx is None:
                continue
            entry = master[idx]
            if row["nid"] is not None and entry.get("nid") != row["nid"]:
                entry["nid"] = row["nid"]
                nid_updated += 1
            live_audio = row["audio"]
            if live_audio:
                cur_audio = (entry.get("audio") or "").strip()
                if not cur_audio:
                    entry["audio"] = live_audio
                    audio_filled += 1
                elif args.overwrite_audio and cur_audio != live_audio:
                    entry["audio"] = live_audio
                    audio_overwritten += 1

        in_anki_only = sorted(live_words[k]["word"] for k in (set(live_words) - set(index)))
        in_master_only = sorted(master[index[k]]["word"] for k in (set(index) - set(live_words)))
        parts.append(
            f"word_notes={len(live_words)}, nid_updated={nid_updated}, "
            f"audio_filled={audio_filled}, audio_overwritten={audio_overwritten}, "
            f"in_anki_only={len(in_anki_only)}, in_master_only={len(in_master_only)}"
        )
        if in_anki_only:
            print(f"In Anki Word only: {in_anki_only[:20]}{'...' if len(in_anki_only) > 20 else ''}")
        if in_master_only:
            print(f"In master only: {in_master_only[:20]}{'...' if len(in_master_only) > 20 else ''}")

    if args.output_notes:
        live_out = {}
        for path in args.output_notes:
            for row in _parse_mcp_notes_file(path):
                live_out[word_key(row["word"])] = row["word"]
        output_keys = set(live_out)
        marked_true = 0
        cleared_false = 0
        for k, idx in index.items():
            entry = master[idx]
            should_have = k in output_keys
            prev_have = entry.get("has_output") is True
            if should_have and not prev_have:
                entry["has_output"] = True
                marked_true += 1
            elif not should_have and prev_have:
                entry["has_output"] = False
                cleared_false += 1
            elif "has_output" not in entry:
                entry["has_output"] = should_have
        output_in_anki_only = sorted(live_out[k] for k in (output_keys - set(index)))
        parts.append(
            f"output_notes={len(live_out)}, marked_true={marked_true}, "
            f"cleared_false={cleared_false}, output_in_anki_only={len(output_in_anki_only)}"
        )
        if output_in_anki_only:
            print(f"In Anki Word Output only: {output_in_anki_only[:20]}{'...' if len(output_in_anki_only) > 20 else ''}")

    action = "DRY-RUN" if args.dry_run else "RECONCILED"
    if not args.dry_run:
        _atomic_write_json(args.master, master)
    print(f"{action}: {'; '.join(parts)} ({args.master})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_merge = sub.add_parser("merge", help="Merge a verified batch JSON into the master JSON")
    p_merge.add_argument("--master", required=True, help="Master JSON path (e.g. data/vocab_master.json)")
    p_merge.add_argument("--batch", required=True, help="Batch JSON path")
    p_merge.add_argument("--batch-id", help="Optional batch identifier (default: batch filename stem)")
    p_merge.add_argument("--source", help="Optional source description (e.g. tpo54-p2)")
    p_merge.add_argument("--reading-plan", help="Optional reading plan JSON to attach summary metadata")
    p_merge.add_argument("--output-tags", help="Mark words with these tags as has_output=true (e.g. A / A,B / all)")
    p_merge.add_argument("--update-existing", action="store_true", help="Overwrite existing entries (preserving nid/audio/has_output)")
    p_merge.add_argument("--dry-run", action="store_true", help="Show changes without modifying --master")
    p_merge.set_defaults(func=cmd_merge)

    p_status = sub.add_parser("status", help="Show master vocabulary stats and export missing output cards")
    p_status.add_argument("--master", required=True, help="Master JSON path")
    p_status.add_argument("--need-output", default="A", help="Tag filter to check output coverage (default: A)")
    p_status.add_argument("--export-missing", help="Optional JSON output path for words missing output cards")
    p_status.set_defaults(func=cmd_status)

    p_mark = sub.add_parser("mark-output", help="Mark entries in master JSON as having Word Output cards")
    p_mark.add_argument("--master", required=True, help="Master JSON path")
    p_mark.add_argument("--from-apkg", help="Read-only Word Output .apkg to mark matching words")
    p_mark.add_argument("--from-json", help="Read-only word/batch JSON to mark matching words")
    p_mark.add_argument("--tags", help="Mark all entries matching these tags (e.g. A / A,B / all)")
    p_mark.add_argument("--dry-run", action="store_true", help="Show changes without modifying --master")
    p_mark.set_defaults(func=cmd_mark_output)

    p_rec = sub.add_parser("reconcile-mcp", help="Reconcile master JSON with Anki MCP find_notes/notes_info dumps")
    p_rec.add_argument("--master", required=True, help="Master JSON path")
    p_rec.add_argument("--word-notes", action="append", default=[], help="Word deck MCP JSON file (repeatable)")
    p_rec.add_argument("--output-notes", action="append", default=[], help="Word Output deck MCP JSON file (repeatable)")
    p_rec.add_argument("--overwrite-audio", action="store_true", help="Overwrite non-empty audio with Anki Audio value")
    p_rec.add_argument("--dry-run", action="store_true", help="Show changes without modifying --master")
    p_rec.set_defaults(func=cmd_reconcile_mcp)

    args = parser.parse_args()
    try:
        args.func(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
