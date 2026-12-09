#!/usr/bin/env python3
"""Pure-stdlib TOEFL Word .apkg builder for Gemini App cloud sandbox & local Python.

Requires ONLY Python 3 built-in standard library (sqlite3 + zipfile).
Produces an Anki .apkg that imports seamlessly into the existing "Word" deck
without creating duplicate note types or extra templates.
"""

import argparse
import hashlib
import json
import os
import random
import re
import sqlite3
import string
import tempfile
import time
import zipfile

DECK_ID = 1778692557914
NT_ID = 1793126107942
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_APKG = os.path.join(SKILL_DIR, 'resources', 'template_base.apkg')


def validate_allowed_html(s, ctx):
    if '[sound:' in s or '（参考）' in s or '（推定）' in s or '（已核实）' in s:
        raise ValueError(f'{ctx}: forbidden marker in {s!r}')
    tags = re.findall(r'<[^>]+>', s)
    for t in tags:
        if t not in ('<b>', '</b>'):
            raise ValueError(f'{ctx}: disallowed HTML tag {t!r} in {s!r}')
    if s.count('<b>') != s.count('</b>'):
        raise ValueError(f'{ctx}: unbalanced <b> tags in {s!r}')


def validate_items(items):
    seen = set()
    for item in items:
        w = item['word'].strip()
        assert w, 'Empty word'
        wl = w.lower()
        assert wl not in seen, f'Duplicate word in input JSON: {w}'
        seen.add(wl)
        tag = item['tag']
        assert tag in ('A', 'B', 'C'), f'Invalid tag on {w}: {tag}'
        assert item['ipa'].strip() and '/' in item['ipa'] and '<' not in item['ipa'], f'Invalid IPA on {w}'
        assert re.match(r'^(A1|A2|B1|B2|C1|C2)$', item['level']), f'Invalid CEFR on {w}: {item["level"]}'
        assert 1 <= len(item['core']) <= 3 and len(item['core']) == len(item['senses']), f'Core/Senses mismatch on {w}'
        if tag == 'C':
            assert len(item['core']) == 1, f'Tag C must have 1 sense on {w}'
        for c in item['core']:
            assert c['pos'].strip() and c['gloss'].strip()
            validate_allowed_html(c['pos'], f'{w} core.pos')
            validate_allowed_html(c['gloss'], f'{w} core.gloss')
            validate_allowed_html(c.get('cue', ''), f'{w} core.cue')
        for s in item['senses']:
            assert s['pos'].strip() and s['title'].strip()
            assert s['ex_en'].strip() and '<b>' in s['ex_en'], f'Missing <b> in ex_en on {w}'
            assert s['ex_zh'].strip() and '<b>' in s['ex_zh'], f'Missing <b> in ex_zh on {w}'
            validate_allowed_html(s['title'], f'{w} sense.title')
            validate_allowed_html(s.get('usage', ''), f'{w} sense.usage')
            validate_allowed_html(s['ex_en'], f'{w} sense.ex_en')
            validate_allowed_html(s['ex_zh'], f'{w} sense.ex_zh')
            if tag in ('A', 'B'):
                assert len(s.get('collocations', [])) >= 1, f'Missing collocations on {w}'
            if tag == 'A':
                assert s.get('usage', '').strip(), f'Tag A missing usage on {w}'
            for col_item in s.get('collocations', []):
                assert col_item['en'].strip() and col_item['zh'].strip()
                validate_allowed_html(col_item['en'], f'{w} col.en')
                validate_allowed_html(col_item['zh'], f'{w} col.zh')
        ex = item.get('extra', {})
        for k in ('syn', 'deriv', 'tip'):
            validate_allowed_html(ex.get(k, ''), f'{w} extra.{k}')


def compile_core(core):
    if len(core) == 1:
        c = core[0]
        cue = f' <span class="cue">（{c["cue"]}）</span>' if c.get('cue') else ''
        return f'<div class="core-single"><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</div>'
    lis = []
    for c in core:
        cue = f' <span class="cue">（{c["cue"]}）</span>' if c.get('cue') else ''
        lis.append(f'<li><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</li>')
    return '<ol class="core-list">' + ''.join(lis) + '</ol>'


def compile_senses(senses, tag):
    if tag == 'C':
        s = senses[0]
        return f'<div class="sense-card sense-lite"><div class="sense-ex">{s["ex_en"]}</div><div class="ex-zh">{s["ex_zh"]}</div></div>'
    blocks = []
    multi = len(senses) > 1
    for i, s in enumerate(senses, 1):
        num = f'<span class="sense-num">{i}.</span> ' if multi else ''
        head = f'<div class="sense-head">{num}<span class="pos">{s["pos"]}</span> <strong class="sense-title">{s["title"]}</strong></div>'
        usage = f'<div class="sense-usage"><span class="lbl lbl-usage">用法</span>{s["usage"]}</div>' if s.get('usage') else ''
        collocs = ''
        if s.get('collocations'):
            items = ''.join(
                f'<span class="colloc-item"><strong class="colloc-en">{c["en"]}</strong> <span class="colloc-zh">{c["zh"]}</span></span>'
                for c in s['collocations']
            )
            collocs = f'<div class="sense-colloc"><span class="lbl lbl-colloc">搭配</span>{items}</div>'
        ex = f'<div class="sense-ex">{s["ex_en"]}</div><div class="ex-zh">{s["ex_zh"]}</div>'
        blocks.append(f'<div class="sense-card">{head}{usage}{collocs}{ex}</div>')
    return ''.join(blocks)


def compile_extra(extra):
    lines = []
    for key, label in [('tip', '辨析'), ('syn', '同义'), ('deriv', '派生')]:
        val = (extra.get(key) or '').strip()
        if val:
            lines.append(f'<div class="extra-line"><span class="extra-lbl">{label}</span>{val}</div>')
    return ''.join(lines)


def load_existing_words(apkg_path):
    with zipfile.ZipFile(apkg_path, 'r') as z:
        names = set(z.namelist())
        db_name = 'collection.anki21' if 'collection.anki21' in names else ('collection.anki2' if 'collection.anki2' in names else None)
        if not db_name:
            raise RuntimeError('Existing .apkg only contains zstd collection.anki21b; deduplication requires collection.anki21/anki2 in stdlib mode.')
        db_bytes = z.read(db_name)
    with tempfile.NamedTemporaryFile(suffix='.db') as tf:
        tf.write(db_bytes)
        tf.flush()
        con = sqlite3.connect(tf.name)
        words = {str(r[0]).strip().lower() for r in con.execute('SELECT sfld FROM notes').fetchall()}
        con.close()
    return words


def verify_output_apkg(apkg_path, expected_count):
    with zipfile.ZipFile(apkg_path, 'r') as z:
        assert z.testzip() is None, 'Corrupted zip archive'
        names = set(z.namelist())
        assert {'collection.anki21', 'collection.anki2', 'media'}.issubset(names), f'Missing entries: {names}'
        db_bytes = z.read('collection.anki21')
    with tempfile.NamedTemporaryFile(suffix='.db') as tf:
        tf.write(db_bytes)
        tf.flush()
        con = sqlite3.connect(tf.name)
        assert con.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        notes = con.execute('SELECT id, mid, tags, flds, sfld FROM notes').fetchall()
        cards = con.execute('SELECT id, nid, did, ord, type, queue FROM cards').fetchall()
        assert len(notes) == expected_count, f'Expected {expected_count} notes, got {len(notes)}'
        assert len(cards) == expected_count, f'Expected {expected_count} cards, got {len(cards)}'
        for nid, mid, tags, flds, sfld in notes:
            assert mid == NT_ID, f'Unexpected mid {mid}'
            parts = flds.split('\x1f')
            assert len(parts) == 7, f'Expected 7 fields, got {len(parts)}'
            assert parts[0] == sfld and parts[1] and parts[2] and parts[3] and parts[4]
        for cid, nid, did, ord_, ctype, queue in cards:
            assert did == DECK_ID and ord_ == 0 and ctype == 0 and queue == 0
        con.close()


def main():
    parser = argparse.ArgumentParser(description='Pure-stdlib Option C TOEFL Anki .apkg builder')
    parser.add_argument('--input', required=True, help='Path to structured JSON array')
    parser.add_argument('--output', required=True, help='Output .apkg path')
    parser.add_argument('--existing-apkg', help='Optional existing .apkg (collection.anki21) to deduplicate against')
    parser.add_argument('--verify', action='store_true', help='Verify output .apkg SQLite integrity and schema')
    args = parser.parse_args()

    assert os.path.exists(TEMPLATE_APKG), f'Missing template package: {TEMPLATE_APKG}'

    with open(args.input, 'r', encoding='utf-8') as f:
        items = json.load(f)

    if args.existing_apkg:
        existing = load_existing_words(args.existing_apkg)
        dups = [it['word'] for it in items if it['word'].strip().lower() in existing]
        items = [it for it in items if it['word'].strip().lower() not in existing]
        if dups:
            print(f'Skipped {len(dups)} duplicate word(s): {dups}')

    validate_items(items)
    print(f'Quality Gate PASSED for {len(items)} words!')

    with zipfile.ZipFile(TEMPLATE_APKG, 'r') as ztpl:
        anki21_bytes = ztpl.read('collection.anki21')
        anki2_bytes = ztpl.read('collection.anki2')

    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, 'collection.anki21')
        with open(db_path, 'wb') as f:
            f.write(anki21_bytes)

        con = sqlite3.connect(db_path)
        con.execute('DELETE FROM cards')
        con.execute('DELETE FROM notes')

        now_ms = int(time.time() * 1000)
        now_s = int(time.time())
        guid_chars = string.ascii_letters + string.digits

        for idx, item in enumerate(items):
            nid = now_ms + idx * 10
            cid = nid + 1
            guid = ''.join(random.choices(guid_chars, k=10))
            word = item['word'].strip()
            flds = '\x1f'.join([
                word,
                item['ipa'].strip(),
                item['level'].strip(),
                compile_core(item['core']),
                compile_senses(item['senses'], item['tag']),
                compile_extra(item.get('extra', {})),
                '',
            ])
            csum = int(hashlib.sha1(word.encode('utf-8')).hexdigest()[:8], 16)
            tags = f" {item['tag']} "
            con.execute(
                'INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (nid, guid, NT_ID, now_s, -1, tags, flds, word, csum, 0, ''),
            )
            con.execute(
                'INSERT INTO cards (id, nid, did, ord, mod, usn, type, queue, due, ivl, factor, reps, lapses, left, odue, odid, flags, data) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (cid, nid, DECK_ID, 0, now_s, -1, 0, 0, idx + 1, 0, 0, 0, 0, 0, 0, 0, 0, ''),
            )

        con.commit()
        con.close()

        out_dir = os.path.dirname(os.path.abspath(args.output))
        os.makedirs(out_dir, exist_ok=True)
        with zipfile.ZipFile(args.output, 'w', compression=zipfile.ZIP_DEFLATED) as zout:
            zout.write(db_path, 'collection.anki21')
            zout.writestr('collection.anki2', anki2_bytes)
            zout.writestr('media', '{}')

    print(f'Exported {args.output} ({os.path.getsize(args.output)} bytes)')

    if args.verify:
        verify_output_apkg(args.output, len(items))
        print(f'Stdlib SQLite & .apkg verification PASSED for {len(items)} cards!')


if __name__ == '__main__':
    main()
