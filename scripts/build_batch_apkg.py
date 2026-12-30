#!/usr/bin/env python3
"""Build and verify Option C TOEFL Anki .apkg batches (Reading + optional Output cards)."""

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from card_compiler import (
    DECK_ID,
    NT_ID,
    OUTPUT_DECK_ID,
    OUTPUT_MODEL,
    OUTPUT_NT_ID,
    READING_MODEL,
    SKILL_DIR,
    _mask_cue,
    _strip_scripts,
    build_word_hint,
    compile_cloze_prompt,
    compile_core,
    compile_extra,
    compile_output_fields,
    compile_reading_fields,
    compile_reverse_colloc,
    compile_reverse_prompt,
    compile_senses,
    mask_target_word,
    parse_tag_filter,
    render_preview_html,
    strip_front_visible,
    validate_allowed_html,
    validate_items,
)
from prepare_reading import check_reading_items
from tts_audio import TTS_PRESETS, synthesize_word
from vocabulary import build_derivative_regex, build_word_regex, existing_words, word_key

from anki.collection import (
    Collection,
    DeckIdLimit,
    ExportAnkiPackageOptions,
    ImportAnkiPackageOptions,
    ImportAnkiPackageRequest,
)

TEMPLATE_DB = os.path.join(SKILL_DIR, 'resources', 'template_base.anki2')


def main():
    parser = argparse.ArgumentParser(description='Build Option C TOEFL Anki .apkg batch')
    parser.add_argument('--input', required=True, help='Path to structured JSON array')
    parser.add_argument('--output', required=True, help='Output .apkg path')
    parser.add_argument('--existing-apkg', help='Optional existing .apkg to deduplicate against')
    parser.add_argument(
        '--existing-json',
        action='append',
        default=[],
        help='Read-only vocabulary master, word list, or Anki MCP find_notes/notes_info JSON (repeatable)',
    )
    parser.add_argument('--reading-plan', help='Check selection and first examples against prepare_reading.py output')
    parser.add_argument('--reverse', nargs='?', const='A', default=None, help='Generate reverse recall cards for tags (default: A, or e.g. A,B / all)')
    parser.add_argument('--cloze', nargs='?', const='A', default=None, help='Generate context cloze cards for tags (default: A, or e.g. A,B / all)')
    parser.add_argument('--output-only', action='store_true', help='Only generate output cards (do not touch/export Word reading deck)')
    parser.add_argument('--output-deck', default='Word Output', help='Name of the separate output deck (default: "Word Output")')
    parser.add_argument('--preview', help='Optional standalone light/dark/mobile HTML preview path')
    parser.add_argument('--with-tts', nargs='?', const='auto', default=None, choices=('auto', 'edge', 'macos'),
                        help='Synthesize pronunciation audio for empty audio fields (auto/edge/macos)')
    parser.add_argument('--tts-preset', choices=tuple(TTS_PRESETS), default=None,
                        help='Named TTS preset (e.g. ava-vocab, ava-slow); implies --with-tts if omitted')
    parser.add_argument('--tts-voice', help='Optional voice name for --with-tts')
    parser.add_argument('--tts-rate', help='Optional speaking rate override for --with-tts')
    parser.add_argument('--tts-cache', help='Optional directory to cache synthesized TTS audio files')
    parser.add_argument('--verify', action='store_true', help='Verify seamless default import, rendering & anti-spoiler')
    args = parser.parse_args()
    if args.tts_preset and args.with_tts is None:
        args.with_tts = TTS_PRESETS[args.tts_preset]['engine']
    if not __debug__:
        parser.error('Run without -O to enable all quality and import checks')
    protected = (args.input, args.existing_apkg, *args.existing_json, args.reading_plan, TEMPLATE_DB)
    if any(Path(args.output).resolve() == Path(p).resolve() for p in protected if p):
        parser.error('Use a separate output file. Source data and the template are read-only.')
    if args.preview:
        preview_protected = protected + (args.output,)
        if any(Path(args.preview).resolve() == Path(p).resolve() for p in preview_protected if p):
            parser.error('Use a separate --preview path. Source data, template, and output .apkg are protected.')

    rev_tags = parse_tag_filter(args.reverse)
    cloze_tags = parse_tag_filter(args.cloze)
    use_output = bool(rev_tags or cloze_tags)
    if args.output_only and not use_output:
        raise ValueError('--output-only requires --reverse and/or --cloze')

    assert os.path.exists(TEMPLATE_DB), f'Missing template DB: {TEMPLATE_DB}'

    with open(args.input, 'r', encoding='utf-8') as f:
        items = json.load(f)

    if not isinstance(items, list):
        parser.error('--input must be a JSON array')
    try:
        if args.reading_plan:
            plan = json.loads(Path(args.reading_plan).read_text(encoding='utf-8-sig'))
            check_reading_items(items, plan)
        existing = existing_words(args.existing_json, args.existing_apkg)
        dups = [it['word'] for it in items if word_key(it['word']) in existing]
        if dups:
            print(f'Skipped {len(dups)} duplicate word(s): {dups}')
            items = [it for it in items if word_key(it['word']) not in existing]
        validate_items(items)
    except (ValueError, AssertionError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    if not items or (args.output_only and not any(it['tag'] in rev_tags | cloze_tags for it in items)):
        parser.error('No eligible new cards. No package written.')
    print(f'Quality Gate PASSED for {len(items)} words!')

    # A failed verification must not leave a bad (or replace a good) package or preview.
    output = Path(args.output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    preview_path = Path(args.preview).absolute() if args.preview else None
    if preview_path:
        preview_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        package_path = os.path.join(folder, 'batch.apkg')
        preview_html = build_package(args, items, rev_tags, cloze_tags, package_path)
        os.replace(package_path, output)
    print(f'Exported {output} ({output.stat().st_size} bytes)')
    if preview_path and preview_html is not None:
        with tempfile.TemporaryDirectory(dir=preview_path.parent) as pfolder:
            tmp_pv = os.path.join(pfolder, 'preview.html')
            Path(tmp_pv).write_text(preview_html, encoding='utf-8')
            os.replace(tmp_pv, preview_path)
        print(f'Preview written to {preview_path}')


def build_package(args, items, rev_tags, cloze_tags, package_path):
    use_output = bool(rev_tags or cloze_tags)
    expected_read_notes = 0 if args.output_only else len(items)
    expected_out_notes = 0
    expected_out_cards = 0
    generated_media = {}
    preview_cards = []
    combined_css = ''

    with tempfile.TemporaryDirectory() as tmp:
        work_db = os.path.join(tmp, 'batch.anki2')
        shutil.copy2(TEMPLATE_DB, work_db)
        col = Collection(work_db)
        assert col.note_count() == 0

        read_nt = col.models.get(NT_ID)
        assert read_nt['name'] == READING_MODEL
        read_css = read_nt.get('css', '')
        out_css = ''

        if args.with_tts:
            tts_dir = os.path.join(tmp, 'tts')
            for item in items:
                en_read = not args.output_only
                en_out = use_output and (item['tag'] in rev_tags or item['tag'] in cloze_tags)
                if not (en_read or en_out):
                    continue
                if item.get('audio', '').strip():
                    continue
                w = item['word'].strip()
                key = word_key(w)
                if key not in generated_media:
                    tts_kwargs = {
                        'engine': args.with_tts,
                        'voice': args.tts_voice,
                        'cache_dir': args.tts_cache,
                    }
                    if getattr(args, 'tts_rate', None) is not None:
                        tts_kwargs['rate'] = args.tts_rate
                    if getattr(args, 'tts_preset', None) is not None:
                        tts_kwargs['preset'] = args.tts_preset
                    audio_path = synthesize_word(w, tts_dir, **tts_kwargs)
                    media_name = col.media.add_file(str(audio_path))
                    generated_media[key] = media_name

        def audio_field_for(item):
            existing_audio = item.get('audio', '')
            if existing_audio.strip():
                return existing_audio
            media_name = generated_media.get(word_key(item['word']))
            return f'[sound:{media_name}]' if media_name else ''

        if not args.output_only:
            for item in items:
                note = col.new_note(read_nt)
                for field_name, value in compile_reading_fields(item, audio=audio_field_for(item)).items():
                    note[field_name] = value
                note.tags = [item['tag']]
                col.add_note(note, DECK_ID)

        if use_output:
            out_nt = col.models.get(OUTPUT_NT_ID)
            assert out_nt['name'] == OUTPUT_MODEL
            out_css = out_nt.get('css', '')
            if args.output_deck != 'Word Output':
                d = col.decks.get(OUTPUT_DECK_ID)
                d['name'] = args.output_deck
                col.decks.save(d)
            for item in items:
                en_rev = item['tag'] in rev_tags
                en_cloze = item['tag'] in cloze_tags
                if not (en_rev or en_cloze):
                    continue
                onote = col.new_note(out_nt)
                for field_name, value in compile_output_fields(
                    item, en_rev, en_cloze, audio=audio_field_for(item)
                ).items():
                    onote[field_name] = value
                onote.tags = [item['tag']]
                col.add_note(onote, OUTPUT_DECK_ID)
                expected_out_notes += 1
                expected_out_cards += (1 if en_rev else 0) + (1 if en_cloze else 0)
        else:
            # Pure reading mode: keep exported package clean without empty output deck/notetype
            col.decks.remove([OUTPUT_DECK_ID])
            col.models.remove(OUTPUT_NT_ID)

        if args.preview:
            if out_css and out_css.startswith(read_css):
                combined_css = out_css
            elif out_css:
                combined_css = read_css + '\n' + out_css
            else:
                combined_css = read_css
            for cid in col.find_cards(''):
                card = col.get_card(cid)
                note = card.note()
                nt = note.note_type()
                nt_name = nt['name']
                is_out = nt_name == OUTPUT_MODEL
                tmpl_name = nt['tmpls'][card.ord]['name']
                preview_cards.append({
                    'kind': 'output' if is_out else 'reading',
                    'deck': col.decks.name(card.did),
                    'template': tmpl_name,
                    'word': note['Word'],
                    'tag': ' '.join(note.tags),
                    'q': card.question(),
                    'a': card.answer(),
                })

        if args.output_only:
            limit = DeckIdLimit(OUTPUT_DECK_ID)
        elif not use_output:
            limit = DeckIdLimit(DECK_ID)
        else:
            limit = None

        col.export_anki_package(
            out_path=package_path,
            options=ExportAnkiPackageOptions(
                with_scheduling=False,
                with_deck_configs=False,
                with_media=bool(generated_media),
            ),
            limit=limit,
        )
        col.close()

    media_note = f', TTS audio: {len(generated_media)}' if generated_media else ''
    print(
        f'Reading notes: {expected_read_notes}, Output notes: {expected_out_notes} ({expected_out_cards} cards){media_note}'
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
                package_path=package_path,
                options=ImportAnkiPackageOptions(),
            ))
            assert len(res.log.new) == expected_total_new_notes, f'Expected {expected_total_new_notes} new notes, got {len(res.log.new)}'
            assert len(res.log.conflicting) == 0, f'Conflicting: {len(res.log.conflicting)}'
            nt_names = [m['name'] for m in ucol.models.all() if '背單字' in m['name']]
            assert all('+' not in n for n in nt_names), f'Duplicate notetype created: {nt_names}'

            media_dir = Path(ucol.media.dir())
            if generated_media:
                for key, fname in generated_media.items():
                    assert (media_dir / fname).is_file(), f'Missing imported TTS media file {fname} for {key}'

            spoiler_hits = []
            verified_out_cards = 0
            verified_read_cards = 0
            for n_entry in res.log.new:
                note = ucol.get_note(n_entry.id.nid)
                w = note['Word']
                pat = build_word_regex(w)
                deriv_pat = build_derivative_regex(w)
                if word_key(w) in generated_media:
                    expected_sound = f'[sound:{generated_media[word_key(w)]}]'
                    assert note['Audio'] == expected_sound, f'{w}: expected Audio={expected_sound}, got {note["Audio"]!r}'
                nt_name = note.note_type()['name']
                for card in note.cards():
                    q, a = card.question(), card.answer()
                    assert q and a and '{{' not in q and '{{' not in a
                    if nt_name == OUTPUT_MODEL:
                        verified_out_cards += 1
                        assert ucol.decks.name(card.did) == args.output_deck, f'Output card in wrong deck {ucol.decks.name(card.did)}'
                        vis = strip_front_visible(q)
                        m_exact = pat.search(vis)
                        if m_exact:
                            spoiler_hits.append((w, card.ord, 'exact', m_exact.group(), vis[:120]))
                        elif deriv_pat is not None:
                            m_deriv = deriv_pat.search(vis)
                            if m_deriv:
                                spoiler_hits.append((w, card.ord, 'derivative', m_deriv.group(), vis[:120]))
                    else:
                        verified_read_cards += 1
                        assert ucol.decks.name(card.did) == 'Word', f'Reading card in wrong deck {ucol.decks.name(card.did)}'

            assert verified_read_cards == expected_read_notes, f'Expected {expected_read_notes} reading cards, got {verified_read_cards}'
            assert verified_out_cards == expected_out_cards, f'Expected {expected_out_cards} output cards, got {verified_out_cards}'
            assert not spoiler_hits, f'Spoiler detected on output card fronts: {spoiler_hits[:5]}'
            ucol.close()
        print(
            f'Seamless default import, render & anti-spoiler verification PASSED! '
            f'(notetypes={nt_names}, output_cards={verified_out_cards})'
        )

    if args.preview:
        return render_preview_html(preview_cards, combined_css)
    return None


if __name__ == '__main__':
    main()
