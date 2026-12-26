"""Unit tests for app/recommend.py: scoring, filtering of marked titles, ordering.

Stdlib unittest only, no network: a small catalogue goes into a throwaway SQLite file and
catalog.seerr / catalog.tmdb_recs are replaced so nothing reaches Seerr or TMDb.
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
_TMP = tempfile.mkdtemp(prefix="movies-test-")
os.environ["DB_PATH"] = os.path.join(_TMP, "movies.db")

import catalog  # noqa: E402
import recommend  # noqa: E402


def _no_network(*args, **kwargs):
    raise AssertionError("tests must not reach the network")


# id: (title, year, genres, rating, votes, lang, keywords, directors, writers, cast)
FILMS = {
    # A: the loved seed
    "tt01": ("Seed Heist", 2000, "Crime,Thriller", 8.0, 500000, "en",
             ["heist", "vault", "safecracker"], ["Dir X"], ["Wri X"], ["Actor 1", "Actor 2"]),
    # B: nearly the same film as A
    "tt02": ("Twin Heist", 2001, "Crime,Thriller", 7.5, 200000, "en",
             ["heist", "vault"], ["Dir X"], ["Wri X"], ["Actor 3"]),
    # C: shares one keyword with A, otherwise unlike it
    "tt03": ("Space Safe", 1970, "Sci-Fi", 6.0, 5000, "fr",
             ["safecracker", "space"], ["Dir C"], [], ["Actor 4"]),
    # D: same director as A, already seen (must never be picked)
    "tt04": ("Seen Before", 2002, "Crime", 8.5, 900000, "en",
             ["casino"], ["Dir X"], [], ["Actor 5"]),
    # E: shares A's cast, hidden (never picked, never in like())
    "tt05": ("Hidden One", 2000, "Crime,Thriller", 8.0, 300000, "en",
             ["casino"], ["Dir E"], [], ["Actor 1"]),
    # F: "not for me"
    "tt06": ("Alien Flop", 1999, "Sci-Fi,Horror", 5.0, 50000, "en",
             ["alien", "spaceship"], ["Dir F"], [], ["Actor 6"]),
    # G: like F, also shares a lead actor with A (so it is a candidate of both)
    "tt07": ("Alien Again", 1999, "Sci-Fi,Horror", 7.0, 100000, "en",
             ["alien", "spaceship"], ["Dir G"], [], ["Actor 2", "Actor 6"]),
    # H: on the watchlist (a weak seed, never picked)
    "tt08": ("Want To See", 2010, "Drama", 7.8, 80000, "hi",
             ["monsoon", "wedding"], ["Dir H"], [], ["Actor 7"]),
    # I, J: fillers, each sharing a keyword with H
    "tt09": ("Rain Song", 2011, "Drama,Romance", 7.2, 40000, "it",
             ["monsoon"], ["Dir I"], [], ["Actor 8"]),
    "tt10": ("Big Day", 2012, "Comedy", 6.5, 20000, "es",
             ["wedding"], ["Dir J"], [], ["Actor 9"]),
    # K: unrelated to every seed, never a candidate
    "tt11": ("Lonely Film", 1950, "Western", 9.0, 900000, "it",
             ["cowboy"], ["Dir K"], [], ["Actor 10"]),
}
# id: (list, verdict)
MARKS = {
    "tt01": ("seen", 2),
    "tt04": ("seen", None),
    "tt05": ("hidden", None),
    "tt08": ("watchlist", None),
}


class RecommendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = (catalog.DB_PATH, catalog.seerr, catalog.tmdb_recs)
        catalog.DB_PATH = os.environ["DB_PATH"]
        catalog.seerr = _no_network
        catalog.init()

    @classmethod
    def tearDownClass(cls):
        catalog.DB_PATH, catalog.seerr, catalog.tmdb_recs = cls._saved
        conn = getattr(catalog._local, "conn", None)
        if conn is not None:
            conn.close()
            catalog._local.conn = None
        shutil.rmtree(_TMP, ignore_errors=True)

    def setUp(self):
        catalog.tmdb_recs = lambda tmdb, cached=False: []
        self.load(MARKS)

    def load(self, marks, films=FILMS):
        db = catalog.db()
        db.execute("DELETE FROM movies")
        db.execute("DELETE FROM marks")
        for n, (fid, f) in enumerate(films.items(), 1):
            title, year, genres, rating, votes, lang, kw, dirs, wri, cast = f
            db.execute("""INSERT INTO movies(id, title, year, genres, rating, votes, tmdb, lang, keywords,
                          directors, writers, cast_, filled) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (fid, title, year, genres, rating, votes, 1000 + n, lang, json.dumps(kw),
                        json.dumps(dirs), json.dumps(wri), json.dumps(cast), time.time()))
        for fid, (lst, verdict) in marks.items():
            db.execute("INSERT INTO marks(id, list, verdict, at) VALUES(?,?,?,?)", (fid, lst, verdict, time.time()))
        db.commit()
        recommend.changed("catalog", urgent=True)
        recommend.changed("marks")

    def ranked(self):
        return {c: (score, taste, seed, shared) for score, c, taste, seed, shared in recommend.picks()}

    # --- scoring --------------------------------------------------------------

    def test_quality_bounds_and_votes(self):
        self.assertEqual(recommend.quality(None, 1000), 0.0)
        self.assertEqual(recommend.quality(0, 1000), 0.0)
        self.assertEqual(recommend.quality(10.0, 10 ** 9), 1.0)
        self.assertEqual(recommend.quality(1.0, 10 ** 9), 0.0)
        self.assertEqual(recommend.quality(8.0, None), recommend.quality(8.0, 0))
        # a 9.0 from 2,000 votes counts for less than an 8.6 from 900,000
        self.assertLess(recommend.quality(9.0, 2000), recommend.quality(8.6, 900000))
        self.assertLess(recommend.quality(7.0, 100000), recommend.quality(8.0, 100000))

    def test_keywords_cleaned(self):
        raw = json.dumps(["Heist", "heist", "sequel", "Spy", "secret agent", "Based on True Story"])
        self.assertEqual(recommend.keywords(raw), ["heist", "espionage", "true story"])
        self.assertEqual(recommend.keywords(None), [])

    def test_similarity_ranks_closer_film_higher(self):
        idx = recommend.index()
        f = idx["films"]
        ab = recommend.similarity(idx, f["tt01"], f["tt02"])
        ac = recommend.similarity(idx, f["tt01"], f["tt03"])
        ak = recommend.similarity(idx, f["tt01"], f["tt11"])
        self.assertGreater(ab, ac)
        self.assertGreater(ac, ak)
        self.assertGreater(ab, 0.5)
        self.assertLessEqual(ab, 1.0 + 1e-9)

    def test_index_skips_unfilled_films(self):
        catalog.db().execute("UPDATE movies SET filled=0 WHERE id='tt11'")
        catalog.db().commit()
        recommend.changed("catalog", urgent=True)
        self.assertNotIn("tt11", recommend.index()["films"])

    # --- filtering ------------------------------------------------------------

    def test_index_keeps_an_indian_film_only_when_marked(self):
        self.assertIn("tt08", recommend.index()["films"])                 # on the watchlist: still says what the owner likes
        self.load({k: v for k, v in MARKS.items() if k != "tt08"})
        recommend.changed("catalog", urgent=True)
        self.assertNotIn("tt08", recommend.index()["films"])

    def test_picks_exclude_every_marked_title(self):
        got = self.ranked()
        for fid in MARKS:                       # loved seed, seen, hidden, watchlist
            self.assertNotIn(fid, got)
        self.assertIn("tt02", got)
        self.assertIn("tt03", got)
        self.assertNotIn("tt11", got)          # unrelated to every seed

    def test_marking_seen_removes_a_pick(self):
        self.assertIn("tt02", self.ranked())
        self.load(dict(MARKS, tt02=("seen", 1)))
        self.assertNotIn("tt02", self.ranked())

    def test_like_skips_hidden_and_itself_but_keeps_seen(self):
        ids = [c for c, _ in recommend.like("tt01")]
        self.assertNotIn("tt01", ids)
        self.assertNotIn("tt05", ids)          # hidden
        self.assertIn("tt04", ids)             # seen films still show as look-alikes
        self.assertEqual(ids[0], "tt02")
        self.assertEqual(recommend.like("tt99"), [])
        self.assertEqual(len(recommend.like("tt01", limit=1)), 1)

    # --- ordering -------------------------------------------------------------

    def test_picks_sorted_best_first(self):
        picks = recommend.picks()
        scores = [p[0] for p in picks]
        self.assertEqual(scores, sorted(scores, reverse=True))
        score, c, taste, seed, shared = picks[0]
        self.assertEqual(c, "tt02")
        self.assertEqual(seed, "tt01")
        self.assertIn("dir. Dir X", shared)
        self.assertLessEqual(len(shared), 3)

    def test_closer_film_outranks_weaker_one(self):
        got = self.ranked()
        self.assertGreater(got["tt02"][0], got["tt03"][0])
        self.assertGreater(got["tt02"][1], got["tt03"][1])   # taste too

    def test_loved_seed_outweighs_watchlist_seed(self):
        got = self.ranked()
        # B is the top match of the loved seed (weight 1.0); I is the top match of a watchlist seed (0.5)
        # taste = 0.7 x best weighted match + 0.3 x mean of the best three
        self.assertGreaterEqual(got["tt02"][1], 0.7 * 1.0 + 0.3 * 1.0 / 3 - 1e-9)
        self.assertLessEqual(got["tt09"][1], recommend.WATCHLIST_WEIGHT + 1e-9)
        self.assertLess(got["tt09"][1], got["tt02"][1])
        self.assertEqual(got["tt09"][2], "tt08")

    def test_not_for_me_pulls_look_alikes_down(self):
        before = self.ranked()["tt07"][0]
        self.load(dict(MARKS, tt06=("seen", -1)))
        after = self.ranked()["tt07"][0]
        self.assertLess(after, before - 0.2)

    def test_tmdb_recommendation_adds_bonus(self):
        before = self.ranked()["tt03"][0]
        catalog.tmdb_recs = lambda tmdb, cached=False: ["tt03", "tt04"]  # tt04 is seen: must stay out
        self.load(MARKS)
        got = self.ranked()
        self.assertGreater(got["tt03"][0], before)
        self.assertNotIn("tt04", got)

    def test_picks_use_stored_lists_and_never_call_seerr(self):
        catalog.tmdb_recs = self._saved[2]              # the real one; catalog.seerr raises
        catalog.db().execute("DELETE FROM recs")
        self.load(MARKS)
        before = self.ranked()["tt03"][0]               # nothing stored
        catalog.db().execute("INSERT INTO recs(tmdb, ids, at) VALUES(1001, '[1003]', 0)")     # long outdated
        self.load(MARKS)
        self.assertGreater(self.ranked()["tt03"][0], before)

    def test_refresh_recs_fetches_only_what_is_due(self):
        catalog.tmdb_recs = self._saved[2]
        catalog.db().execute("DELETE FROM recs")
        self.load(MARKS)
        before, asked = self.ranked()["tt03"][0], []

        def seerr(path, **params):
            asked.append(path)
            return {"results": [{"id": 1003}], "totalPages": 1}
        catalog.seerr = seerr
        self.addCleanup(setattr, catalog, "seerr", _no_network)
        self.assertEqual(recommend.refresh_recs(), 1)
        self.assertEqual(recommend.refresh_recs(), 0)
        self.assertEqual(asked, ["/movie/1001/recommendations"])
        self.assertGreater(self.ranked()["tt03"][0], before)

    def test_picks_come_with_the_films_they_were_made_from(self):
        ranked, films = recommend.picks_and_films()
        self.load({}, {"tt11": FILMS["tt11"]})          # the index is rebuilt without the seeds
        self.assertNotIn("tt01", recommend.index()["films"])
        self.assertTrue(ranked)
        for _, c, _, seed, _ in ranked:
            self.assertIn(c, films)
            self.assertIn(seed, films)

    def test_picks_cached_until_marks_change(self):
        first = recommend.picks()
        self.assertIs(recommend.picks(), first)
        recommend.changed("marks")
        self.assertIsNot(recommend.picks(), first)

    def test_find_people_folds_accents_and_counts_films(self):
        f = ("A", 2000, "Drama", 7.5, 9000, "es", [], ["Pedro Almodóvar"], [], ["Penélope Cruz"])
        g = ("B", 2006, "Drama", 7.6, 9000, "es", [], ["Pedro Almodóvar"], [], ["Cruz Beltran"])
        self.load({}, {"tt1": f, "tt2": g})
        self.assertEqual(recommend.find_people("almodovar"), [{"name": "Pedro Almodóvar", "films": 2}])
        self.assertEqual({p["name"] for p in recommend.find_people("cruz")}, {"Penélope Cruz", "Cruz Beltran"})
        self.assertEqual(recommend.find_people("dovar"), [])     # only from the start of a word
        self.assertEqual(recommend.find_people("al"), [])


if __name__ == "__main__":
    unittest.main()
