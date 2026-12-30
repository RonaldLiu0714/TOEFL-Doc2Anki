#!/usr/bin/env python3
"""Compile, verify, and emit Anki MCP add_notes / update_note_fields payloads (pure Python)."""

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from card_compiler import (
    ALLOWED_DEFAULT_DECKS,
    DEFAULT_OUTPUT_DECK,
    DEFAULT_READING_DECK,
    OUTPUT_MODEL,
    PREVIEW_TEMPLATES_PATH,
    READING_MODEL,
    compile_output_fields,
    compile_reading_fields,
    load_preview_templates,
    parse_tag_filter,
    render_preview_html,
    validate_items,
    verify_compiled_note,
)
from prepare_reading import check_reading_items
from tts_audio import TTS_PRESETS, synthesize_word
from vocabulary import existing_words, word_key


def _atomic_write_text(path, content):
    target = Path(path).absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = os.path.join(folder, 'out.tmp')
        Path(tmp).write_text(content, encoding='utf-8')
        os.replace(tmp, target)


def _atomic_write_json(path, data):
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def _combined_css(templates, include_output):
    read_css = templates[READING_MODEL]['css']
    if not include_output:
        return read_css
    out_css = templates[OUTPUT_MODEL]['css']
    if out_css.startswith(read_css):
        return out_css
    return read_css + '\n' + out_css


def _clean_update_fields(fields):
    """Strip sort key ('Word') and empty 'Audio' so existing HyperTTS audio is never wiped."""
    cleaned = {}
    for k, v in fields.items():
        if k == 'Word':
            continue
        if k == 'Audio' and not str(v).strip():
            continue
        cleaned[k] = v
    return cleaned


def _resolve_media_dir(args):
    if args.media_dir:
        return Path(args.media_dir).absolute()
    out_path = Path(args.output).absolute()
    return out_path.parent / f'{out_path.stem}_media'


def _synthesize_for_items(args, items, stage_dir, final_media_dir):
    """Synthesize missing audio once per unique word into stage_dir; return audio maps."""
    media_names = {}
    staged_files = []
    media_uploads = []
    if not args.with_tts:
        return media_names, staged_files, media_uploads

    for it in items:
        if (it.get('audio') or '').strip():
            continue
        w = it['word'].strip()
        key = word_key(w)
        if key in media_names:
            continue
        tts_kwargs = {
            'engine': args.with_tts,
            'voice': args.tts_voice,
            'cache_dir': args.tts_cache,
        }
        if args.tts_rate is not None:
            tts_kwargs['rate'] = args.tts_rate
        if args.tts_preset is not None:
            tts_kwargs['preset'] = args.tts_preset
        src_path = synthesize_word(w, stage_dir, **tts_kwargs)
        fname = Path(src_path).name
        dest_path = final_media_dir / fname
        media_names[key] = fname
        staged_files.append((Path(src_path), dest_path))
        media_uploads.append({
            'tool': 'store_media_file',
            'arguments': {
                'filename': fname,
                'path': str(dest_path.resolve()),
            },
        })
    return media_names, staged_files, media_uploads


def _audio_value(item, media_names):
    existing_audio = item.get('audio', '')
    if existing_audio.strip():
        return existing_audio
    fname = media_names.get(word_key(item['word']))
    return f'[sound:{fname}]' if fname else ''


def build_update_payload(args, items, rev_tags, cloze_tags, templates, stage_dir=None, final_media_dir=None):
    if args.output_note_id is not None and not (rev_tags or cloze_tags):
        raise ValueError('--output-note-id requires --reverse and/or --cloze')
    if len(items) != 1:
        raise ValueError(f'--update-note-id expects exactly 1 word in --input, got {len(items)}')
    item = items[0]
    w = item['word'].strip()
    tag = item['tag']
    preview_cards = []
    updates = []
    required_models = [READING_MODEL]

    # Validate before touching TTS
    pre_read = compile_reading_fields(item)
    verify_compiled_note(READING_MODEL, pre_read, [tag], deck_name=args.deck, templates=templates)
    en_rev = tag in rev_tags
    en_cloze = tag in cloze_tags
    if args.output_note_id is not None:
        if not (en_rev or en_cloze):
            raise ValueError(
                f'{w} (tag {tag}) does not match --reverse/--cloze filter for --output-note-id'
            )
        pre_out = compile_output_fields(item, en_rev, en_cloze)
        verify_compiled_note(OUTPUT_MODEL, pre_out, [tag], deck_name=args.output_deck, templates=templates)

    media_names, staged_files, media_uploads = _synthesize_for_items(
        args, [item], stage_dir, final_media_dir
    )
    audio_val = _audio_value(item, media_names)

    read_fields = compile_reading_fields(item, audio=audio_val)
    preview_cards.extend(
        verify_compiled_note(READING_MODEL, read_fields, [tag], deck_name=args.deck, templates=templates)
    )
    updates.append({
        'tool': 'update_note_fields',
        'arguments': {
            'id': args.update_note_id,
            'fields': _clean_update_fields(read_fields),
        },
    })

    if args.output_note_id is not None:
        out_fields = compile_output_fields(item, en_rev, en_cloze, audio=audio_val)
        preview_cards.extend(
            verify_compiled_note(OUTPUT_MODEL, out_fields, [tag], deck_name=args.output_deck, templates=templates)
        )
        updates.append({
            'tool': 'update_note_fields',
            'arguments': {
                'id': args.output_note_id,
                'fields': _clean_update_fields(out_fields),
            },
        })
        required_models.append(OUTPUT_MODEL)

    payload = {
        'schema_version': 1,
        'mode': 'update_note_fields',
        'required_models': required_models,
        'summary': {
            'word': w,
            'tag': tag,
            'reading_note_id': args.update_note_id,
            'output_note_id': args.output_note_id,
            'updates': len(updates),
            'tts_audio': len(media_uploads),
            'preserves_existing_audio_when_empty': True,
        },
        'media_uploads': media_uploads,
        'updates': updates,
    }
    return payload, preview_cards, args.output_note_id is not None, staged_files


def build_add_payload(args, items, rev_tags, cloze_tags, templates, stage_dir=None, final_media_dir=None):
    use_output = bool(rev_tags or cloze_tags)
    reading_existing = existing_words(args.existing_json, args.existing_apkg)

    if args.live_output_json:
        output_existing = existing_words(args.live_output_json)
    elif args.output_only:
        output_existing = reading_existing
    else:
        output_existing = set()

    reading_items = []
    skipped_reading = []
    if not args.output_only:
        for it in items:
            if word_key(it['word']) in reading_existing:
                skipped_reading.append(it['word'])
            else:
                reading_items.append(it)

    output_items = []
    skipped_output = []
    if use_output:
        for it in items:
            en_rev = it['tag'] in rev_tags
            en_cloze = it['tag'] in cloze_tags
            if not (en_rev or en_cloze):
                continue
            if word_key(it['word']) in output_existing:
                skipped_output.append(it['word'])
            else:
                output_items.append((it, en_rev, en_cloze))

    if not reading_items and not output_items:
        raise ValueError('No eligible new cards. No payload written.')

    # First pass: verify all cards (including anti-spoiler) before synthesizing any audio
    for it in reading_items:
        tag = it['tag']
        verify_compiled_note(READING_MODEL, compile_reading_fields(it), [tag], deck_name=args.deck, templates=templates)
    for it, en_rev, en_cloze in output_items:
        tag = it['tag']
        verify_compiled_note(
            OUTPUT_MODEL,
            compile_output_fields(it, en_rev, en_cloze),
            [tag],
            deck_name=args.output_deck,
            templates=templates,
        )

    tts_candidates = []
    seen_tts = set()
    for it in reading_items + [entry for entry, _, _ in output_items]:
        k = word_key(it['word'])
        if k not in seen_tts:
            seen_tts.add(k)
            tts_candidates.append(it)

    media_names, staged_files, media_uploads = _synthesize_for_items(
        args, tts_candidates, stage_dir, final_media_dir
    )

    batches = []
    required_models = []
    preview_cards = []
    output_cards = 0

    if reading_items:
        read_notes = []
        for it in reading_items:
            tag = it['tag']
            fields = compile_reading_fields(it, audio=_audio_value(it, media_names))
            preview_cards.extend(
                verify_compiled_note(READING_MODEL, fields, [tag], deck_name=args.deck, templates=templates)
            )
            read_notes.append({'fields': fields, 'tags': [tag]})
        batches.append({
            'tool': 'add_notes',
            'arguments': {
                'deck_name': args.deck,
                'model_name': READING_MODEL,
                'allow_duplicate': False,
                'notes': read_notes,
            },
        })
        required_models.append(READING_MODEL)

    if output_items:
        out_notes = []
        for it, en_rev, en_cloze in output_items:
            tag = it['tag']
            fields = compile_output_fields(it, en_rev, en_cloze, audio=_audio_value(it, media_names))
            rendered = verify_compiled_note(
                OUTPUT_MODEL, fields, [tag], deck_name=args.output_deck, templates=templates
            )
            preview_cards.extend(rendered)
            output_cards += len(rendered)
            out_notes.append({'fields': fields, 'tags': [tag]})
        batches.append({
            'tool': 'add_notes',
            'arguments': {
                'deck_name': args.output_deck,
                'model_name': OUTPUT_MODEL,
                'allow_duplicate': False,
                'notes': out_notes,
            },
        })
        required_models.append(OUTPUT_MODEL)

    payload = {
        'schema_version': 1,
        'mode': 'add_notes',
        'required_models': required_models,
        'summary': {
            'reading_notes': len(reading_items),
            'output_notes': len(output_items),
            'output_cards': output_cards,
            'tts_audio': len(media_uploads),
            'skipped_reading': skipped_reading,
            'skipped_output': skipped_output,
            'words': [it['word'].strip() for it in reading_items],
            'output_words': [it['word'].strip() for it, _, _ in output_items],
        },
        'media_uploads': media_uploads,
        'batches': batches,
    }
    return payload, preview_cards, bool(output_items), staged_files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, help='Path to structured word JSON array')
    parser.add_argument('--output', required=True, help='Output MCP payload JSON path')
    parser.add_argument('--reading-plan', help='Optional prepare_reading.py plan JSON for source verification')
    parser.add_argument(
        '--existing-json',
        action='append',
        default=[],
        help='Read-only dedup source: master JSON, word list, or Anki MCP find_notes/notes_info JSON (repeatable)',
    )
    parser.add_argument('--existing-apkg', help='Optional read-only existing .apkg for dedup')
    parser.add_argument(
        '--live-output-json',
        action='append',
        default=[],
        help='Read-only dedup source specifically for Word Output (repeatable)',
    )
    parser.add_argument('--reverse', nargs='?', const='A', default=None, help='Generate reverse recall cards for tags (default: A, or A,B / all)')
    parser.add_argument('--cloze', nargs='?', const='A', default=None, help='Generate context cloze cards for tags (default: A, or A,B / all)')
    parser.add_argument('--output-only', action='store_true', help='Only generate Word Output notes')
    parser.add_argument('--deck', default=DEFAULT_READING_DECK, help=f'Target reading deck (default: "{DEFAULT_READING_DECK}")')
    parser.add_argument('--output-deck', default=DEFAULT_OUTPUT_DECK, help=f'Target output deck (default: "{DEFAULT_OUTPUT_DECK}")')
    parser.add_argument(
        '--allow-custom-deck',
        action='store_true',
        help='Allow deck names outside the default Word / Word Output whitelist',
    )
    parser.add_argument('--preview', help='Optional standalone light/dark/mobile HTML preview path')
    parser.add_argument('--with-tts', nargs='?', const='auto', default=None, choices=('auto', 'edge', 'macos'),
                        help='Synthesize pronunciation audio for empty audio fields (auto/edge/macos)')
    parser.add_argument('--tts-preset', choices=tuple(TTS_PRESETS), default=None,
                        help='Named TTS preset (e.g. ava-vocab, ava-slow); implies --with-tts if omitted')
    parser.add_argument('--tts-voice', default=None, help='Optional voice name override for --with-tts')
    parser.add_argument('--tts-rate', default=None, help='Optional speaking rate override for --with-tts')
    parser.add_argument('--tts-cache', default=None, help='Optional directory to cache synthesized TTS audio files')
    parser.add_argument('--media-dir', default=None, help='Directory to write generated audio files for store_media_file')
    parser.add_argument('--update-note-id', type=int, help='Compile single word into update_note_fields payload for an existing reading note')
    parser.add_argument('--output-note-id', type=int, help='Optional paired existing Word Output note ID (requires --update-note-id)')
    args = parser.parse_args()

    if args.tts_preset and args.with_tts is None:
        args.with_tts = TTS_PRESETS[args.tts_preset]['engine']

    if not __debug__:
        parser.error('Run without -O to enable all quality and anti-spoiler checks')

    if not args.allow_custom_deck:
        if args.deck not in ALLOWED_DEFAULT_DECKS or args.output_deck not in ALLOWED_DEFAULT_DECKS:
            parser.error(
                f'Refusing non-whitelisted deck name(s): deck={args.deck!r}, output_deck={args.output_deck!r}. '
                f'Allowed defaults: {sorted(ALLOWED_DEFAULT_DECKS)}. Pass --allow-custom-deck only if explicitly requested.'
            )

    if args.output_note_id is not None and args.update_note_id is None:
        parser.error('--output-note-id requires --update-note-id')
    if args.update_note_id is not None and args.output_only:
        parser.error('--output-only cannot be combined with --update-note-id')

    protected = (
        args.input,
        args.reading_plan,
        args.existing_apkg,
        *args.existing_json,
        *args.live_output_json,
        PREVIEW_TEMPLATES_PATH,
    )
    if any(Path(args.output).resolve() == Path(p).resolve() for p in protected if p):
        parser.error('Use a separate output file. Source data and templates are read-only.')
    if args.preview:
        pv_protected = protected + (args.output,)
        if any(Path(args.preview).resolve() == Path(p).resolve() for p in pv_protected if p):
            parser.error('Use a separate --preview path. Source data, templates, and output JSON are protected.')

    final_media_dir = _resolve_media_dir(args) if args.with_tts else None
    if final_media_dir and final_media_dir.is_file():
        parser.error(f'--media-dir points to an existing file: {final_media_dir}')

    try:
        rev_tags = parse_tag_filter(args.reverse)
        cloze_tags = parse_tag_filter(args.cloze)
        if args.output_only and not (rev_tags or cloze_tags):
            raise ValueError('--output-only requires --reverse and/or --cloze')

        items = json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
        if not isinstance(items, list):
            raise ValueError('--input must be a JSON array')

        if args.reading_plan:
            plan = json.loads(Path(args.reading_plan).read_text(encoding='utf-8-sig'))
            check_reading_items(items, plan)

        validate_items(items)
        templates = load_preview_templates()

        with tempfile.TemporaryDirectory() as stage_tmp:
            stage_dir = Path(stage_tmp) / 'media'
            if args.update_note_id is not None:
                payload, preview_cards, include_output, staged_files = build_update_payload(
                    args, items, rev_tags, cloze_tags, templates, stage_dir=stage_dir, final_media_dir=final_media_dir
                )
            else:
                payload, preview_cards, include_output, staged_files = build_add_payload(
                    args, items, rev_tags, cloze_tags, templates, stage_dir=stage_dir, final_media_dir=final_media_dir
                )

            preview_html = (
                render_preview_html(preview_cards, _combined_css(templates, include_output))
                if args.preview
                else None
            )

            # Commit staged TTS files only after all validations and preview rendering succeed
            if staged_files:
                final_media_dir.mkdir(parents=True, exist_ok=True)
                for src, dst in staged_files:
                    shutil.copy2(src, dst)
    except (OSError, ValueError, AssertionError, KeyError, TypeError, RuntimeError) as exc:
        parser.error(str(exc))

    _atomic_write_json(args.output, payload)
    if args.preview and preview_html is not None:
        _atomic_write_text(args.preview, preview_html)

    if payload['mode'] == 'update_note_fields':
        s = payload['summary']
        tts_note = f', TTS audio: {s["tts_audio"]}' if s['tts_audio'] else ''
        print(
            f'MCP update payload PASSED for {s["word"]!r}: '
            f'{s["updates"]} update(s) (reading_nid={s["reading_note_id"]}, output_nid={s["output_note_id"]}){tts_note}'
        )
    else:
        s = payload['summary']
        if s['skipped_reading']:
            print(f'Skipped {len(s["skipped_reading"])} duplicate reading word(s): {s["skipped_reading"]}')
        if s['skipped_output']:
            print(f'Skipped {len(s["skipped_output"])} duplicate output word(s): {s["skipped_output"]}')
        tts_note = f', TTS audio: {s["tts_audio"]}' if s['tts_audio'] else ''
        print(
            f'MCP payload PASSED! Reading notes: {s["reading_notes"]}, '
            f'Output notes: {s["output_notes"]} ({s["output_cards"]} cards){tts_note}'
        )
    print(f'Wrote {Path(args.output).absolute()}')
    if args.preview:
        print(f'Preview written to {Path(args.preview).absolute()}')
    if final_media_dir and payload['media_uploads']:
        print(f'Media written to {final_media_dir}')


if __name__ == '__main__':
    main()
