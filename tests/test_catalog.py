"""Unit tests for the pure helpers in app/catalog.py: _names, _service, details_row (card t291).

Stdlib unittest only, no network: details_row runs on a made-up TMDb dict (Seerr /movie/{id} shape),
and DB_PATH points at a temp dir so importing catalog never touches the real state.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import json
import os
import sys
import tempfile
import time
import unittest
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
