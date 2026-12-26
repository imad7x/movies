"""Unit tests for the phone app's answers: recommend.fit / fit_tags / directors and server.get_shelf / get_taste.

Stdlib unittest only, no network, a small catalogue in a throwaway SQLite file.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
_TMP = tempfile.mkdtemp(prefix="movies-phone-test-")
os.environ.setdefault("STATE_DIR", _TMP)
os.environ.setdefault("DB_PATH", os.path.join(_TMP, "movies.db"))

import catalog  # noqa: E402
import recommend  # noqa: E402
import server  # noqa: E402

# id: (title, year, runtime, genres, rating, votes, keywords, directors, cast)
FILMS = {
    "tt0000001": ("Loved One", 1999, 100, "Crime,Drama", 8.0, 500000, ["heist", "vault"], ["Dir X"], ["Star A", "Star B"]),
    "tt0000002": ("Loved Two", 2011, 110, "Crime", 8.4, 500000, ["heist"], ["Dir X"], ["Star A"]),
    "tt0000003": ("Loved Three", 2014, 120, "Drama", 7.9, 500000, ["bank"], ["Dir X"], ["Star A"]),
    "tt0000004": ("Fine One", 2015, 95, "Drama", 7.0, 90000, ["bank"], ["Dir X"], ["Star C"]),
    "tt0000005": ("Home By X", 2018, 121, "Crime", 7.7, 300000, ["Heist", "revenge"], ["Dir X"], ["Star D"]),
    "tt0000006": ("Home With A", 2020, 88, "Comedy", 7.1, 80000, ["wedding"], ["Dir Y"], ["Star A"]),
    "tt0000007": ("Home Like", 2021, 150, "Crime,Drama", 7.2, 80000, ["heist"], ["Dir Z"], ["Star Z"]),
    "tt0000008": ("Coming", 2026, 100, "Drama", 7.0, 5000, [], ["Dir Y"], []),
    "tt0000009": ("Wanted", 2024, 100, "Drama", 7.5, 60000, [], ["Dir X"], []),
    "tt0000010": ("Hidden By X", 2003, 90, "Drama", 7.0, 90000, [], ["Dir X"], []),
    "tt0000011": ("Short By X", 1998, 20, "Drama", 7.0, 3000, [], ["Dir X"], []),
    "tt0000012": ("Seen At Home", 2016, 90, "Drama", 7.0, 90000, [], ["Dir Q"], []),
    "tt0000013": ("Get By X", 2017, 118, "Crime", 7.8, 300000, ["Heist"], ["Dir X"], ["Star A"]),
    "tt0000014": ("Gem", 2012, 99, "Crime", 7.6, 20000, ["heist"], ["Dir W"], []),
    "tt0000015": ("Too Low", 2012, 99, "Crime", 6.8, 90000, ["heist"], ["Dir W"], []),
    "tt0000016": ("Hindi Great", 2009, 170, "Crime", 8.4, 450000, ["heist"], ["Dir H"], []),
    "tt0000017": ("Indian In English", 2014, 100, "Crime", 8.1, 90000, ["heist"], ["Dir H"], []),
    "tt0000018": ("Shot In India", 2019, 119, "War", 8.2, 700000, ["heist"], ["Dir M"], []),
    "tt0000019": ("Korean Legend", 2003, 120, "Crime", 7.6, 80000, ["heist"], ["Dir K"], []),
    "tt0000020": ("Korean Good", 2010, 120, "Crime", 7.3, 80000, ["heist"], ["Dir K"], []),
    "tt0000021": ("French Legend", 2001, 122, "Comedy", 8.3, 800000, ["heist"], ["Dir F"], []),
    "tt0000022": ("French Good", 2005, 100, "Crime", 7.8, 90000, ["heist"], ["Dir F"], []),
    "tt0000023": ("No Language Yet", 2005, 100, "Crime", 8.0, 90000, ["heist"], ["Dir F"], []),
    "tt0000025": ("Just Out", time.gmtime().tm_year, 130, "Action", 8.0, 7000, ["heist"], ["Dir P"], []),
    "tt0000024": ("No Country", 2026, 130, "Comedy", 8.7, 7000, ["heist"], ["Dir N"], []),
}
LANG = {"tt0000016": "hi", "tt0000019": "ko", "tt0000020": "ko", "tt0000021": "fr", "tt0000022": "fr", "tt0000023": None}
COUNTRIES = {"tt0000024": [], "tt0000016": ["IN"], "tt0000017": ["AE", "IN"], "tt0000018": ["GB", "IN", "US"]}
TO_GET = {"tt0000013", "tt0000014", "tt0000018", "tt0000019", "tt0000021", "tt0000025"}      # what a list may show, 7+ and not marked
MARKS = {"tt0000001": ("seen", 2), "tt0000002": ("seen", 2), "tt0000003": ("seen", 2), "tt0000004": ("seen", 1),
         "tt0000009": ("watchlist", None), "tt0000010": ("hidden", None), "tt0000012": ("seen", None)}
LIBRARY = {"tt0000005": 5, "tt0000006": 4, "tt0000007": 5, "tt0000008": 3, "tt0000012": 5}


def tmdb_of(film_id):
    return int(film_id[2:]) + 5000


class PhoneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = (catalog.DB_PATH, catalog.seerr, catalog.tmdb_recs)
        conn = getattr(catalog._local, "conn", None)
        if conn is not None:
            conn.close()
            catalog._local.conn = None
        catalog.DB_PATH = os.path.join(_TMP, "phone.db")
        catalog.tmdb_recs = lambda tmdb, cached=False: []
        catalog.init()

    @classmethod
    def tearDownClass(cls):
        catalog.db().close()
        catalog._local.conn = None
        catalog.DB_PATH, catalog.seerr, catalog.tmdb_recs = cls._saved
        shutil.rmtree(_TMP, ignore_errors=True)

    def setUp(self):
        self.load(MARKS)

    def load(self, marks):
        db = catalog.db()
        for table in ("movies", "marks", "library"):
            db.execute(f"DELETE FROM {table}")
        for fid, (title, year, runtime, genres, rating, votes, kw, dirs, cast) in FILMS.items():
            db.execute("""INSERT INTO movies(id, title, year, runtime, genres, rating, votes, tmdb, lang, keywords, directors,
                          writers, cast_, filled, backdrop, poster, countries) VALUES(?,?,?,?,?,?,?,?,?,?,?,'[]',?,?,?,'/p.jpg',?)""",
                       (fid, title, year, runtime, genres, rating, votes, tmdb_of(fid), LANG.get(fid, "en"), json.dumps(kw), json.dumps(dirs),
                        json.dumps(cast), time.time(), f"/{fid}.jpg", json.dumps(COUNTRIES.get(fid, ["US"]))))
        for n, (fid, (lst, verdict)) in enumerate(marks.items()):
            db.execute("INSERT INTO marks(id, list, verdict, at) VALUES(?,?,?,?)", (fid, lst, verdict, n))
        for fid, status in LIBRARY.items():
            db.execute("INSERT INTO library(tmdb, status, url) VALUES(?,?,?)", (tmdb_of(fid), status, f"http://jf/{fid}"))
        db.commit()
        recommend.changed("catalog", urgent=True)
        recommend.changed("marks")

    def test_fit_by_director(self):
        f = recommend.fit("tt0000005")
        self.assertEqual((f["kind"], f["name"], f["loved"], f["seen"]), ("director", "Dir X", 3, 4))
        self.assertEqual(f["films"], ["tt0000002", "tt0000001", "tt0000003"])       # best rated first

    def test_fit_by_actor_then_by_likeness(self):
        self.assertEqual((recommend.fit("tt0000006")["kind"], recommend.fit("tt0000006")["name"]), ("actor", "Star A"))
        like = recommend.fit("tt0000007")
        self.assertEqual(like["kind"], "like")
        self.assertEqual(like["films"][0], "tt0000001")                             # same genres and keyword
        self.assertEqual(like["name"], "Loved One")

    def test_fit_without_loved_or_unknown(self):
        self.assertIsNone(recommend.fit("tt9999999"))
        self.load({"tt0000004": ("seen", 1)})
        self.assertIsNone(recommend.fit("tt0000005"))

    def test_fit_tags_keep_the_films_own_words(self):
        tags = recommend.fit_tags(["Heist", "revenge"], ["Crime"])
        self.assertEqual(tags, [{"kw": "Heist"}, {"genre": "Crime"}])               # revenge: in no loved film

    def test_directors(self):
        d = recommend.directors()
        self.assertEqual([(x["names"], x["loved"]) for x in d], [(["Dir X"], 3)])
        self.assertNotIn("tt0000010", d[0]["films"])                                # hidden
        self.assertNotIn("tt0000011", d[0]["films"])                                # too few votes
        self.assertEqual(len(d[0]["films"]), 7)

    def test_shelf(self):
        s = server.get_shelf()
        self.assertEqual({f["id"] for f in s["films"]}, TO_GET)                     # none at home, coming, marked or Indian
        self.assertTrue(all(f["lib"] is None and f["play"] is None for f in s["films"]))
        self.assertEqual([f["id"] for f in s["coming"]], ["tt0000008"])
        self.assertEqual([f["id"] for f in s["wanted"]], ["tt0000009"])
        scores = [f["score"] for f in s["films"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        x = next(f for f in s["films"] if f["id"] == "tt0000013")
        self.assertEqual((x["backdrop"], x["fit"]["films"][0]["title"]), ("/tt0000013.jpg", "Loved Two"))

    def test_shelf_decks(self):
        decks = {f["id"]: f["decks"] for f in server.get_shelf()["films"]}
        self.assertEqual(decks["tt0000013"], ["you"])
        self.assertEqual(decks["tt0000014"], ["you", "gems"])
        self.assertEqual(decks["tt0000025"], ["you"])                               # few votes because it is new, not a gem
        self.assertEqual({i for i, d in decks.items() if "world" in d}, {"tt0000019", "tt0000021"})

    def test_a_requested_or_wanted_film_leaves_the_decks(self):
        catalog.db().execute("INSERT INTO library(tmdb, status) VALUES(?, 2)", (tmdb_of("tt0000013"),))
        self.addCleanup(self.load, MARKS)
        catalog.db().execute("INSERT INTO marks(id, list, at) VALUES('tt0000014', 'watchlist', 99)")
        s = server.get_shelf()
        self.assertEqual({f["id"] for f in s["films"]}, TO_GET - {"tt0000013", "tt0000014"})
        self.assertEqual({f["id"] for f in s["coming"]}, {"tt0000008", "tt0000013"})
        self.assertEqual([f["id"] for f in s["wanted"]], ["tt0000014", "tt0000009"])

    def test_picks_and_explore_only_show_films_to_get(self):
        picks = {f["id"] for f in server.get_picks({"min": ["7"]})["items"]}
        self.assertTrue(picks and picks <= TO_GET | {"tt0000011"}, picks)
        ids = lambda **q: {f["id"] for f in server.get_explore({k: [v] for k, v in q.items()})["items"]}
        self.assertEqual(ids(list="", min="7"), TO_GET | {"tt0000008", "tt0000009", "tt0000011"})      # coming and wanted too
        self.assertEqual(ids(list="world"), {"tt0000019", "tt0000021"})
        self.assertEqual(ids(list="", lang="ko"), {"tt0000019"})
        self.assertEqual(ids(list="indian"), set())
        self.assertNotIn("tt0000005", ids(list="", where="library"))                 # a choice an old page may still send
        marking = ids(list="", unseen="0")
        self.assertIn("tt0000005", marking)                                         # at home can be marked seen
        self.assertFalse(marking & {"tt0000016", "tt0000017"})

    def test_search_finds_a_film_at_home_but_no_indian_one(self):
        ids = lambda t: [f["id"] for f in server.get_search({"q": [t]})["items"]]
        self.assertEqual(ids("home by x"), ["tt0000005"])
        self.assertEqual(ids("hindi great"), [])
        self.assertEqual(ids("french good"), ["tt0000022"])
        self.assertEqual(server.get_search({"q": ["Dir H"]})["people"], [])

    def test_more_like_it_only_shows_films_to_get(self):
        like = {f["id"] for f in server.get_movie("tt0000001")["like"]}
        self.assertTrue(like and like <= TO_GET | {"tt0000009", "tt0000011"}, like)

    def test_a_wanted_film_leaves_the_watchlist_page_once_at_home(self):
        self.load({**MARKS, "tt0000006": ("watchlist", None)})
        self.assertEqual([f["id"] for f in server.get_marks({"list": ["watchlist"]})["items"]], ["tt0000009"])

    def test_taste(self):
        t = server.get_taste()
        d = t["directors"][0]
        self.assertEqual(d["names"], ["Dir X"])
        self.assertEqual([f["id"] for f in d["films"]],                             # to get, then seen newest first
                         ["tt0000013", "tt0000009", "tt0000004", "tt0000003", "tt0000002", "tt0000001"])

    def test_empty(self):
        self.load({})
        self.assertEqual(server.get_taste(), {"directors": []})
        self.assertTrue(all(f["fit"] is None for f in server.get_shelf()["films"]))

    def test_movie_has_its_fit_until_seen(self):
        self.assertEqual(server.get_movie("tt0000005")["fit"]["name"], "Dir X")
        self.assertEqual(server.get_movie("tt0000005")["fit_tags"][0], {"kw": "Heist"})
        self.assertNotIn("fit", server.get_movie("tt0000001"))


if __name__ == "__main__":
    unittest.main()
