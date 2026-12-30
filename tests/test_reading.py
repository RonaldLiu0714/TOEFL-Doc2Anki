import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "reading"
sys.path.insert(0, str(ROOT / "scripts"))

from prepare_reading import check_reading_items, make_plan
from reading_source import read_source
from vocabulary import build_derivative_regex, build_word_regex, existing_word_senses, existing_words, forms


def words(plan):
    return [item["word"] for item in plan["selected"]]


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.raw = read_source(EXAMPLE / "article.txt")
        self.candidates = json.loads((EXAMPLE / "candidates.json").read_text())
        self.cards = json.loads((EXAMPLE / "words.json").read_text())

    def test_density_and_explicit_cap(self):
        raw = " ".join(["the"] * 995 + ["measure", "explain", "expand", "migrate", "adapt"])
        for mode, cap in (("intensive", 25), ("extensive", 10)):
            plan = make_plan(raw, mode=mode)
            self.assertEqual(plan["word_count"], 1000)
            self.assertEqual(plan["limit"], cap)
        plan = make_plan(self.raw, scope="all", candidates=self.candidates, max_words=2)
        self.assertEqual(words(plan), ["challenge", "account for"])
        with self.assertRaises(ValueError):
            make_plan(self.raw, max_words=0)

    def test_extensive_filters_rare_terms(self):
        raw = "Plagioclase and feldspar reveal an underlying pattern."
        extensive = make_plan(raw, mode="extensive", max_words=10)
        self.assertIn("underlying", words(extensive))
        self.assertNotIn("plagioclase", words(extensive))
        self.assertIn("plagioclase", words(make_plan(raw, max_words=10)))

    def test_highlights_and_phrases(self):
        self.assertEqual(words(make_plan(self.raw)), ["challenge", "account for"])
        plan = make_plan(self.raw, candidates=self.candidates)
        self.assertEqual(plan["scope"], "marked-only")
        self.assertEqual(plan["skipped"], [{"word": "prevailing", "reason": "not_marked"}])
        self.assertEqual(plan["selected"][1]["surface"], "accounted for")
        check_reading_items(self.cards[:2], plan)

    def test_auto_draft_avoids_double_counting_phrase_and_model_numbers(self):
        raw = "Researchers carried out tests using model2020 and monitored lake levels."
        result = words(make_plan(raw, max_words=20))
        self.assertIn("carry out", result)
        self.assertNotIn("carried", result)
        self.assertNotIn("model", result)

    def test_all_respects_extensive_mode_even_with_marks(self):
        raw = "They discovered ==feldspar== and gathered evidence."
        plan = make_plan(raw, scope="all", mode="extensive")
        self.assertEqual(words(plan), ["evidence"])

    def test_marked_first_stable_with_limited_supplements(self):
        plan = make_plan(self.raw, scope="marked-first", max_words=50,
                         candidates=["changes", "seasonal", "prevailing", "challenge", "account for"])
        self.assertEqual(words(plan), ["challenge", "account for", "changes", "seasonal"])
        self.assertEqual(plan["skipped"][-1]["reason"], "supplement_limit")

    def test_check_marked_occurrence_not_just_word(self):
        raw = "They conduct surveys. Metals ==conduct== electricity."
        plan = make_plan(raw)
        self.assertEqual(plan["selected"][0]["sentence"], "Metals conduct electricity.")
        with self.assertRaisesRegex(ValueError, "Missing marked"):
            make_plan(raw, candidates=[{"word": "conduct", "sentence": "They conduct surveys."}])

    def test_never_fall_back_to_all(self):
        for scope in ("marked-only", "marked-first"):
            with self.assertRaisesRegex(ValueError, "No marks"):
                make_plan("They conduct surveys.", scope=scope)
        with self.assertRaisesRegex(ValueError, "not found"):
            make_plan("Researchers conduct surveys.", marks=["duct"])
        with self.assertRaisesRegex(ValueError, "Unclosed"):
            make_plan("They ==conduct surveys.")
        with self.assertRaisesRegex(ValueError, "No readable"):
            make_plan("  1234  ")

    def test_screenshot_marks(self):
        raw = "The researchers carried out a survey."
        plan = make_plan(raw, marks=["carried out"], candidates=["carry out"])
        self.assertEqual(words(plan), ["carry out"])
        self.assertEqual(plan["selected"][0]["sentence"], raw)

    def test_html_body_and_annotations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "article.html"
            path.write_text("<head><title>Bad</title></head><nav>Buy</nav><script>run()</script>"
                            "<p>They <mark>addressed</mark> the <u>underlying</u> issue.</p>")
            plan = make_plan(read_source(path))
            self.assertEqual(words(plan), ["address", "underlying"])
            self.assertEqual(plan["selected"][0]["sentence"], "They addressed the underlying issue.")

    def test_known_and_repeats_before_limit(self):
        plan = make_plan(self.raw, candidates=["challenge", "account for", "ACCOUNT FOR", "prevailing"],
                         known={"challenge"}, scope="all", max_words=2)
        self.assertEqual(words(plan), ["account for", "prevailing"])
        self.assertEqual([row["reason"] for row in plan["skipped"]], ["existing", "duplicate"])
        self.assertEqual(words(make_plan(self.raw, known={"challenge", "account for"})), [])

    def test_unknown_word_or_wrong_quote(self):
        for proposal in ("absent", {"word": "challenge", "surface": "evidence"},
                         {"word": "challenge", "sentence": "The data challenged his view."}):
            with self.assertRaises(ValueError):
                make_plan(self.raw, candidates=[proposal], scope="all")

    def test_require_selected_source_sentence_and_bold_target(self):
        plan = make_plan(self.raw, scope="all", max_words=3, candidates=self.candidates)
        check_reading_items(self.cards, plan)
        with self.assertRaisesRegex(ValueError, "match the reading plan"):
            check_reading_items(self.cards[1:], plan)
        self.cards[1]["senses"][0]["ex_en"] = "Seasonal changes <b>accounted</b> for half."
        with self.assertRaisesRegex(ValueError, "entire target"):
            check_reading_items(self.cards, plan)
        self.cards[1]["senses"][0]["ex_en"] = "Seasonal changes <b>accounted for</b> half."
        with self.assertRaisesRegex(ValueError, "source sentence"):
            check_reading_items(self.cards, plan)
        self.candidates[1]["adapted"] = True
        adapted = make_plan(self.raw, scope="all", max_words=3, candidates=self.candidates)
        check_reading_items(self.cards, adapted)

    def test_tampered_plan_is_rechecked(self):
        plan = make_plan(self.raw)
        plan["selected"][0]["sentence"] = "He challenged the results."
        with self.assertRaisesRegex(ValueError, "occurrence"):
            check_reading_items(self.cards[:2], plan)

    def test_form_boundaries_and_inflections(self):
        for word, surface in [("address", "addressed"), ("carry out", "carried out"),
                              ("give rise to", "gave rise to"), ("account for", "accounts for"),
                              ("undergo", "undergone"), ("analysis", "analyses"),
                              ("panic", "panicked"), ("criterion", "criteria")]:
            self.assertTrue(build_word_regex(word).fullmatch(surface), (word, surface))
        self.assertFalse(build_word_regex("rate").search("irate"))
        self.assertFalse(build_word_regex("note").search("not"))

    def test_read_only_json_and_legacy_package(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            master = folder / "master.json"
            master.write_text(json.dumps([{"word": "CARRY   Out"}, " evidence "]))
            original = master.read_bytes()
            db = folder / "collection.anki2"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE notes (flds TEXT)")
            con.execute("INSERT INTO notes VALUES (?)", ("CHALLENGE\x1f/ipa/",))
            con.commit()
            con.close()
            archive = folder / "Word.apkg"
            with zipfile.ZipFile(archive, "w") as pkg:
                pkg.write(db, db.name)
            self.assertEqual(existing_words(master, archive), {"carry out", "evidence", "challenge"})
            self.assertEqual(master.read_bytes(), original)
            master.write_text('[{"invalid": true}]')
            with self.assertRaisesRegex(ValueError, "Invalid word"):
                existing_words(master)

    def test_heading_and_paragraph_boundaries(self):
        raw = "The History of Irrigation\nNew evidence challenged the prevailing view. Another sentence followed."
        plan = make_plan(raw, candidates=[{"word": "challenge", "surface": "challenged"}], scope="all")
        self.assertEqual(plan["selected"][0]["sentence"], "New evidence challenged the prevailing view.")

        raw_blank = "Short Heading\n\nSeasonal changes accounted for the loss."
        plan2 = make_plan(raw_blank, candidates=[{"word": "account for", "surface": "accounted for"}], scope="all")
        self.assertEqual(plan2["selected"][0]["sentence"], "Seasonal changes accounted for the loss.")

        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "h.html"
            p.write_text("<h1>Water Systems</h1><p>New evidence challenged old ideas.</p>")
            plan3 = make_plan(read_source(p), candidates=[{"word": "challenge", "surface": "challenged"}], scope="all")
            self.assertEqual(plan3["selected"][0]["sentence"], "New evidence challenged old ideas.")

    def test_abbreviations_do_not_split_sentences(self):
        raw = (
            "Dr. Smith argued that U.S. researchers observed new trends, e.g., earlier thaw. "
            "See Fig. 2 and Brown et al. for details, i.e., seasonal shifts."
        )
        plan = make_plan(
            raw,
            candidates=[
                {"word": "observe", "surface": "observed"},
                {"word": "shift", "surface": "shifts"},
            ],
            scope="all",
            max_words=10,
        )
        self.assertEqual(
            plan["selected"][0]["sentence"],
            "Dr. Smith argued that U.S. researchers observed new trends, e.g., earlier thaw.",
        )
        self.assertEqual(
            plan["selected"][1]["sentence"],
            "See Fig. 2 and Brown et al. for details, i.e., seasonal shifts.",
        )

    def test_cross_line_dehyphenation(self):
        raw = "Modern cities face severe envi-\nronmental pressures in coastal regions."
        plan = make_plan(raw, candidates=[{"word": "environmental"}], scope="all")
        self.assertEqual(
            plan["selected"][0]["sentence"],
            "Modern cities face severe environmental pressures in coastal regions.",
        )

    def test_flexible_phrases_and_closed_irregulars(self):
        self.assertNotIn("bed", forms("be"))
        self.assertNotIn("best", forms("be"))
        self.assertIn("been", forms("be"))

        for word, surface in [
            ("breed", "bred"),
            ("thrive", "throve"),
            ("withhold", "withheld"),
            ("stimulus", "stimuli"),
            ("stratum", "strata"),
            ("datum", "data"),
            ("play a role in", "plays a crucial role in"),
            ("play a role in", "played an important role in"),
            ("take into account", "took these factors into account"),
            ("be associated with", "is closely associated with"),
            ("carry out", "carried it out"),
        ]:
            self.assertTrue(build_word_regex(word).fullmatch(surface), (word, surface))

    def test_polysemy_known_senses_in_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            master = Path(folder) / "master.json"
            master.write_text(json.dumps([
                {
                    "word": "challenge",
                    "core": [{"pos": "n.", "gloss": "挑战；难题"}],
                }
            ]))
            senses = existing_word_senses(master)
            plan = make_plan(
                self.raw,
                candidates=self.candidates,
                known={"challenge"},
                known_senses=senses,
                scope="all",
            )
            skipped_ch = next(e for e in plan["skipped"] if e["word"] == "challenge")
            self.assertEqual(skipped_ch["reason"], "existing")
            self.assertEqual(skipped_ch["known_senses"], ["n. 挑战；难题"])
            self.assertEqual(skipped_ch["surface"], "challenged")
            self.assertIn("challenged the prevailing view", skipped_ch["sentence"])

    def test_derivative_regex_catches_family_and_avoids_false_positive(self):
        self.assertTrue(build_derivative_regex("migrate").fullmatch("migration"))
        self.assertTrue(build_derivative_regex("derive").fullmatch("derivative"))
        self.assertTrue(build_derivative_regex("disperse").fullmatch("dispersal"))
        self.assertTrue(build_derivative_regex("prevailing").fullmatch("prevail"))
        self.assertTrue(build_derivative_regex("severe").fullmatch("severity"))
        self.assertFalse(build_derivative_regex("severe").search("several winters"))
        self.assertIsNone(build_derivative_regex("account for"))
        self.assertIsNone(build_derivative_regex("roll"))
