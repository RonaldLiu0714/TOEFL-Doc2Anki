"""Exercise the actual CLI and Anki import in disposable collections."""

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "reading"
sys.path.insert(0, str(ROOT / "scripts"))

from vocabulary import existing_words


def run_script(name, *args):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / name), *map(str, args)],
                          capture_output=True, text=True)


@unittest.skipUnless(importlib.util.find_spec("anki"), "Run with Anki Python for package tests")
class PackageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.output = self.work / "Word.apkg"
        self.plan = self.work / "plan.json"
        self.batch = self.work / "words.json"
        shutil.copyfile(EXAMPLE / "words.json", self.batch)
        result = run_script("prepare_reading.py", EXAMPLE / "article.txt", "--scope", "marked-first",
                            "--candidates", EXAMPLE / "candidates.json", "--output", self.plan)
        self.assertEqual(result.returncode, 0, result.stderr)

    def build(self, *options, success=True):
        result = run_script("build_batch_apkg.py", "--input", self.batch, "--output", self.output,
                            "--verify", *options)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(self.output.is_file())
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def test_reading_and_output_modes(self):
        for flags, counts in [
            ((), (3, 0, 0)),
            (("--reverse", "A", "--cloze", "A"), (3, 2, 4)),
            (("--reverse", "A", "--cloze", "A", "--output-only"), (0, 2, 4)),
            (("--cloze", "all", "--output-only"), (0, 3, 3)),
            (("--reverse", "B", "--output-only"), (0, 1, 1)),
        ]:
            with self.subTest(flags=flags):
                result = self.build("--reading-plan", self.plan, *flags)
                read, output, cards = counts
                self.assertIn(f"Reading notes: {read}, Output notes: {output} ({cards} cards)", result.stdout)
                self.assertIn("verification PASSED", result.stdout)

    def test_old_wordlist_and_json_dedup(self):
        known = self.work / "known.json"
        known.write_text('["Account   For"]')
        result = self.build("--existing-json", known)
        self.assertIn("Reading notes: 2", result.stdout)
        self.assertEqual(known.read_text(), '["Account   For"]')

    def test_repeat_import_preserves_ids_and_source_sentences(self):
        from build_batch_apkg import (Collection, DECK_ID, NT_ID, OUTPUT_DECK_ID, OUTPUT_NT_ID,
                                      ImportAnkiPackageOptions, ImportAnkiPackageRequest, TEMPLATE_DB)
        self.build("--reading-plan", self.plan, "--reverse", "A", "--cloze", "A")
        collection = Collection(shutil.copyfile(TEMPLATE_DB, str(self.work / "test.anki2")))
        request = ImportAnkiPackageRequest(package_path=str(self.output), options=ImportAnkiPackageOptions())
        try:
            for new_count in (5, 0):
                report = collection.import_anki_package(request).log
                self.assertEqual(len(report.new), new_count)
                self.assertFalse(report.conflicting)
                self.assertEqual((collection.note_count(), collection.card_count()), (5, 7))
            originals = {item["word"]: item["senses"][0]["ex_en"] for item in json.loads(self.batch.read_text())}
            for cid in collection.find_cards(""):
                card = collection.get_card(cid)
                note = card.note()
                self.assertIn((note.mid, card.did, len(note.fields)),
                              {(NT_ID, DECK_ID, 7), (OUTPUT_NT_ID, OUTPUT_DECK_ID, 13)})
                self.assertEqual(note["Audio"], "")
                self.assertIn(originals[note["Word"]], card.answer())
        finally:
            collection.close()

    @unittest.skipUnless(shutil.which("zstd"), "Modern package lookup needs zstd")
    def test_existing_package_and_no_empty_export(self):
        self.build("--reading-plan", self.plan, "--reverse", "A", "--cloze", "A")
        existing = self.output.rename(self.work / "old.apkg")
        self.assertEqual(existing_words(apkg_path=existing), {"challenge", "prevailing", "account for"})
        result = self.build("--existing-apkg", existing, success=False)
        self.assertIn("No eligible new cards", result.stderr)
        self.assertFalse(self.output.exists())

    def test_cloze_masks_all_inflected_phrases(self):
        from build_batch_apkg import compile_cloze_prompt, compile_reverse_colloc
        sense = {"ex_en": "They <b>carried out</b> one test and will carry out another.",
                 "ex_zh": "他们做了测试。", "pos": "v.",
                 "collocations": [{"en": "carried out tests", "zh": "做测试"}]}
        prompt = compile_cloze_prompt([sense], "carry out")
        self.assertEqual(prompt.count('class="cloze-blank"'), 2)
        self.assertNotIn("out", prompt)
        self.assertIn("[ _____ ] tests", compile_reverse_colloc([sense], "carry out"))

    def test_reject_unsafe_html_and_unrelated_examples(self):
        data = json.loads(self.batch.read_text())
        data[0]["senses"][0]["ex_en"] = "They <b>challenged</b> his authority."
        self.batch.write_text(json.dumps(data))
        result = self.build("--reading-plan", self.plan, success=False)
        self.assertIn("source sentence", result.stderr)
        data[0]["senses"][0]["pos"] = "<script>bad</script>"
        self.batch.write_text(json.dumps(data))
        self.assertIn("only paired", self.build(success=False).stderr)
        self.assertFalse(self.output.exists())

    def test_failed_verify_keeps_previous_package(self):
        self.output.write_bytes(b"previous")
        data = json.loads(self.batch.read_text())
        data[0]["core"][0]["gloss"] = "challenge"
        self.batch.write_text(json.dumps(data))
        result = self.build("--reverse", "A", success=False)
        self.assertIn("Spoiler detected", result.stderr)
        self.assertEqual(self.output.read_bytes(), b"previous")

    def test_reverse_colloc_prefers_match_masks_derivative_and_skips_unmatchable(self):
        from build_batch_apkg import compile_reverse_colloc
        senses = [
            {
                "collocations": [
                    {"en": "completely unrelated phrase", "zh": "无关"},
                    {"en": "seasonal migration", "zh": "季节性迁徙"},
                ]
            }
        ]
        html_out = compile_reverse_colloc(senses, "migrate")
        self.assertIn("[ _____ ]", html_out)
        self.assertNotIn("migration", html_out.lower())
        self.assertNotIn("unrelated", html_out.lower())

        senses_exact_later = [
            {
                "collocations": [
                    {"en": "seasonal migration", "zh": "季节性迁徙"},
                    {"en": "migrate south", "zh": "向南迁徙"},
                ]
            }
        ]
        html_exact = compile_reverse_colloc(senses_exact_later, "migrate")
        self.assertIn("[ _____ ] south", html_exact)
        self.assertNotIn("migration", html_exact.lower())

        senses_none = [{"collocations": [{"en": "bird travel", "zh": "鸟类出行"}]}]
        self.assertEqual(compile_reverse_colloc(senses_none, "migrate"), "")

    def test_anti_spoiler_catches_derivative_not_false_positive(self):
        # Derivative (non-inflectional) leak should be caught
        data = json.loads(self.batch.read_text())
        data[0]["core"][0]["gloss"] = "容易引起挑战或 challengeable 的"
        self.batch.write_text(json.dumps(data, ensure_ascii=False))
        result = self.build("--reverse", "A", success=False)
        self.assertIn("Spoiler detected", result.stderr)
        self.assertIn("derivative", result.stderr)

        # False positive 'several' must NOT fail for 'severe'
        severe_batch = [{
            "word": "severe",
            "ipa": "/sɪˈvɪr/",
            "level": "B2",
            "tag": "A",
            "core": [{"pos": "adj.", "gloss": "严重的；影响 several 方面", "cue": ""}],
            "senses": [{
                "pos": "adj.",
                "title": "严重的",
                "usage": "常修饰负面状况，如 <b>severe drought</b>。",
                "collocations": [{"en": "severe drought", "zh": "严重干旱"}],
                "ex_en": "A <b>severe</b> drought struck the region.",
                "ex_zh": "一场<b>严重的</b>干旱袭击了该地区。",
            }],
            "extra": {},
            "audio": "",
        }]
        self.batch.write_text(json.dumps(severe_batch, ensure_ascii=False))
        self.build("--reverse", "A", "--cloze", "A")

    def test_preview_html_and_protected_path(self):
        preview = self.work / "preview.html"
        result = self.build("--reading-plan", self.plan, "--reverse", "A", "--cloze", "A", "--preview", preview)
        self.assertIn(f"Preview written to {preview}", result.stdout)
        content = preview.read_text(encoding="utf-8")
        self.assertIn("toggleTheme", content)
        self.assertIn("toggleMobile", content)
        self.assertIn("data-kind=\"reading\"", content)
        self.assertIn("data-kind=\"output\"", content)
        self.assertIn("challenge", content)
        # Protected path collision should fail
        bad = self.build("--preview", self.output, success=False)
        self.assertIn("protected", bad.stderr)

    def test_with_tts_mock_packages_media_and_preserves_existing_audio(self):
        import build_batch_apkg
        from unittest import mock

        data = json.loads(self.batch.read_text())
        # Give item 1 a pre-existing audio tag; item 0 and 2 remain empty
        data[1]["audio"] = "[sound:existing-keep.mp3]"
        self.batch.write_text(json.dumps(data, ensure_ascii=False))

        synth_calls = []

        def fake_synth(word, out_dir, engine="auto", voice=None, cache_dir=None):
            synth_calls.append(word)
            p = Path(out_dir) / f"fake-{word.replace(' ', '-')}.mp3"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"ID3-FAKE-AUDIO")
            return p

        args = type("Args", (), {
            "output_only": False,
            "output_deck": "Word Output",
            "preview": None,
            "with_tts": "auto",
            "tts_voice": None,
            "tts_cache": None,
            "verify": True,
        })()
        with mock.patch.object(build_batch_apkg, "synthesize_word", side_effect=fake_synth):
            build_batch_apkg.build_package(args, data, {"A"}, {"A"}, str(self.output))
        self.assertEqual(sorted(synth_calls), ["challenge", "prevailing"])
        self.assertTrue(self.output.is_file())

    def test_preview_templates_match_template_db_verbatim(self):
        from build_batch_apkg import Collection, NT_ID, OUTPUT_NT_ID, TEMPLATE_DB
        from card_compiler import load_preview_templates

        templates = load_preview_templates()
        col = Collection(shutil.copyfile(TEMPLATE_DB, str(self.work / "tmpl_check.anki2")))
        try:
            for mid, name in ((NT_ID, "背單字"), (OUTPUT_NT_ID, "背單字（輸出）")):
                m = col.models.get(mid)
                spec = templates[name]
                self.assertEqual(spec["fields"], [f["name"] for f in m["flds"]])
                self.assertEqual(spec["css"], m["css"])
                expected_tmpls = {t["name"]: {"Front": t["qfmt"], "Back": t["afmt"]} for t in m["tmpls"]}
                self.assertEqual(spec["templates"], expected_tmpls)
        finally:
            col.close()

    def test_mcp_payload_fields_match_apkg_notes_exactly(self):
        from build_batch_apkg import Collection, OUTPUT_MODEL, READING_MODEL, TEMPLATE_DB, ImportAnkiPackageOptions, ImportAnkiPackageRequest

        self.build("--reading-plan", self.plan, "--reverse", "A", "--cloze", "A")
        mcp_out = self.work / "mcp_payload.json"
        res = run_script(
            "build_mcp_notes.py", "--input", self.batch, "--reading-plan", self.plan,
            "--reverse", "A", "--cloze", "A", "--output", mcp_out,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(mcp_out.read_text(encoding="utf-8"))

        mcp_by_key = {}
        for batch in payload["batches"]:
            model_name = batch["arguments"]["model_name"]
            for note in batch["arguments"]["notes"]:
                mcp_by_key[(model_name, note["fields"]["Word"])] = (note["fields"], note["tags"])

        col = Collection(shutil.copyfile(TEMPLATE_DB, str(self.work / "cmp.anki2")))
        try:
            col.import_anki_package(ImportAnkiPackageRequest(
                package_path=str(self.output), options=ImportAnkiPackageOptions(),
            ))
            apkg_by_key = {}
            for nid in col.find_notes(""):
                note = col.get_note(nid)
                nt = note.note_type()
                model_name = nt["name"]
                self.assertIn(model_name, (READING_MODEL, OUTPUT_MODEL))
                fields = {f["name"]: note[f["name"]] for f in nt["flds"]}
                apkg_by_key[(model_name, note["Word"])] = (fields, list(note.tags))
            self.assertEqual(mcp_by_key, apkg_by_key)
        finally:
            col.close()
