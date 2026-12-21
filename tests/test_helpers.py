"""Unit tests for the small request helpers in app/server.py (card t330).

Covers where_ok (per "where" mode), lang_ok (any/other/en/hi/indian), num (bad, nan and inf input),
arg (strip and defaults) and snap_put/snap_get (tokens, SNAP_KEEP overflow drops the oldest).
Stdlib unittest only, no network, no server.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import math
import os
import sys
import tempfile
import unittest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(prefix="movies-helpers-test-"), "movies.db"))

import server  # noqa: E402


def c(lib=None, mine=()):
    """Stand-in card: only the keys where_ok reads."""
    return {"lib": lib, "mine": list(mine)}


class WhereOk(unittest.TestCase):
    def test_library(self):
        self.assertTrue(server.where_ok(c("library"), "library"))
        self.assertFalse(server.where_ok(c("requested"), "library"))
        self.assertFalse(server.where_ok(c(None, ["netflix"]), "library"))

    def test_services(self):
        self.assertTrue(server.where_ok(c(None, ["netflix"]), "services"))
        self.assertFalse(server.where_ok(c("library"), "services"))
        self.assertFalse(server.where_ok(c(None), "services"))

    def test_now(self):
        self.assertTrue(server.where_ok(c("library"), "now"))
        self.assertTrue(server.where_ok(c(None, ["prime"]), "now"))
        self.assertFalse(server.where_ok(c("requested"), "now"))
        self.assertFalse(server.where_ok(c(None), "now"))

    def test_any_and_unknown_modes_pass_everything(self):
        for where in ("any", "", "bogus"):
            with self.subTest(where=where):
                self.assertTrue(server.where_ok(c(None), where))
                self.assertTrue(server.where_ok(c("library", ["netflix"]), where))


class LangOk(unittest.TestCase):
    def test_any(self):
        for choice in ("", "any"):
            for lang in ("en", "fr", "", None):
                with self.subTest(choice=choice, lang=lang):
                    self.assertTrue(server.lang_ok(lang, choice))

    def test_other(self):
        self.assertTrue(server.lang_ok("fr", "other"))
        self.assertTrue(server.lang_ok("hi", "other"))
        self.assertFalse(server.lang_ok("en", "other"))
        self.assertFalse(server.lang_ok("", "other"))
        self.assertFalse(server.lang_ok(None, "other"))

    def test_en(self):
        self.assertTrue(server.lang_ok("en", "en"))
        self.assertFalse(server.lang_ok("fr", "en"))
        self.assertFalse(server.lang_ok(None, "en"))

    def test_indian_group(self):
        for lang in server.LANGS["indian"]:
            with self.subTest(lang=lang):
                self.assertTrue(server.lang_ok(lang, "indian"))
        self.assertFalse(server.lang_ok("en", "indian"))

    def test_unlisted_code_matches_itself(self):
        self.assertTrue(server.lang_ok("ko", "ko"))
        self.assertFalse(server.lang_ok("ja", "ko"))


class Num(unittest.TestCase):
    def test_good_values(self):
        self.assertEqual(server.num({"min": ["7.5"]}, "min", 7.0), 7.5)
        self.assertEqual(server.num({"offset": ["30"]}, "offset", 0, int), 30)

    def test_missing_key_gives_default(self):
        self.assertEqual(server.num({}, "min", 7.0), 7.0)
        self.assertEqual(server.num({}, "limit", 30, int), 30)

    def test_bad_input_gives_default(self):
        for raw in ("abc", "", "1.5.2", "7,5"):
            with self.subTest(raw=raw):
                self.assertEqual(server.num({"min": [raw]}, "min", 7.0), 7.0)
        for raw in ("abc", "", "2.5", "1e3"):
            with self.subTest(raw=raw, cast="int"):
                self.assertEqual(server.num({"limit": [raw]}, "limit", 30, int), 30)

    def test_none_value_gives_default(self):
        self.assertEqual(server.num({"min": [None]}, "min", 7.0), 7.0)

    def test_nan_inf_with_int_cast_give_default(self):
        for raw in ("nan", "inf", "-inf", "Infinity"):
            with self.subTest(raw=raw):
                self.assertEqual(server.num({"offset": [raw]}, "offset", 0, int), 0)

    def test_nan_inf_with_float_cast_pass_through(self):
        # Current behaviour: float() accepts these, so num returns them unchanged (no finite check).
        self.assertTrue(math.isnan(server.num({"min": ["nan"]}, "min", 7.0)))
        self.assertEqual(server.num({"min": ["inf"]}, "min", 7.0), math.inf)
        self.assertEqual(server.num({"min": ["-inf"]}, "min", 7.0), -math.inf)


class Arg(unittest.TestCase):
    def test_strips_whitespace(self):
        self.assertEqual(server.arg({"genre": ["  Drama \n"]}, "genre"), "Drama")

    def test_missing_gives_default(self):
        self.assertEqual(server.arg({}, "genre"), "")
        self.assertEqual(server.arg({}, "where", "any"), "any")

    def test_empty_gives_default(self):
        self.assertEqual(server.arg({"where": [""]}, "where", "any"), "any")
        self.assertEqual(server.arg({"where": [None]}, "where", "any"), "any")

    def test_first_value_wins(self):
        self.assertEqual(server.arg({"lang": ["hi", "en"]}, "lang"), "hi")


class Snaps(unittest.TestCase):
    def setUp(self):
        self._old = list(server.snaps.items())
        server.snaps.clear()

    def tearDown(self):
        server.snaps.clear()
        server.snaps.update(self._old)

    def test_put_then_get(self):
        token = server.snap_put("picks", [1, 2, 3])
        self.assertRegex(token, r"^[0-9a-f]{16}$")
        self.assertEqual(server.snap_get("picks", token), [1, 2, 3])

    def test_unknown_and_empty_token(self):
        self.assertIsNone(server.snap_get("picks", "deadbeefdeadbeef"))
        self.assertIsNone(server.snap_get("picks", ""))
        self.assertIsNone(server.snap_get("picks", None))

    def test_token_of_another_list_is_not_used(self):
        token = server.snap_put("picks", [("tt0000001", {})])
        self.assertIsNone(server.snap_get("explore", token))

    def test_tokens_are_unique(self):
        tokens = {server.snap_put("picks", [i]) for i in range(10)}
        self.assertEqual(len(tokens), 10)

    def test_overflow_drops_oldest(self):
        keep = server.SNAP_KEEP
        tokens = [server.snap_put("picks", [i]) for i in range(keep + 3)]
        self.assertEqual(len(server.snaps), keep)
        for t in tokens[:3]:
            with self.subTest(dropped=t):
                self.assertIsNone(server.snap_get("picks", t))
        for i, t in enumerate(tokens[3:], start=3):
            with self.subTest(kept=t):
                self.assertEqual(server.snap_get("picks", t), [i])


if __name__ == "__main__":
    unittest.main()
