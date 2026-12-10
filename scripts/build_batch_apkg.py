#!/usr/bin/env python3
"""Build and verify TOEFL Word .apkg batches (Reading + optional Output cards)."""

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile

from anki.collection import (
    Collection,
    DeckIdLimit,
    ExportAnkiPackageOptions,
    ImportAnkiPackageOptions,
    ImportAnkiPackageRequest,
)

DECK_ID = 1778692557914
NT_ID = 1793126107942
OUTPUT_DECK_ID = 1796878818523
OUTPUT_NT_ID = 1796878818525

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DB = os.path.join(SKILL_DIR, 'resources', 'template_base.anki2')

IRREGULAR_FORMS = {
    'freeze': ['froze', 'frozen'],
    'sting': ['stung'],
    'split': ['split'],
    'sweep': ['swept'],
    'cling': ['clung'],
    'flee': ['fled'],
    'seek': ['sought'],
    'arise': ['arose', 'arisen'],
    'forbid': ['forbade', 'forbidden'],
    'strive': ['strove', 'striven'],
    'undergo': ['underwent', 'undergone'],
    'withdraw': ['withdrew', 'withdrawn'],
    'withstand': ['withstood'],
}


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


def build_word_regex(word):
    w = word.strip().lower()
    stems = {re.escape(w)}
    if w in IRREGULAR_FORMS:
        for irr in IRREGULAR_FORMS[w]:
            stems.add(re.escape(irr))
    if len(w) >= 4:
        if w.endswith('e'):
            stems.add(re.escape(w[:-1]))
        if w.endswith('y'):
            stems.add(re.escape(w[:-1]) + 'i')
        if w.endswith('sis'):
            stems.add(re.escape(w[:-3]) + 'se')
        stems.add(re.escape(w) + re.escape(w[-1]))
    stem_pat = '(?:' + '|'.join(sorted(stems, key=len, reverse=True)) + ')'
    return re.compile(r'\b' + stem_pat + r'(?:s|es|ed|d|ing|ly|er|est)?\b', re.I)


def mask_target_word(text, word, blank_html='[ _____ ]'):
    pat = build_word_regex(word)
    plain = re.sub(r'</?b>', '', text)
    masked, count = pat.subn(blank_html, plain)
    if count > 0:
        return masked, True
    return plain, False


def compile_reverse_prompt(core, word):
    pat = build_word_regex(word)
    if len(core) == 1:
        c = core[0]
        cue_txt = pat.sub('[ _____ ]', c.get('cue', '')) if c.get('cue') else ''
        cue = f' <span class="cue">（{cue_txt}）</span>' if cue_txt else ''
        return f'<div class="core-single"><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</div>'
    lis = []
    for c in core:
        cue_txt = pat.sub('[ _____ ]', c.get('cue', '')) if c.get('cue') else ''
        cue = f' <span class="cue">（{cue_txt}）</span>' if cue_txt else ''
        lis.append(f'<li><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</li>')
    return '<ol class="core-list">' + ''.join(lis) + '</ol>'


def compile_reverse_colloc(senses, word):
    items = []
    for s in senses:
        collocs = s.get('collocations') or []
        if not collocs:
            continue
        c = collocs[0]
        masked_en, _ = mask_target_word(c['en'], word, '[ _____ ]')
        items.append(
            f'<span class="colloc-item"><strong class="colloc-en">{masked_en}</strong> '
            f'<span class="colloc-zh">{c["zh"]}</span></span>'
        )
    return ''.join(items)


def compile_cloze_prompt(senses, word):
    blocks = []
    for s in senses[:2]:
        masked_en, hit = mask_target_word(s['ex_en'], word, '<span class="cloze-blank">[ _____ ]</span>')
        if not hit:
            # Fallback: mask first bolded segment in ex_en
            masked_en = re.sub(r'<b>.*?</b>', '<span class="cloze-blank">[ _____ ]</span>', s['ex_en'], count=1)
            masked_en = re.sub(r'</?b>', '', masked_en)
        blocks.append(
            f'<div class="cloze-item">'
            f'<div class="cloze-en">{masked_en}</div>'
            f'<div class="cloze-zh"><span class="pos">{s["pos"]}</span> {s["ex_zh"]}</div>'
            f'</div>'
        )
    return ''.join(blocks)


def build_word_hint(word):
    parts = word.strip().split()
    hints = []
    total_letters = sum(len(p) for p in parts)
    for p in parts:
        if len(p) <= 1:
            hints.append(p)
        else:
            hints.append(p[0] + ' ' + ' '.join(['_'] * (len(p) - 1)))
    return f'{"   ".join(hints)}  ({total_letters} letters)'


def parse_tag_filter(raw):
    if raw is None:
        return set()
    val = raw.strip().lower()
    if val in ('all', '*'):
        return {'A', 'B', 'C'}
    tags = {t.strip().upper() for t in raw.split(',') if t.strip()}
    for t in tags:
        assert t in ('A', 'B', 'C'), f'Invalid tag filter: {t!r}'
    return tags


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


def strip_front_visible(q_html):
    s = re.sub(r'<style>.*?</style>', ' ', q_html, flags=re.S)
    s = re.sub(r'<script>.*?</script>', ' ', s, flags=re.S)
    s = re.sub(r'<[^>]+>', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def main():
    parser = argparse.ArgumentParser(description='Build Option C TOEFL Anki .apkg batch')
    parser.add_argument('--input', required=True, help='Path to structured JSON array')
    parser.add_argument('--output', required=True, help='Output .apkg path')
    parser.add_argument('--existing-apkg', help='Optional existing .apkg to deduplicate against')
    parser.add_argument('--reverse', nargs='?', const='A', default=None, help='Generate reverse recall cards for tags (default: A, or e.g. A,B / all)')
    parser.add_argument('--cloze', nargs='?', const='A', default=None, help='Generate context cloze cards for tags (default: A, or e.g. A,B / all)')
    parser.add_argument('--output-only', action='store_true', help='Only generate output cards (do not touch/export Word reading deck)')
    parser.add_argument('--output-deck', default='Word Output', help='Name of the separate output deck (default: "Word Output")')
    parser.add_argument('--verify', action='store_true', help='Verify seamless default import, rendering & anti-spoiler')
    args = parser.parse_args()

    rev_tags = parse_tag_filter(args.reverse)
    cloze_tags = parse_tag_filter(args.cloze)
    use_output = bool(rev_tags or cloze_tags)
    if args.output_only and not use_output:
        raise ValueError('--output-only requires --reverse and/or --cloze')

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

    expected_read_notes = 0 if args.output_only else len(items)
    expected_out_notes = 0
    expected_out_cards = 0

    with tempfile.TemporaryDirectory() as tmp:
        work_db = os.path.join(tmp, 'batch.anki2')
        shutil.copy2(TEMPLATE_DB, work_db)
        col = Collection(work_db)
        assert col.note_count() == 0

        read_nt = col.models.get(NT_ID)
        assert read_nt['name'] == '背單字'

        if not args.output_only:
            for item in items:
                note = col.new_note(read_nt)
                note['Word'] = item['word'].strip()
                note['IPA'] = item['ipa'].strip()
                note['Level'] = item['level'].strip()
                note['Core'] = compile_core(item['core'])
                note['Senses'] = compile_senses(item['senses'], item['tag'])
                note['Extra'] = compile_extra(item.get('extra', {}))
                note['Audio'] = item.get('audio', '')
                note.tags = [item['tag']]
                col.add_note(note, DECK_ID)

        if use_output:
            out_nt = col.models.get(OUTPUT_NT_ID)
            assert out_nt['name'] == '背單字（輸出）'
            if args.output_deck != 'Word Output':
                d = col.decks.get(OUTPUT_DECK_ID)
                d['name'] = args.output_deck
                col.decks.save(d)
            for item in items:
                en_rev = item['tag'] in rev_tags
                en_cloze = item['tag'] in cloze_tags
                if not (en_rev or en_cloze):
                    continue
                w = item['word'].strip()
                onote = col.new_note(out_nt)
                onote['Word'] = w
                onote['IPA'] = item['ipa'].strip()
                onote['Level'] = item['level'].strip()
                onote['Core'] = compile_core(item['core'])
                onote['ReversePrompt'] = compile_reverse_prompt(item['core'], w)
                onote['ReverseColloc'] = compile_reverse_colloc(item['senses'], w)
                onote['ClozePrompt'] = compile_cloze_prompt(item['senses'], w)
                onote['WordHint'] = build_word_hint(w)
                onote['Senses'] = compile_senses(item['senses'], item['tag'])
                onote['Extra'] = compile_extra(item.get('extra', {}))
                onote['Audio'] = item.get('audio', '')
                onote['EnableReverse'] = '1' if en_rev else ''
                onote['EnableCloze'] = '1' if en_cloze else ''
                onote.tags = [item['tag']]
                col.add_note(onote, OUTPUT_DECK_ID)
                expected_out_notes += 1
                expected_out_cards += (1 if en_rev else 0) + (1 if en_cloze else 0)
        else:
            # Pure reading mode: keep exported package clean without empty output deck/notetype
            col.decks.remove([OUTPUT_DECK_ID])
            col.models.remove(OUTPUT_NT_ID)

        if args.output_only:
            limit = DeckIdLimit(OUTPUT_DECK_ID)
        elif not use_output:
            limit = DeckIdLimit(DECK_ID)
        else:
            limit = None

        out_dir = os.path.dirname(os.path.abspath(args.output))
        os.makedirs(out_dir, exist_ok=True)
        col.export_anki_package(
            out_path=args.output,
            options=ExportAnkiPackageOptions(with_scheduling=False, with_deck_configs=False, with_media=False),
            limit=limit,
        )
        col.close()

    print(
        f'Exported {args.output} ({os.path.getsize(args.output)} bytes) | '
        f'Reading notes: {expected_read_notes}, Output notes: {expected_out_notes} ({expected_out_cards} cards)'
    )

    if args.verify:
        expected_total_new_notes = expected_read_notes + expected_out_notes
        with tempfile.TemporaryDirectory() as tmp:
            # Simulate an existing user collection with 1 reading note (Word deck only)
            u_db = os.path.join(tmp, 'user.anki2')
            shutil.copy2(TEMPLATE_DB, u_db)
            ucol = Collection(u_db)
            ucol.decks.remove([OUTPUT_DECK_ID])
            ucol.models.remove(OUTPUT_NT_ID)
            rnt = ucol.models.get(NT_ID)
            dummy = ucol.new_note(rnt)
            dummy['Word'] = '__existing_placeholder__'
            dummy['IPA'] = '/test/'
            dummy['Level'] = 'B2'
            dummy['Core'] = 'test'
            dummy['Senses'] = 'test'
            ucol.add_note(dummy, DECK_ID)
            read_nt_count_before = sum(1 for m in ucol.models.all() if '背單字' in m['name'])
            assert read_nt_count_before == 1

            res = ucol.import_anki_package(ImportAnkiPackageRequest(
                package_path=args.output,
                options=ImportAnkiPackageOptions(),
            ))
            assert len(res.log.new) == expected_total_new_notes, f'Expected {expected_total_new_notes} new notes, got {len(res.log.new)}'
            assert len(res.log.conflicting) == 0, f'Conflicting: {len(res.log.conflicting)}'
            nt_names = [m['name'] for m in ucol.models.all() if '背單字' in m['name']]
            assert all('+' not in n for n in nt_names), f'Duplicate notetype created: {nt_names}'

            spoiler_hits = []
            verified_out_cards = 0
            for n_entry in res.log.new:
                note = ucol.get_note(n_entry.id.nid)
                w = note['Word']
                pat = build_word_regex(w)
                nt_name = note.note_type()['name']
                for card in note.cards():
                    q, a = card.question(), card.answer()
                    assert q and a and '{{' not in q and '{{' not in a
                    if nt_name == '背單字（輸出）':
                        verified_out_cards += 1
                        assert ucol.decks.name(card.did) == args.output_deck, f'Output card in wrong deck {ucol.decks.name(card.did)}'
                        vis = strip_front_visible(q)
                        if pat.search(vis):
                            spoiler_hits.append((w, card.ord, vis[:120]))
                    else:
                        assert ucol.decks.name(card.did) == 'Word', f'Reading card in wrong deck {ucol.decks.name(card.did)}'

            assert verified_out_cards == expected_out_cards, f'Expected {expected_out_cards} output cards, got {verified_out_cards}'
            assert not spoiler_hits, f'Spoiler detected on output card fronts: {spoiler_hits[:5]}'
            ucol.close()
        print(
            f'Seamless default import, render & anti-spoiler verification PASSED! '
            f'(notetypes={nt_names}, output_cards={verified_out_cards})'
        )


if __name__ == '__main__':
    main()
