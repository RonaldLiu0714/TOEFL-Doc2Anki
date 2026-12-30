"""Unit tests for sync_master.py, anki_sync.py, prepare_reading MCP inputs, and build_mcp_notes.py."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
EXAMPLE = ROOT / "examples" / "reading"
sys.path.insert(0, str(SCRIPTS))


def run_py(script, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *map(str, args)],
        capture_output=True,
        text=True,
    )


class SyncMasterTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work = Path(td.name)
        self.master = self.work / "vocab_master.json"
        self.batch = self.work / "batch_04.json"
        self.master.write_text(json.dumps([
            {"word": "assert", "tag": "A", "level": "C1", "audio": "[sound:a.mp3]"},
            {"word": "entry", "tag": "B", "level": "B1", "audio": ""},
        ], ensure_ascii=False))
        self.batch.write_text(json.dumps([
            {"word": "ASSERT", "tag": "A", "level": "C1", "audio": ""},
            {"word": "migrate", "tag": "A", "level": "B2", "audio": ""},
            {"word": "basalt", "tag": "C", "level": "C2", "audio": ""},
        ], ensure_ascii=False))

    def test_merge_dry_run_and_apply(self):
        dry = run_py(
            "sync_master.py", "merge",
            "--master", self.master, "--batch", self.batch,
            "--source", "tpo54-p2", "--output-tags", "A", "--dry-run",
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("added=2, skipped=1", dry.stdout)
        self.assertEqual(len(json.loads(self.master.read_text())), 2)

        res = run_py(
            "sync_master.py", "merge",
            "--master", self.master, "--batch", self.batch,
            "--source", "tpo54-p2", "--output-tags", "A",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(self.master.read_text())
        self.assertEqual(len(data), 4)
        mig = next(x for x in data if x["word"] == "migrate")
        bas = next(x for x in data if x["word"] == "basalt")
        self.assertEqual(mig["batch"], "batch_04")
        self.assertEqual(mig["source"], "tpo54-p2")
        self.assertTrue(mig["has_output"])
        self.assertFalse(bas["has_output"])

    def test_status_export_missing_and_mark_output(self):
        missing = self.work / "missing.json"
        res = run_py(
            "sync_master.py", "status",
            "--master", self.master, "--need-output", "A",
            "--export-missing", missing,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Missing output for ['A']: 1", res.stdout)
        exported = json.loads(missing.read_text())
        self.assertEqual([e["word"] for e in exported], ["assert"])

        mark = run_py(
            "sync_master.py", "mark-output",
            "--master", self.master, "--from-json", missing,
        )
        self.assertEqual(mark.returncode, 0, mark.stderr)
        self.assertIn("marked 1 word(s)", mark.stdout)
        data = json.loads(self.master.read_text())
        self.assertTrue(data[0]["has_output"])


class AnkiSyncMockTests(unittest.TestCase):
    def setUp(self):
        self.updates = []
        self.notes = {
            1: {
                "noteId": 1,
                "tags": ["A"],
                "fields": {
                    "Word": {"value": "assert", "order": 0},
                    "Audio": {"value": "[sound:assert.mp3]", "order": 6},
                },
            },
            2: {
                "noteId": 2,
                "tags": ["B", "leech"],
                "fields": {
                    "Word": {"value": "migrate", "order": 0},
                    "Audio": {"value": "[sound:migrate.mp3]", "order": 6},
                },
            },
            3: {
                "noteId": 3,
                "tags": ["A"],
                "fields": {
                    "Word": {"value": "assert", "order": 0},
                    "Audio": {"value": "", "order": 10},
                },
            },
        }
        self.cards = {
            11: {"cardId": 11, "note": 1, "lapses": 1, "reps": 10, "factor": 2500},
            12: {"cardId": 12, "note": 2, "lapses": 4, "reps": 12, "factor": 1800},
            13: {"cardId": 13, "note": 3, "lapses": 0, "reps": 2, "factor": 2500},
        }
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                action = req["action"]
                params = req.get("params") or {}
                result = None
                if action == "version":
                    result = 6
                elif action == "findNotes":
                    q = params.get("query", "")
                    result = [3] if "Word Output" in q else [1, 2]
                elif action == "findCards":
                    q = params.get("query", "")
                    result = [13] if "Word Output" in q else [11, 12]
                elif action == "notesInfo":
                    result = [outer.notes[nid] for nid in params["notes"]]
                elif action == "cardsInfo":
                    result = [outer.cards[cid] for cid in params["cards"]]
                elif action == "updateNoteFields":
                    outer.updates.append(params["note"])
                    result = None
                payload = json.dumps({"result": result, "error": None}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work = Path(td.name)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def test_ping_export_and_audio_sync(self):
        ping = run_py("anki_sync.py", "--url", self.url, "ping")
        self.assertEqual(ping.returncode, 0, ping.stderr)
        self.assertIn("AnkiConnect v6", ping.stdout)
        self.assertIn("Word: 2 notes, 2 cards", ping.stdout)

        known_path = self.work / "known.json"
        ex = run_py("anki_sync.py", "--url", self.url, "export-known", "--output", known_path)
        self.assertEqual(ex.returncode, 0, ex.stderr)
        self.assertEqual(json.loads(known_path.read_text()), ["assert", "migrate"])

        leech_path = self.work / "leeches.json"
        le = run_py(
            "anki_sync.py", "--url", self.url, "export-leeches",
            "--min-lapses", "3", "--tag", "B", "--output", leech_path,
        )
        self.assertEqual(le.returncode, 0, le.stderr)
        leeches = json.loads(leech_path.read_text())
        self.assertEqual(len(leeches), 1)
        self.assertEqual(leeches[0]["word"], "migrate")
        self.assertFalse(leeches[0]["has_output"])

        local_json = self.work / "words.json"
        local_json.write_text(json.dumps([
            {"word": "assert", "audio": ""},
            {"word": "migrate", "audio": "[sound:keep.mp3]"},
        ]))

        dry = run_py(
            "anki_sync.py", "--url", self.url, "sync-audio",
            "--to-json", local_json, "--to-output-deck",
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("DRY-RUN", dry.stdout)
        self.assertEqual(self.updates, [])
        self.assertEqual(json.loads(local_json.read_text())[0]["audio"], "")

        app = run_py(
            "anki_sync.py", "--url", self.url, "sync-audio",
            "--to-json", local_json, "--to-output-deck", "--apply",
        )
        self.assertEqual(app.returncode, 0, app.stderr)
        self.assertIn("APPLIED", app.stdout)
        data = json.loads(local_json.read_text())
        self.assertEqual(data[0]["audio"], "[sound:assert.mp3]")
        self.assertEqual(data[1]["audio"], "[sound:keep.mp3]")
        self.assertEqual(self.updates, [{"id": 3, "fields": {"Audio": "[sound:assert.mp3]"}}])


class McpNotesTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work = Path(td.name)
        self.batch = self.work / "words.json"
        self.output = self.work / "mcp_payload.json"
        self.plan = self.work / "plan.json"
        shutil.copyfile(EXAMPLE / "words.json", self.batch)
        res = run_py(
            "prepare_reading.py", EXAMPLE / "article.txt", "--scope", "marked-first",
            "--candidates", EXAMPLE / "candidates.json", "--output", self.plan,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_reading_output_modes_and_live_output_dedup(self):
        r1 = run_py("build_mcp_notes.py", "--input", self.batch, "--reading-plan", self.plan, "--output", self.output)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        p1 = json.loads(self.output.read_text())
        self.assertEqual(p1["mode"], "add_notes")
        self.assertEqual(p1["summary"]["reading_notes"], 3)
        self.assertEqual(p1["summary"]["output_notes"], 0)
        self.assertEqual(len(p1["batches"]), 1)
        self.assertFalse(p1["batches"][0]["arguments"]["allow_duplicate"])

        live_word = self.work / "live_word.json"
        live_word.write_text(json.dumps({
            "noteLabels": [{"noteId": 101, "firstField": "prevailing"}],
        }))
        live_out = self.work / "live_output.json"
        live_out.write_text(json.dumps({
            "noteLabels": [{"noteId": 201, "firstField": "Challenge"}],
        }))
        pv = self.work / "preview.html"
        r2 = run_py(
            "build_mcp_notes.py", "--input", self.batch,
            "--existing-json", live_word,
            "--live-output-json", live_out,
            "--reverse", "A", "--cloze", "A",
            "--preview", pv,
            "--output", self.output,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        p2 = json.loads(self.output.read_text())
        self.assertEqual(p2["summary"]["reading_notes"], 2)
        self.assertEqual(p2["summary"]["skipped_reading"], ["prevailing"])
        self.assertEqual(p2["summary"]["output_notes"], 1)
        self.assertEqual(p2["summary"]["output_cards"], 2)
        self.assertEqual(p2["summary"]["skipped_output"], ["challenge"])
        self.assertEqual(p2["summary"]["output_words"], ["account for"])
        self.assertTrue(pv.is_file())
        pv_html = pv.read_text(encoding="utf-8")
        self.assertIn("toggleTheme", pv_html)
        self.assertIn("toggleMobile", pv_html)
        self.assertIn('data-kind="reading"', pv_html)
        self.assertIn('data-kind="output"', pv_html)

        # Output-only mode with live_word already containing all words still emits output cards via --live-output-json
        live_all_word = self.work / "live_all_word.json"
        live_all_word.write_text(json.dumps({
            "notes": [
                {"noteId": 1, "fields": {"Word": {"value": "challenge", "order": 0}}},
                {"noteId": 2, "fields": {"Word": {"value": "account for", "order": 0}}},
                {"noteId": 3, "fields": {"Word": {"value": "prevailing", "order": 0}}},
            ]
        }))
        r3 = run_py(
            "build_mcp_notes.py", "--input", self.batch,
            "--existing-json", live_all_word,
            "--live-output-json", live_out,
            "--reverse", "A", "--cloze", "A", "--output-only",
            "--output", self.output,
        )
        self.assertEqual(r3.returncode, 0, r3.stderr)
        p3 = json.loads(self.output.read_text())
        self.assertEqual(p3["summary"]["reading_notes"], 0)
        self.assertEqual(p3["summary"]["output_notes"], 1)
        self.assertEqual(p3["summary"]["output_words"], ["account for"])

    def test_deck_whitelist_guardrail(self):
        bad = run_py(
            "build_mcp_notes.py", "--input", self.batch,
            "--deck", "JLPT N1-N5", "--output", self.output,
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("non-whitelisted", bad.stderr)
        self.assertFalse(self.output.exists())

        bad_out = run_py(
            "build_mcp_notes.py", "--input", self.batch,
            "--reverse", "A", "--output-deck", "Custom Out", "--output", self.output,
        )
        self.assertNotEqual(bad_out.returncode, 0)
        self.assertIn("non-whitelisted", bad_out.stderr)

        ok = run_py(
            "build_mcp_notes.py", "--input", self.batch,
            "--deck", "Custom Word", "--reverse", "A", "--output-deck", "Custom Out",
            "--allow-custom-deck", "--output", self.output,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        payload = json.loads(self.output.read_text())
        self.assertEqual(payload["batches"][0]["arguments"]["deck_name"], "Custom Word")
        self.assertEqual(payload["batches"][1]["arguments"]["deck_name"], "Custom Out")

    def test_anti_spoiler_html_plan_checks_and_atomic_preserve(self):
        self.output.write_text("KEEP_PREVIOUS", encoding="utf-8")
        data = json.loads(self.batch.read_text(encoding="utf-8"))
        # Exact spoiler
        data[0]["core"][0]["gloss"] = "challenge"
        self.batch.write_text(json.dumps(data, ensure_ascii=False))
        bad_exact = run_py("build_mcp_notes.py", "--input", self.batch, "--reverse", "A", "--output", self.output)
        self.assertNotEqual(bad_exact.returncode, 0)
        self.assertIn("Spoiler detected", bad_exact.stderr)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "KEEP_PREVIOUS")

        # Derivative spoiler
        data[0]["core"][0]["gloss"] = "容易引起 challengeable 的"
        self.batch.write_text(json.dumps(data, ensure_ascii=False))
        bad_deriv = run_py("build_mcp_notes.py", "--input", self.batch, "--reverse", "A", "--output", self.output)
        self.assertNotEqual(bad_deriv.returncode, 0)
        self.assertIn("derivative", bad_deriv.stderr)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "KEEP_PREVIOUS")

        # Bad reading plan example
        shutil.copyfile(EXAMPLE / "words.json", self.batch)
        data = json.loads(self.batch.read_text(encoding="utf-8"))
        data[0]["senses"][0]["ex_en"] = "They <b>challenged</b> his authority."
        self.batch.write_text(json.dumps(data, ensure_ascii=False))
        bad_plan = run_py(
            "build_mcp_notes.py", "--input", self.batch, "--reading-plan", self.plan, "--output", self.output,
        )
        self.assertNotEqual(bad_plan.returncode, 0)
        self.assertIn("source sentence", bad_plan.stderr)

        # Unsafe HTML
        data[0]["senses"][0]["pos"] = "<script>alert(1)</script>"
        self.batch.write_text(json.dumps(data, ensure_ascii=False))
        bad_html = run_py("build_mcp_notes.py", "--input", self.batch, "--output", self.output)
        self.assertNotEqual(bad_html.returncode, 0)
        self.assertIn("only paired", bad_html.stderr)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "KEEP_PREVIOUS")

    def test_update_note_id_polysemy_mode(self):
        one = self.work / "one.json"
        data = json.loads(self.batch.read_text(encoding="utf-8"))
        entry = data[0]
        entry["audio"] = ""
        one.write_text(json.dumps([entry], ensure_ascii=False))

        res = run_py(
            "build_mcp_notes.py", "--input", one,
            "--update-note-id", "12345",
            "--output-note-id", "67890",
            "--reverse", "A", "--cloze", "A",
            "--output", self.output,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(self.output.read_text())
        self.assertEqual(payload["mode"], "update_note_fields")
        self.assertEqual(len(payload["updates"]), 2)
        for upd in payload["updates"]:
            fields = upd["arguments"]["fields"]
            self.assertNotIn("Word", fields)
            self.assertNotIn("Audio", fields)
        self.assertEqual(payload["updates"][0]["arguments"]["id"], 12345)
        self.assertEqual(payload["updates"][1]["arguments"]["id"], 67890)

        # Explicit audio is preserved in update payload
        entry["audio"] = "[sound:hypertts-keep.mp3]"
        one.write_text(json.dumps([entry], ensure_ascii=False))
        res2 = run_py(
            "build_mcp_notes.py", "--input", one,
            "--update-note-id", "12345",
            "--output", self.output,
        )
        self.assertEqual(res2.returncode, 0, res2.stderr)
        p2 = json.loads(self.output.read_text())
        self.assertEqual(p2["updates"][0]["arguments"]["fields"]["Audio"], "[sound:hypertts-keep.mp3]")

        # Rejects multi-word input in update mode
        bad_multi = run_py(
            "build_mcp_notes.py", "--input", self.batch,
            "--update-note-id", "12345", "--output", self.output,
        )
        self.assertNotEqual(bad_multi.returncode, 0)
        self.assertIn("exactly 1 word", bad_multi.stderr)

    def test_prepare_reading_repeatable_existing_json_preserves_known_senses(self):
        master = self.work / "master.json"
        master.write_text(json.dumps([
            {
                "word": "challenge",
                "core": [{"pos": "n.", "gloss": "挑战；难题"}],
            }
        ], ensure_ascii=False))
        live_dump = self.work / "live_word.json"
        live_dump.write_text(json.dumps({
            "noteLabels": [{"noteId": 999, "firstField": "prevailing"}],
        }))
        out_plan = self.work / "combo_plan.json"
        res = run_py(
            "prepare_reading.py", EXAMPLE / "article.txt",
            "--mode", "intensive", "--scope", "marked-first",
            "--candidates", EXAMPLE / "candidates.json",
            "--existing-json", master,
            "--existing-json", live_dump,
            "--output", out_plan,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        plan = json.loads(out_plan.read_text(encoding="utf-8"))
        self.assertEqual([e["word"] for e in plan["selected"]], ["account for"])
        skipped_by_word = {e["word"]: e for e in plan["skipped"]}
        self.assertEqual(skipped_by_word["challenge"]["known_senses"], ["n. 挑战；难题"])
        self.assertEqual(skipped_by_word["prevailing"]["reason"], "existing")


class ReconcileMcpTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work = Path(td.name)
        self.master = self.work / "vocab_master.json"
        self.master.write_text(json.dumps([
            {"word": "assert", "tag": "A", "level": "C1", "audio": "[sound:keep.mp3]", "has_output": False},
            {"word": "migrate", "tag": "A", "level": "B2", "audio": "", "has_output": False},
            {"word": "orphan_master", "tag": "B", "level": "B2", "audio": "", "has_output": True},
        ], ensure_ascii=False))

    def test_reconcile_mcp_dry_run_and_apply(self):
        w1 = self.work / "w1.json"
        w1.write_text(json.dumps({
            "notes": [
                {"noteId": 10, "fields": {"Word": {"value": "assert", "order": 0}, "Audio": {"value": "[sound:new.mp3]", "order": 6}}},
            ]
        }))
        w2 = self.work / "w2.json"
        w2.write_text(json.dumps({
            "notes": [
                {"noteId": 20, "fields": {"Word": {"value": "migrate", "order": 0}, "Audio": {"value": "[sound:mig.mp3]", "order": 6}}},
                {"noteId": 30, "fields": {"Word": {"value": "extra_anki", "order": 0}, "Audio": {"value": "", "order": 6}}},
            ]
        }))
        out_dump = self.work / "out.json"
        out_dump.write_text(json.dumps({
            "noteLabels": [
                {"noteId": 200, "firstField": "migrate"},
                {"noteId": 201, "firstField": "extra_out"},
            ]
        }))

        dry = run_py(
            "sync_master.py", "reconcile-mcp",
            "--master", self.master,
            "--word-notes", w1, "--word-notes", w2,
            "--output-notes", out_dump,
            "--dry-run",
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("DRY-RUN", dry.stdout)
        self.assertIn("audio_filled=1", dry.stdout)
        self.assertIn("in_anki_only=1", dry.stdout)
        self.assertIn("in_master_only=1", dry.stdout)
        self.assertIn("marked_true=1", dry.stdout)
        self.assertIn("cleared_false=1", dry.stdout)
        self.assertIn("output_in_anki_only=1", dry.stdout)
        # Dry-run leaves file untouched
        before = json.loads(self.master.read_text())
        self.assertEqual(before[1]["audio"], "")

        app = run_py(
            "sync_master.py", "reconcile-mcp",
            "--master", self.master,
            "--word-notes", w1, "--word-notes", w2,
            "--output-notes", out_dump,
        )
        self.assertEqual(app.returncode, 0, app.stderr)
        self.assertIn("RECONCILED", app.stdout)
        after = json.loads(self.master.read_text())
        self.assertEqual(after[0]["nid"], 10)
        self.assertEqual(after[0]["audio"], "[sound:keep.mp3]")
        self.assertFalse(after[0]["has_output"])
        self.assertEqual(after[1]["nid"], 20)
        self.assertEqual(after[1]["audio"], "[sound:mig.mp3]")
        self.assertEqual(after[1]["has_output"], True)
        self.assertFalse(after[2]["has_output"])
        self.assertEqual(len(after), 3)


class TtsPresetTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.work = Path(td.name)

    def test_presets_and_profile_aware_filenames(self):
        import tts_audio

        self.assertIn("ava-vocab", tts_audio.TTS_PRESETS)
        self.assertIn("ava-slow", tts_audio.TTS_PRESETS)
        self.assertEqual(tts_audio.TTS_PRESETS["ava-vocab"]["rate"], 150)
        self.assertEqual(tts_audio.TTS_PRESETS["ava-vocab"]["phrase_rate"], 145)
        self.assertEqual(tts_audio.TTS_PRESETS["ava-vocab"]["lead_in_ms"], 60)
        self.assertEqual(tts_audio.TTS_PRESETS["ava-vocab"]["mp3_qscale"], 2)
        self.assertEqual(tts_audio.TTS_PRESETS["ava-slow"]["rate"], 135)
        self.assertEqual(tts_audio.TTS_PRESETS["ava-slow"]["phrase_rate"], 130)

        base = tts_audio.audio_filename("formidable")
        p1 = tts_audio.audio_filename("formidable", profile_key="macos:Samantha:180:q4:pad0")
        p2 = tts_audio.audio_filename("formidable", profile_key="macos:Ava (Premium):150:q2:pad60")
        self.assertNotEqual(p1, p2)
        self.assertNotEqual(base, p2)
        self.assertEqual(base, tts_audio.audio_filename("  Formidable  "))

    def test_resolve_macos_voice_preference_fallback_and_strict(self):
        from unittest import mock
        import tts_audio

        with mock.patch.object(tts_audio, "list_macos_voices", return_value=["Samantha", "Ava (Premium)"]):
            self.assertEqual(tts_audio.resolve_macos_voice(None), "Ava (Premium)")
            self.assertEqual(tts_audio.resolve_macos_voice("Ava (Premium)", strict=False), "Ava (Premium)")
        with mock.patch.object(tts_audio, "list_macos_voices", return_value=["Samantha", "Zoe (Enhanced)"]):
            self.assertEqual(tts_audio.resolve_macos_voice("Ava (Premium)", strict=False), "Zoe (Enhanced)")
            with self.assertRaises(RuntimeError):
                tts_audio.resolve_macos_voice("Missing Voice", strict=True)

    def test_validate_audio_file_rejects_empty_and_226_byte_mp3(self):
        import tts_audio

        zero = self.work / "zero.mp3"
        zero.write_bytes(b"")
        with self.assertRaises(RuntimeError):
            tts_audio.validate_audio_file(zero, engine="macos")
        self.assertFalse(zero.exists())

        tiny = self.work / "tiny.mp3"
        tiny.write_bytes(b"ID3" + b"\x00" * 223)
        with self.assertRaises(RuntimeError) as ctx:
            tts_audio.validate_audio_file(tiny, engine="macos")
        self.assertIn("sandbox", str(ctx.exception))
        self.assertFalse(tiny.exists())

    def test_run_edge_formats_negative_rate_with_equals(self):
        from unittest import mock
        import tts_audio

        captured = []

        def fake_run(cmd, capture_output=True, text=True):
            captured.append(cmd)
            return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

        with mock.patch("tts_audio.shutil.which", return_value="/usr/local/bin/edge-tts"), \
             mock.patch("tts_audio.subprocess.run", side_effect=fake_run):
            tts_audio._run_edge("formidable", self.work / "out.mp3", "en-US-AriaNeural", rate="-12%")
        self.assertIn("--rate=-12%", captured[0])

    def test_build_mcp_notes_with_tts_preset_shared_audio_and_no_orphans(self):
        from unittest import mock
        import build_mcp_notes

        batch = self.work / "words.json"
        data = json.loads((EXAMPLE / "words.json").read_text(encoding="utf-8"))
        # Keep existing audio on item 1 ("account for")
        data[1]["audio"] = "[sound:existing-hypertts.mp3]"
        batch.write_text(json.dumps(data, ensure_ascii=False))
        out_json = self.work / "mcp_payload.json"
        media_dir = self.work / "media"
        calls = []

        def fake_synth(word, out_dir, engine="auto", voice=None, cache_dir=None, rate=None, preset=None):
            calls.append((word, engine, preset, rate))
            p = Path(out_dir) / f"ava-{word.replace(' ', '-')}.mp3"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"FAKE-HQ-MP3" * 200)
            return p

        argv = [
            "build_mcp_notes.py",
            "--input", str(batch),
            "--output", str(out_json),
            "--media-dir", str(media_dir),
            "--reverse", "A", "--cloze", "A",
            "--tts-preset", "ava-vocab",
        ]
        with mock.patch.object(build_mcp_notes, "synthesize_word", side_effect=fake_synth), \
             mock.patch.object(sys, "argv", argv):
            build_mcp_notes.main()

        self.assertEqual(sorted(c[0] for c in calls), ["challenge", "prevailing"])
        self.assertTrue(all(c[1] == "macos" and c[2] == "ava-vocab" for c in calls))
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(payload["summary"]["tts_audio"], 2)
        self.assertEqual(len(payload["media_uploads"]), 2)
        for up in payload["media_uploads"]:
            self.assertEqual(up["tool"], "store_media_file")
            self.assertTrue(Path(up["arguments"]["path"]).is_file())

        read_notes = {n["fields"]["Word"]: n["fields"]["Audio"] for n in payload["batches"][0]["arguments"]["notes"]}
        out_notes = {n["fields"]["Word"]: n["fields"]["Audio"] for n in payload["batches"][1]["arguments"]["notes"]}
        self.assertEqual(read_notes["challenge"], "[sound:ava-challenge.mp3]")
        self.assertEqual(out_notes["challenge"], "[sound:ava-challenge.mp3]")
        self.assertEqual(read_notes["account for"], "[sound:existing-hypertts.mp3]")
        self.assertEqual(out_notes["account for"], "[sound:existing-hypertts.mp3]")
        self.assertEqual(read_notes["prevailing"], "[sound:ava-prevailing.mp3]")

        # Failed anti-spoiler check must not synthesize audio or create orphan media files
        bad_media = self.work / "bad_media"
        bad_out = self.work / "bad_payload.json"
        data[0]["core"][0]["gloss"] = "challenge"
        batch.write_text(json.dumps(data, ensure_ascii=False))
        calls.clear()
        bad_argv = [
            "build_mcp_notes.py",
            "--input", str(batch),
            "--output", str(bad_out),
            "--media-dir", str(bad_media),
            "--reverse", "A",
            "--tts-preset", "ava-vocab",
        ]
        with mock.patch.object(build_mcp_notes, "synthesize_word", side_effect=fake_synth), \
             mock.patch.object(sys, "argv", bad_argv), \
             self.assertRaises(SystemExit):
            build_mcp_notes.main()
        self.assertEqual(calls, [])
        self.assertFalse(bad_media.exists())
        self.assertFalse(bad_out.exists())
