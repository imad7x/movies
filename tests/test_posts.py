"""Unit tests for the input checks of post_mark, post_settings and post_request in app/server.py (card t341).

Covers bad ids, bad values, unknown keys (ignored) and the happy path of each.
Temp state dir, no network: catalog.seerr, fill, tmdb_recs, sync_library and server.prefetch_recs are stubbed.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import os
import shutil
import sys
import tempfile
import time
import unittest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
_TMP = tempfile.mkdtemp(prefix="movies-posts-test-")
os.environ.setdefault("STATE_DIR", _TMP)
os.environ.setdefault("DB_PATH", os.path.join(_TMP, "movies.db"))

import catalog  # noqa: E402
import recommend  # noqa: E402
import server  # noqa: E402

FILLED = "tt0000001"     # in the catalogue, filled, has a TMDb id
UNFILLED = "tt0000002"   # in the catalogue, not filled yet
NO_TMDB = "tt0000003"    # in the catalogue, not found on TMDb
MISSING = "tt9999999"    # valid id, not in the catalogue
BAD_IDS = ("", "abc", "tt123", "tt12345678901", "nm0000001", "tt0000001 ", None, 12345)


def _no_network(*a, **k):
    raise AssertionError("network call in a unit test")


class PostsBase(unittest.TestCase):
    STUBS = ("seerr", "fill", "tmdb_recs", "sync_library")

    @classmethod
    def setUpClass(cls):
        cls._saved_cat = {n: getattr(catalog, n) for n in cls.STUBS + ("DB_PATH",)}
        cls._saved_prefetch = server.prefetch_recs
        cls._saved_services = list(server._services)
        cls._close()
        catalog.DB_PATH = os.path.join(_TMP, "posts.db")
        for n in cls.STUBS:
            setattr(catalog, n, _no_network)
        catalog.init()

    @classmethod
    def tearDownClass(cls):
        cls._close()
        for n, v in cls._saved_cat.items():
            setattr(catalog, n, v)
        server.prefetch_recs = cls._saved_prefetch
        server._services[:] = cls._saved_services
        shutil.rmtree(_TMP, ignore_errors=True)

    @staticmethod
    def _close():
        conn = getattr(catalog._local, "conn", None)
        if conn is not None:
            conn.close()
            catalog._local.conn = None

    def setUp(self):
        self.calls = []
        server.prefetch_recs = lambda film_id: self.calls.append(("prefetch", film_id))
        catalog.fill = lambda imdb, tmdb=None: self.calls.append(("fill", imdb))
        catalog.seerr = _no_network
        catalog.sync_library = _no_network
        conn = catalog.db()
        with catalog.write_lock:
            for t in ("movies", "marks", "meta", "library"):
                conn.execute(f"DELETE FROM {t}")
            conn.executemany("INSERT INTO movies(id, title, tmdb, filled) VALUES(?, ?, ?, ?)",
                             [(FILLED, "Filled", 101, time.time()), (UNFILLED, "Unfilled", 102, 0),
                              (NO_TMDB, "No TMDb", None, -1)])
            conn.commit()

    def mark(self, film_id):
        return catalog.db().execute("SELECT list, verdict, source FROM marks WHERE id = ?", (film_id,)).fetchone()

    def wait_calls(self, n):
        """post_mark runs prefetch_recs on a thread: give it a moment."""
        end = time.time() + 2
        while len(self.calls) < n and time.time() < end:
            time.sleep(0.01)


class PostMark(PostsBase):
    def test_bad_ids(self):
        for bad in BAD_IDS:
            with self.subTest(id=bad):
                code, body = server.post_mark({"id": bad, "list": "watchlist"})
                self.assertEqual(code, 400)
                self.assertIn("error", body)
        code, _ = server.post_mark({"list": "watchlist"})
        self.assertEqual(code, 400)
        self.assertEqual(catalog.db().execute("SELECT COUNT(*) FROM marks").fetchone()[0], 0)

    def test_bad_list(self):
        for bad in (None, "", "Seen", "liked", 1, ["seen"]):
            with self.subTest(list=bad):
                self.assertEqual(server.post_mark({"id": FILLED, "list": bad})[0], 400)
        self.assertIsNone(self.mark(FILLED))

    def test_bad_verdict(self):
        for bad in (0, 3, -2, "2", "loved", 1.5, [2], True, False):
            with self.subTest(verdict=bad):
                self.assertEqual(server.post_mark({"id": FILLED, "list": "seen", "verdict": bad})[0], 400)
        self.assertIsNone(self.mark(FILLED))

    def test_unknown_film(self):
        code, body = server.post_mark({"id": MISSING, "list": "watchlist"})
        self.assertEqual(code, 404)
        self.assertIsNone(self.mark(MISSING))

    def test_unknown_keys_ignored(self):
        code, body = server.post_mark({"id": FILLED, "list": "watchlist", "source": "imdb", "at": 0, "x": 1})
        self.assertEqual(code, 200)
        self.assertEqual(tuple(self.mark(FILLED)), ("watchlist", None, "me"))

    def test_happy_watchlist_drops_verdict(self):
        before = recommend.version["marks"]
        code, body = server.post_mark({"id": FILLED, "list": "watchlist", "verdict": 2})
        self.assertEqual(code, 200)
        self.assertEqual(body, {"ok": True, "id": FILLED, "mark": "watchlist", "verdict": None})
        self.assertEqual(tuple(self.mark(FILLED)), ("watchlist", None, "me"))
        self.assertEqual(recommend.version["marks"], before + 1)
        self.assertEqual(self.calls, [])

    def test_happy_seen_and_update(self):
        self.assertEqual(server.post_mark({"id": FILLED, "list": "seen", "verdict": 1})[0], 200)
        self.assertEqual(tuple(self.mark(FILLED)), ("seen", 1, "me"))
        code, body = server.post_mark({"id": FILLED, "list": "seen", "verdict": -1})
        self.assertEqual((code, body["verdict"]), (200, -1))
        self.assertEqual(tuple(self.mark(FILLED)), ("seen", -1, "me"))
        self.assertEqual(self.calls, [])

    def test_happy_none_clears(self):
        server.post_mark({"id": FILLED, "list": "hidden"})
        code, body = server.post_mark({"id": FILLED, "list": "none"})
        self.assertEqual(code, 200)
        self.assertEqual(body["mark"], None)
        self.assertIsNone(self.mark(FILLED))

    def test_loved_filled_prefetches_only(self):
        code, body = server.post_mark({"id": FILLED, "list": "seen", "verdict": 2})
        self.assertEqual((code, body["verdict"]), (200, 2))
        self.wait_calls(1)
        self.assertEqual(self.calls, [("prefetch", FILLED)])

    def test_loved_unfilled_fills_then_prefetches(self):
        code, _ = server.post_mark({"id": UNFILLED, "list": "seen", "verdict": 2})
        self.assertEqual(code, 200)
        self.wait_calls(2)
        self.assertEqual(self.calls, [("fill", UNFILLED), ("prefetch", UNFILLED)])

    def test_loved_fill_error_still_saves(self):
        def boom(imdb, tmdb=None):
            raise RuntimeError("TMDb down")
        catalog.fill = boom
        with self.assertLogs(server.log, "WARNING"):
            code, _ = server.post_mark({"id": UNFILLED, "list": "seen", "verdict": 2})
        self.assertEqual(code, 200)
        self.assertEqual(tuple(self.mark(UNFILLED)), ("seen", 2, "me"))
        self.wait_calls(1)
        self.assertEqual(self.calls, [("prefetch", UNFILLED)])


class PageArgs(PostsBase):
    def test_offset_and_limit_are_clamped(self):
        for offset, limit, want in (("-5", "-1", (0, 1)), ("0", "0", (0, 1)), ("7", "999", (7, 60)),
                                    ("x", "y", (0, 30)), ("30", "60", (30, 60))):
            with self.subTest(offset=offset, limit=limit):
                self.assertEqual(server.page_args({"offset": [offset], "limit": [limit]}), want)
        self.assertEqual(server.page_args({}), (0, 30))

    def test_lists_page_from_the_start_with_a_negative_limit(self):
        ids = [FILLED, UNFILLED, NO_TMDB]
        for kind, get, entries in (("picks", server.get_picks, [(i, {}) for i in ids]),
                                   ("explore", server.get_explore, ids)):
            with self.subTest(kind=kind):
                out = get({"snap": [server.snap_put(kind, entries)], "offset": ["-2"], "limit": ["-1"]})
                self.assertEqual(([f["id"] for f in out["items"]], out["next"]), ([FILLED], 1))


class PostSettings(PostsBase):
    def test_bad_values(self):
        for bad in ({}, {"services": None}, {"services": "netflix"}, {"services": {"netflix": 1}},
                    {"services": ["netflix", 3]}, {"services": [None]}, {"services": ["x" * 80]},
                    {"services": ["s%d" % i for i in range(41)]}):
            with self.subTest(body=bad):
                code, body = server.post_settings(bad)
                self.assertEqual(code, 400)
                self.assertIn("error", body)
        self.assertIsNone(catalog.meta_get("services"))

    def test_happy_sorted_and_deduped(self):
        code, body = server.post_settings({"services": ["Netflix", "Amazon Prime Video", "Netflix"], "other": 1})
        self.assertEqual(code, 200)
        self.assertEqual(catalog.meta_get("services"), ["Amazon Prime Video", "Netflix"])
        self.assertEqual(server._services, ["Amazon Prime Video", "Netflix"])
        self.assertIn("services", body)

    def test_limits_inclusive(self):
        names = ["s%02d" % i for i in range(40)]
        self.assertEqual(server.post_settings({"services": names})[0], 200)
        self.assertEqual(server.post_settings({"services": ["x" * 79]})[0], 200)
        self.assertEqual(server.post_settings({"services": []})[0], 200)
        self.assertEqual(catalog.meta_get("services"), [])


class PostRequest(PostsBase):
    def test_bad_ids(self):
        for bad in BAD_IDS:
            with self.subTest(id=bad):
                code, body = server.post_request({"id": bad})
                self.assertEqual(code, 404)
                self.assertIn("error", body)
        self.assertEqual(server.post_request({})[0], 404)

    def test_missing_or_no_tmdb(self):
        for film_id in (MISSING, NO_TMDB):
            with self.subTest(id=film_id):
                self.assertEqual(server.post_request({"id": film_id})[0], 404)

    def test_happy_path(self):
        sent = []
        catalog.seerr = lambda path, method="GET", body=None, **p: sent.append((path, method, body))
        catalog.sync_library = lambda: sent.append("sync")
        code, body = server.post_request({"id": FILLED, "mediaType": "tv", "mediaId": 1})
        self.assertEqual((code, body), (200, {"ok": True}))
        self.assertEqual(sent, [("/request", "POST", {"mediaType": "movie", "mediaId": 101}), "sync"])

    def test_sync_error_ignored(self):
        catalog.seerr = lambda *a, **k: None
        def boom():
            raise RuntimeError("Seerr slow")
        catalog.sync_library = boom
        self.assertEqual(server.post_request({"id": FILLED})[0], 200)

    def test_seerr_refusal_is_502(self):
        def refuse(*a, **k):
            raise RuntimeError("409 already requested")
        catalog.seerr = refuse
        with self.assertLogs(server.log, "WARNING"):
            code, body = server.post_request({"id": FILLED})
        self.assertEqual(code, 502)
        self.assertIn("409 already requested", body["error"])


if __name__ == "__main__":
    unittest.main()
