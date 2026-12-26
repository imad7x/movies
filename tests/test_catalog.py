"""Unit tests for app/catalog.py: the pure helpers, the fill and plays jobs, the IMDb import, the library sync.

Stdlib unittest only, no network: details_row runs on a made-up TMDb dict (Seerr /movie/{id} shape),
the import on small made-up IMDb files, the library sync on a made-up Seerr media list,
and DB_PATH points at a temp dir so importing catalog never touches the real state.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import gzip
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
_tmp = tempfile.mkdtemp(prefix="movies-catalog-test-")
os.environ.setdefault("STATE_DIR", _tmp)
os.environ.setdefault("DB_PATH", os.path.join(_tmp, "movies.db"))

import catalog  # noqa: E402


class Names(unittest.TestCase):
    def test_dedupe_keeps_first_order(self):
        self.assertEqual(catalog._names(["a", "b", "a", "c", "b"], 10), ["a", "b", "c"])

    def test_drops_empty(self):
        self.assertEqual(catalog._names([None, "", "x", None], 10), ["x"])

    def test_limit_after_dedupe(self):
        self.assertEqual(catalog._names(["a", "a", "b", "c", "d"], 2), ["a", "b"])
        self.assertEqual(catalog._names([], 3), [])


class Jobs(unittest.TestCase):
    def setUp(self):
        catalog.init()
        db = catalog.db()
        for t in ("movies", "marks"):
            db.execute(f"DELETE FROM {t}")
        db.commit()

    def film(self, n, filled):
        catalog.db().execute("INSERT INTO movies(rowid, id, title, votes, rating, tmdb, filled) VALUES(?,?,?,?,?,?,?)",
                             (n, f"tt{n}", "Made up", 99999, 8.0, 1000 + n, filled))
        catalog.db().commit()

    def test_films_filled_together_come_due_spread_out(self):
        day = 86400
        at = time.time() - (catalog.DETAILS_DAYS + 9.5) * day
        for n in range(1, 61):
            self.film(n, at)
        self.assertEqual(len(catalog.due(100)), 20)         # 10 (days 0-9) of 30 days into the spread: a third
        self.film(61, 0)
        self.assertEqual(catalog.due(1), ["tt61"], "a film never filled goes first")

    def test_refill_uses_the_stored_tmdb_id(self):
        self.film(5, 1)
        with mock.patch.object(catalog, "fill", return_value=True) as fill:
            catalog._safe_fill("tt5")
        fill.assert_called_once_with("tt5", 1005)

    def round(self, broken):
        """One enrich round over films 1-5, where Seerr answers 500 for the TMDb ids in `broken`."""
        for n in range(1, 6):
            self.film(n, 0)

        def seerr(path, **_):
            tmdb = int(path.rsplit("/", 1)[1])
            if tmdb in broken:
                raise urllib.error.HTTPError(path, 500, "Server Error", None, None)
            return {"id": tmdb}
        refresh = mock.Mock()
        with mock.patch.object(catalog, "seerr", seerr), mock.patch.dict(catalog.state), \
                ThreadPoolExecutor(3) as pool, self.assertLogs(catalog.log, "WARNING"):
            wait = catalog.enrich_round(pool, catalog.due(60), refresh)
            state = catalog.state["enrich"]
        filled = [r[0] for r in catalog.db().execute("SELECT id FROM movies WHERE filled > 0 ORDER BY rowid")]
        return wait, state, filled, refresh

    def test_one_failing_film_does_not_stop_the_others(self):
        wait, state, filled, refresh = self.round({1001})
        self.assertEqual(filled, ["tt2", "tt3", "tt4", "tt5"])
        refresh.assert_called_once_with()
        self.assertEqual(wait, 0)
        self.assertTrue(state["ok"])
        self.assertEqual(state["failed"], 1)

    def test_all_failing_waits_and_does_not_refresh(self):
        wait, state, filled, refresh = self.round(set(range(1001, 1006)))
        self.assertEqual(filled, [])
        refresh.assert_not_called()
        self.assertEqual(wait, 120)
        self.assertFalse(state["ok"])

    def test_loop_sleeps_for_the_wait_of_the_round(self):
        class Stop(BaseException):
            pass
        with mock.patch.object(catalog, "due", return_value=["tt1"]), mock.patch.dict(catalog.state), \
                mock.patch.object(catalog, "enrich_round", side_effect=[0, 120]) as rounds, \
                mock.patch.object(catalog.time, "sleep", side_effect=Stop) as sleep:
            with self.assertRaises(Stop):
                catalog.enrich_loop(mock.Mock())
        self.assertEqual(rounds.call_count, 2, "no wait after a round that filled something")
        sleep.assert_called_once_with(120)

    def test_played_film_leaves_the_watchlist_other_marks_stay(self):
        db = catalog.db()
        db.executemany("INSERT INTO marks(id, list, verdict, source, at) VALUES(?,?,?,?,1)",
                       [("tt1", "watchlist", None, "me"), ("tt2", "seen", "loved", "me"), ("tt3", "no", None, "me")])
        db.commit()
        played = {"Items": [{"ProviderIds": {"Imdb": f"tt{n}"}} for n in (1, 2, 3, 4)]}
        answers = lambda path, **kw: [{"Name": catalog.JELLYFIN_USER or "x", "Id": "u"}] if path == "/Users" else played
        with mock.patch.object(catalog, "jellyfin", side_effect=answers), \
                mock.patch.object(catalog, "JELLYFIN_USER", catalog.JELLYFIN_USER or "x"):
            self.assertEqual(catalog.sync_plays(), (4, 2))
            self.assertEqual(catalog.sync_plays(), (4, 0), "nothing new the second time")
        marks = {r[0]: (r[1], r[2]) for r in db.execute("SELECT id, list, verdict FROM marks")}
        self.assertEqual(marks, {"tt1": ("seen", None), "tt2": ("seen", "loved"), "tt3": ("no", None), "tt4": ("seen", None)})


class TempDb(unittest.TestCase):
    """Each test gets its own empty database and state folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="movies-catalog-test-")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for name, value in (("STATE_DIR", tmp.name), ("DB_PATH", os.path.join(tmp.name, "movies.db")),
                            ("_local", threading.local()), ("MIN_VOTES", 1000)):
            patch = mock.patch.object(catalog, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        catalog.init()
        self.addCleanup(catalog.db().close)

    def rows(self, sql):
        return [tuple(r) for r in catalog.db().execute(sql)]


class ImportImdb(TempDb):
    RATINGS = [("tt1", "8.1", "1000"), ("tt2", "7.0", "999"), ("tt3", "6.5", "5000"),
               ("tt4", "5.0", "5000"), ("tt5", "9.0", "5000"), ("tt6", "7.7", "2000")]
    BASICS = [("tt1", "movie", "Plain", "Plain", "0", "1999", "\\N", "120", "Action,Drama"),
              ("tt2", "movie", "Too few votes", "Too few votes", "0", "2000", "\\N", "90", "Drama"),
              ("tt3", "tvSeries", "A series", "A series", "0", "2001", "2005", "45", "Drama"),
              ("tt4", "movie", "Adult", "Adult", "1", "2002", "\\N", "80", "Adult"),
              ("tt5", "movie", 'Amélie "quoted"', "Le Fabuleux", "0", "\\N", "\\N", "\\N", "\\N"),
              ("tt6", "short", "A short", "A short", "0", "2003", "\\N", "9", "Comedy"),
              ("tt7", "movie", "Never rated", "Never rated", "0", "2004", "\\N", "100", "Drama")]

    def run_import(self, ratings=RATINGS, basics=BASICS):
        files = {
            "title.ratings.tsv.gz": [("tconst", "averageRating", "numVotes"), *ratings],
            "title.basics.tsv.gz": [("tconst", "titleType", "primaryTitle", "originalTitle", "isAdult", "startYear",
                                     "endYear", "runtimeMinutes", "genres"), *basics],
        }

        def download(name, dest):
            with gzip.open(dest, "wt", encoding="utf-8") as f:
                f.writelines("\t".join(line) + "\n" for line in files[name])

        with mock.patch.object(catalog, "_download", side_effect=download) as fetched:
            count = catalog.import_imdb()
        self.assertEqual([c.args[0] for c in fetched.call_args_list], list(catalog.IMDB_FILES))
        return count

    def test_keeps_only_films_with_enough_votes(self):
        self.assertEqual(self.run_import(), 2)
        self.assertEqual(
            self.rows("SELECT id, title, original, year, runtime, genres, rating, votes FROM movies ORDER BY id"),
            [("tt1", "Plain", None, 1999, 120, "Action,Drama", 8.1, 1000),
             ("tt5", 'Amélie "quoted"', "Le Fabuleux", None, None, "", 9.0, 5000)])

    def test_cleans_up_and_records_the_time(self):
        before = time.time()
        self.run_import()
        self.assertEqual(os.listdir(os.path.join(self.dir, "imdb")), [])
        self.assertTrue(before <= catalog.meta_get("imdb_at") <= time.time())

    def test_second_import_updates_and_keeps_tmdb_details(self):
        self.run_import()
        catalog.db().execute("UPDATE movies SET tmdb=603, poster='/p.jpg', filled=123 WHERE id='tt1'")
        catalog.db().commit()
        self.assertEqual(self.run_import(
            [("tt1", "8.4", "1500")],
            [("tt1", "movie", "New title", "Plain", "0", "2000", "\\N", "\\N", "Drama")]), 1)
        self.assertEqual(
            self.rows("SELECT title, original, year, runtime, genres, rating, votes, tmdb, poster, filled "
                      "FROM movies WHERE id='tt1'"),
            [("New title", "Plain", 2000, 120, "Drama", 8.4, 1500, 603, "/p.jpg", 123.0)],
            "an unknown runtime keeps the old one, the TMDb columns stay")
        self.assertEqual(self.rows("SELECT id FROM movies ORDER BY id"), [("tt1",), ("tt5",)],
                         "a film missing from the new files stays")

    def test_failed_download_changes_nothing(self):
        self.run_import()
        catalog.meta_set("imdb_at", 1)
        with mock.patch.object(catalog, "_download", side_effect=OSError("down")), self.assertRaises(OSError):
            catalog.import_imdb()
        self.assertEqual(len(self.rows("SELECT id FROM movies")), 2)
        self.assertEqual(catalog.meta_get("imdb_at"), 1, "the failed run is not recorded as done")


class SyncLibrary(TempDb):
    LIBRARY = "SELECT tmdb, imdb, status, url FROM library ORDER BY tmdb"

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(catalog, "jellyfin", side_effect=AssertionError("the library comes from Seerr"))
        patch.start()
        self.addCleanup(patch.stop)

    def sync(self, media, fail_at=None):
        """Run the sync against a made-up Seerr that pages like the real one; returns (count, skips asked)."""
        skips = []

        def seerr(path, take, skip, sort):
            self.assertEqual(path, "/media")
            skips.append(skip)
            if skip == fail_at:
                raise OSError("Seerr down")
            return {"pageInfo": {"results": len(media)}, "results": media[skip:skip + take]}

        with mock.patch.object(catalog, "seerr", side_effect=seerr):
            return catalog.sync_library(), skips

    @staticmethod
    def film(n, **more):
        return {"mediaType": "movie", "tmdbId": n, "imdbId": f"tt{n}", "status": 5, "mediaUrl": f"http://jf/{n}", **more}

    def test_keeps_films_only(self):
        media = [self.film(1), self.film(2, mediaType="tv"), self.film(None),
                 {"mediaType": "movie", "tmdbId": 3, "status": 3}]
        self.assertEqual(self.sync(media), (2, [0]))
        self.assertEqual(self.rows(self.LIBRARY), [(1, "tt1", 5, "http://jf/1"), (3, None, 3, None)])

    def test_reads_every_page(self):
        self.assertEqual(self.sync([self.film(n) for n in range(1, 251)]), (250, [0, 100, 200]))
        self.assertEqual(self.rows("SELECT COUNT(*), MIN(tmdb), MAX(tmdb) FROM library"), [(250, 1, 250)])

    def test_exactly_one_full_page_asks_once(self):
        self.assertEqual(self.sync([self.film(n) for n in range(1, 101)]), (100, [0]))

    def test_replaces_the_old_list(self):
        self.sync([self.film(1), self.film(2, status=3, mediaUrl=None)])
        self.sync([self.film(2), self.film(4)])
        self.assertEqual(self.rows(self.LIBRARY), [(2, "tt2", 5, "http://jf/2"), (4, "tt4", 5, "http://jf/4")])

    def test_empty_seerr_empties_the_library(self):
        self.sync([self.film(1)])
        self.assertEqual(self.sync([]), (0, [0]))
        self.assertEqual(self.rows(self.LIBRARY), [])

    def test_failure_on_a_later_page_keeps_the_old_list(self):
        self.sync([self.film(1)])
        with self.assertRaises(OSError):
            self.sync([self.film(n) for n in range(10, 160)], fail_at=100)
        self.assertEqual(self.rows(self.LIBRARY), [(1, "tt1", 5, "http://jf/1")])


class Service(unittest.TestCase):
    def test_ad_tiers_map_to_service(self):
        cases = {
            "Netflix basic with Ads": "Netflix",
            "Netflix Basic with Ads": "Netflix",
            "Netflix Standard with Ads": "Netflix",
            "Amazon Prime Video with Ads": "Amazon Prime Video",
            "Netflix": "Netflix",
            "  Apple TV  ": "Apple TV",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(catalog._service(raw), want)

    def test_name_without_suffix_unchanged(self):
        self.assertEqual(catalog._service("Basic Instinct Channel"), "Basic Instinct Channel")


def _tmdb():
    region = catalog.REGION
    return {
        "id": 603, "posterPath": "/p.jpg", "backdropPath": "/b.jpg",
        "overview": "", "tagline": "Free your mind", "originalLanguage": "en",
        "credits": {
            "cast": [{"name": "Second", "order": 1}, {"name": "First", "order": 0},
                     {"name": "First", "order": 2}, {"name": "NoOrder"}],
            "crew": [{"name": "Dir A", "job": "Director"}, {"name": "Dir A", "job": "Director"},
                     {"name": "Writer W", "job": "Screenplay"}, {"name": "Cam", "job": "Cinematography"}],
        },
        "watchProviders": [
            {"iso_3166_1": "XX", "link": "wrong", "flatrate": [{"name": "Elsewhere"}]},
            {"iso_3166_1": region, "link": "https://watch/link",
             "flatrate": [{"name": "Netflix basic with Ads"}, {"name": "Netflix"}],
             "ads": [{"name": "Amazon Prime Video with Ads"}],
             "rent": [{"name": "Apple TV"}], "buy": [{"name": "Apple TV"}, {"name": "Google Play"}]},
        ],
        "relatedVideos": [{"site": "Vimeo", "type": "Trailer", "key": "v1"},
                          {"site": "YouTube", "type": "Teaser", "key": "t1"},
                          {"site": "YouTube", "type": "Trailer", "key": "yt1"}],
        "releases": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"certification": "R"}]},
            {"iso_3166_1": region, "release_dates": [{"certification": " "}, {"certification": " A "}]},
        ]},
        "keywords": [{"name": "hacker"}, {"name": "hacker"}, {"name": "simulation"}],
        "productionCountries": [{"iso_3166_1": "US"}, {"iso_3166_1": "AU"}],
    }


class DetailsRow(unittest.TestCase):
    def test_full_row(self):
        row = catalog.details_row(_tmdb())
        self.assertEqual(row["tmdb"], 603)
        self.assertEqual(row["poster"], "/p.jpg")
        self.assertIsNone(row["overview"])  # empty string -> None
        self.assertEqual(row["tagline"], "Free your mind")
        self.assertEqual(row["cert"], "A")  # own region beats US, blank skipped, stripped
        self.assertEqual(json.loads(row["cast_"]), ["First", "Second", "NoOrder"])
        self.assertEqual(json.loads(row["directors"]), ["Dir A"])
        self.assertEqual(json.loads(row["writers"]), ["Writer W"])
        self.assertEqual(json.loads(row["keywords"]), ["hacker", "simulation"])
        self.assertEqual(json.loads(row["countries"]), ["US", "AU"])
        self.assertEqual(json.loads(row["stream"]), ["Netflix", "Amazon Prime Video"])
        self.assertEqual(json.loads(row["rent"]), ["Apple TV", "Google Play"])
        self.assertEqual(row["watch_link"], "https://watch/link")
        self.assertEqual(row["trailer"], "yt1")

    def test_cert_falls_back_to_us(self):
        d = _tmdb()
        d["releases"]["results"] = [r for r in d["releases"]["results"] if r["iso_3166_1"] == "US"]
        self.assertEqual(catalog.details_row(d)["cert"], "R")

    def test_empty_dict(self):
        row = catalog.details_row({})
        self.assertIsNone(row["cert"])
        self.assertIsNone(row["trailer"])
        self.assertIsNone(row["watch_link"])
        self.assertEqual(json.loads(row["stream"]), [])
        self.assertEqual(json.loads(row["cast_"]), [])


if __name__ == "__main__":
    unittest.main()
