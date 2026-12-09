#!/usr/bin/env python3
"""Build and verify a TOEFL Word .apkg batch using the fixed Option C template."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import sqlite3

from anki.collection import (
    Collection,
    DeckIdLimit,
    ExportAnkiPackageOptions,
    ImportAnkiPackageOptions,
    ImportAnkiPackageRequest,
)

DECK_ID = 1778692557914
NT_ID = 1793126107942
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DB = os.path.join(SKILL_DIR, 'resources', 'template_base.anki2')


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
        db_bytes = subprocess.run(
            ['/opt/homebrew/bin/zstd', '-d', '-c'],
            input=z.read('collection.anki21b'),
            capture_output=True,
            check=True,
        ).stdout
    with tempfile.NamedTemporaryFile(suffix='.db') as tf:
        tf.write(db_bytes)
        tf.flush()
        con = sqlite3.connect(tf.name)
        con.create_collation('unicase', lambda a, b: (a.lower() > b.lower()) - (a.lower() < b.lower()))
        words = {r[0].strip().lower() for r in con.execute('SELECT sfld FROM notes').fetchall()}
        con.close()
    return words


def main():
    parser = argparse.ArgumentParser(description='Build Option C TOEFL Anki .apkg batch')
    parser.add_argument('--input', required=True, help='Path to structured JSON array')
    parser.add_argument('--output', required=True, help='Output .apkg path')
    parser.add_argument('--existing-apkg', help='Optional existing .apkg to deduplicate against')
    parser.add_argument('--verify', action='store_true', help='Verify seamless default import & card rendering')
    args = parser.parse_args()

    assert os.path.exists(TEMPLATE_DB), f'Missing template DB: {TEMPLATE_DB}'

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

    with tempfile.TemporaryDirectory() as tmp:
        work_db = os.path.join(tmp, 'batch.anki2')
        shutil.copy2(TEMPLATE_DB, work_db)
        col = Collection(work_db)
        assert col.note_count() == 0
        nt = col.models.get(NT_ID)
        assert nt['name'] == '背單字'

        for item in items:
            note = col.new_note(nt)
            note['Word'] = item['word'].strip()
            note['IPA'] = item['ipa'].strip()
            note['Level'] = item['level'].strip()
            note['Core'] = compile_core(item['core'])
            note['Senses'] = compile_senses(item['senses'], item['tag'])
            note['Extra'] = compile_extra(item.get('extra', {}))
            note['Audio'] = ''
            note.tags = [item['tag']]
            col.add_note(note, DECK_ID)

        out_dir = os.path.dirname(os.path.abspath(args.output))
        os.makedirs(out_dir, exist_ok=True)
        col.export_anki_package(
            out_path=args.output,
            options=ExportAnkiPackageOptions(with_scheduling=False, with_deck_configs=False, with_media=False),
            limit=DeckIdLimit(DECK_ID),
        )
        col.close()
    print(f'Exported {args.output} ({os.path.getsize(args.output)} bytes)')

    if args.verify:
        with tempfile.TemporaryDirectory() as tmp:
            # Simulate an existing user collection with 1 dummy note of the same notetype
            u_db = os.path.join(tmp, 'user.anki2')
            shutil.copy2(TEMPLATE_DB, u_db)
            ucol = Collection(u_db)
            nt = ucol.models.get(NT_ID)
            dummy = ucol.new_note(nt)
            dummy['Word'] = '__existing_placeholder__'
            dummy['IPA'] = '/test/'
            dummy['Level'] = 'B2'
            dummy['Core'] = 'test'
            dummy['Senses'] = 'test'
            ucol.add_note(dummy, DECK_ID)
            nt_count_before = len(ucol.models.all())

            res = ucol.import_anki_package(ImportAnkiPackageRequest(
                package_path=args.output,
                options=ImportAnkiPackageOptions(),
            ))
            assert len(res.log.new) == len(items), f'Expected {len(items)} new, got {len(res.log.new)}'
            assert len(res.log.conflicting) == 0, f'Conflicting: {len(res.log.conflicting)}'
            assert len(ucol.models.all()) == nt_count_before, f'Extra notetype created: {[m["name"] for m in ucol.models.all()]}'

            for n_entry in res.log.new:
                note = ucol.get_note(n_entry.id.nid)
                card = note.cards()[0]
                assert card.did == DECK_ID, f'Card {card.id} not in Word deck'
                q, a = card.question(), card.answer()
                assert q and a and '{{' not in q and '{{' not in a
            ucol.close()
        print(f'Seamless default import & {len(items)}-card render verification: PASSED!')


if __name__ == '__main__':
    main()
