"""Tests for the request handler and the GET answers in app/server.py (card t794): host_allowed, get_explore, get_picks,
get_search, get_movie, post_match, and Handler do_GET / do_POST / do_HEAD / do_OPTIONS over a real loopback socket.

Stdlib unittest only, a small catalogue in a throwaway SQLite file; Seerr and TMDb calls are stubbed to fail.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
_TMP = tempfile.mkdtemp(prefix="movies-http-test-")
os.environ.setdefault("STATE_DIR", _TMP)
os.environ.setdefault("DB_PATH", os.path.join(_TMP, "movies.db"))

import catalog  # noqa: E402
import recommend  # noqa: E402
import server  # noqa: E402

DUNE, DUNE84, LOVED, NEXT, THIRD, HOME, KOREAN, LOW, FEW, BLANK, HIDDEN = ("tt%07d" % n for n in range(101, 112))
MISSING = "tt9999999"
# id: (title, year, runtime, genres, rating, votes, lang, keywords, directors, stream)
FILMS = {
    DUNE: ("Dune", 2021, 155, "Adventure,Sci-Fi", 8.0, 700000, "en", ["space", "desert"], ["Dir D"], []),
    DUNE84: ("Dune", 1984, 137, "Adventure,Sci-Fi", 6.3, 160000, "en", ["space", "desert"], ["Dir L"], []),
    LOVED: ("Old Vault", 1999, 110, "Crime", 8.1, 500000, "en", ["heist", "vault"], ["Ann Lee"], []),
    NEXT: ("New Vault", 2015, 100, "Crime", 7.8, 300000, "en", ["heist", "vault"], ["Ann Lee"], ["Netflix"]),
    THIRD: ("Third Vault", 2005, 140, "Crime,Drama", 7.2, 80000, "en", ["heist"], ["Ann Lee"], []),
    HOME: ("Home Vault", 2010, 100, "Crime", 7.9, 300000, "en", ["heist"], ["Ann Lee"], []),
    KOREAN: ("Korean Vault", 2012, 118, "Crime", 7.9, 50000, "ko", ["heist"], ["Ann Lee"], []),
    LOW: ("Low Vault", 2008, 95, "Crime", 6.5, 50000, "en", ["heist"], ["Ann Lee"], []),
    FEW: ("Few Votes", 2010, 90, "Drama", 7.9, 1500, "en", [], ["Dir Few"], []),
    BLANK: ("Blank Page", 2011, 90, "Drama", 7.0, 9000, None, [], [], []),
    HIDDEN: ("Hidden Vault", 2003, 90, "Crime", 7.4, 90000, "en", ["heist"], ["Ann Lee"], []),
}
EXPLORE = {DUNE, DUNE84, NEXT, THIRD, KOREAN, LOW}      # to get, unmarked, 3,000 votes or more


def _no_network(*a, **k):
    raise AssertionError("network call in a unit test")


def ids(answer):
    return [f["id"] for f in answer["items"]]


class Base(unittest.TestCase):
    STUBS = {"seerr": _no_network, "fill": _no_network, "sync_library": _no_network,
             "tmdb_recs": lambda tmdb, cached=False: []}

    @classmethod
    def setUpClass(cls):
        cls._saved = {n: getattr(catalog, n) for n in (*cls.STUBS, "DB_PATH")}
        cls._saved_services = list(server._services)
        cls._close()
        catalog.DB_PATH = os.path.join(_TMP, "http.db")
        for name, stub in cls.STUBS.items():
            setattr(catalog, name, stub)
        catalog.init()

    @classmethod
    def tearDownClass(cls):
        cls._close()
        for name, value in cls._saved.items():
            setattr(catalog, name, value)
        server._services[:] = cls._saved_services

    @staticmethod
    def _close():
        conn = getattr(catalog._local, "conn", None)
        if conn is not None:
            conn.close()
            catalog._local.conn = None

    def setUp(self):
        server._services[:] = []
        conn = catalog.db()
        for table in ("movies", "marks", "library", "meta"):
            conn.execute(f"DELETE FROM {table}")
        for n, (fid, (title, year, runtime, genres, rating, votes, lang, kw, dirs, stream)) in enumerate(FILMS.items()):
            conn.execute("""INSERT INTO movies(id, title, year, runtime, genres, rating, votes, tmdb, lang, keywords, directors,
                            writers, cast_, countries, stream, filled) VALUES(?,?,?,?,?,?,?,?,?,?,?,'[]','[]',?,?,?)""",
                         (fid, title, year, runtime, genres, rating, votes, 5000 + n, lang, json.dumps(kw), json.dumps(dirs),
                          json.dumps(["KR"] if lang == "ko" else ["US"]), json.dumps(stream), 0 if fid == BLANK else time.time()))
        conn.execute("INSERT INTO marks(id, list, verdict, at) VALUES(?, 'seen', 2, 1)", (LOVED,))
        conn.execute("INSERT INTO marks(id, list, at) VALUES(?, 'hidden', 2)", (HIDDEN,))
        conn.execute("INSERT INTO library(tmdb, status, url) VALUES(?, 5, 'http://jf/home')", (5000 + list(FILMS).index(HOME),))
        conn.commit()
        recommend.changed("catalog", urgent=True)
        recommend.changed("marks")


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class HostAllowed(unittest.TestCase):
    def test_addresses_and_localhost(self):
        for host in ("192.168.0.10:8089", "192.168.0.10", "127.0.0.1", "localhost", "LOCALHOST:8089", " localhost ",
                     "[::1]:8089", "[::1]", "::1"):
            with self.subTest(host=host):
                self.assertTrue(server.host_allowed(host))

    def test_everything_else_is_refused(self):
        for host in (None, "", "  ", ":8089", "evil.example", "evil.example:8089", "localhost.evil.example",
                     "192.168.0.10.evil.example", "999.1.1.1", "[evil]", "[]"):
            with self.subTest(host=host):
                self.assertFalse(server.host_allowed(host))

    def test_listed_names(self):
        with mock.patch.object(server, "ALLOWED_HOSTS", {"movies.lan"}):
            self.assertTrue(server.host_allowed("Movies.LAN:8089"))
            self.assertFalse(server.host_allowed("sub.movies.lan"))


class Explore(Base):
    def explore(self, **q):
        return server.get_explore({k: [v] for k, v in q.items()})

    def test_default_list(self):
        out = self.explore()
        self.assertEqual(set(ids(out)), EXPLORE)
        self.assertEqual((out["total"], out["next"], out["more"]), (6, 6, False))

    def test_filters(self):
        for q, want in (({"min": "7.5"}, {DUNE, NEXT, KOREAN}), ({"genre": "Drama"}, {THIRD}),
                        ({"genre": "Nonsense"}, EXPLORE), ({"era": "1980s"}, {DUNE84}), ({"era": "2010s"}, {NEXT, KOREAN}),
                        ({"lang": "ko"}, {KOREAN}), ({"lang": "other"}, {KOREAN}), ({"kw": "Vault"}, {NEXT}),
                        ({"who": "Dir D"}, {DUNE}), ({"short": "1"}, {NEXT, KOREAN, LOW}),
                        ({"all": "1"}, EXPLORE | {FEW}), ({"list": "heist"}, {NEXT, THIRD, KOREAN, LOW}),
                        ({"list": "top"}, EXPLORE), ({"list": "indian"}, set()), ({"min": "x"}, EXPLORE)):
            with self.subTest(q=q):
                self.assertEqual(set(ids(self.explore(**q))), want)

    def test_where_services(self):
        self.assertEqual(ids(self.explore(where="services")), [])               # none picked
        server._services[:] = ["Netflix"]
        out = self.explore(where="services")
        self.assertEqual(ids(out), [NEXT])
        self.assertEqual(out["items"][0]["mine"], ["Netflix"])

    def test_sorts(self):
        self.assertEqual(ids(self.explore(sort="votes")), [DUNE, NEXT, DUNE84, THIRD, KOREAN, LOW])
        self.assertEqual(ids(self.explore(sort="rating")), [DUNE, KOREAN, NEXT, THIRD, LOW, DUNE84])
        self.assertEqual(ids(self.explore(sort="new")), [DUNE, NEXT, KOREAN, LOW, THIRD, DUNE84])
        self.assertEqual(ids(self.explore(sort="bad; DROP")), ids(self.explore(sort="imdb")))

    def test_pages_follow_the_first_order(self):
        first = self.explore(sort="votes", limit="2")
        self.assertEqual((ids(first), first["next"], first["more"]), ([DUNE, NEXT], 2, True))
        catalog.db().execute("INSERT INTO marks(id, list, at) VALUES(?, 'hidden', 3)", (DUNE84,))
        catalog.db().commit()
        second = self.explore(sort="votes", limit="2", offset="2", snap=first["snap"])
        self.assertEqual((ids(second), second["next"], second["snap"]), ([THIRD], 4, first["snap"]))      # hidden since: left out
        last = self.explore(sort="votes", limit="2", offset="4", snap=first["snap"])
        self.assertEqual((ids(last), last["more"]), ([KOREAN, LOW], False))


class Picks(Base):
    def picks(self, **q):
        return server.get_picks({k: [v] for k, v in q.items()})

    def test_films_like_the_loved_one(self):
        out = self.picks()
        self.assertEqual(set(ids(out)), {NEXT, THIRD, KOREAN})                  # not home, hidden, seen, or under 7
        self.assertEqual(ids(out)[0], NEXT)
        why = out["items"][0]["why"]
        self.assertEqual((why["seed"], why["seed_title"]), (LOVED, "Old Vault"))
        self.assertIn("dir. Ann Lee", why["shared"])
        self.assertTrue(0 < why["match"] <= 100)
        self.assertEqual([f["id"] for f in out["loved"]], [LOVED])
        self.assertEqual((out["total"], out["next"]), (3, 3))

    def test_filters(self):
        for q, want in (({"min": "7.5"}, {NEXT, KOREAN}), ({"min": "6"}, {NEXT, THIRD, KOREAN, LOW}),
                        ({"lang": "ko"}, {KOREAN}), ({"lang": "en"}, {NEXT, THIRD}), ({"genre": "Drama"}, {THIRD}),
                        ({"where": "services"}, set())):
            with self.subTest(q=q):
                self.assertEqual(set(ids(self.picks(**q))), want)

    def test_next_page_skips_a_film_marked_since(self):
        first = self.picks(limit="1")
        rest = [i for i in ids(self.picks()) if i != NEXT]
        catalog.db().execute("INSERT INTO marks(id, list, at) VALUES(?, 'watchlist', 3)", (rest[0],))
        catalog.db().commit()
        second = self.picks(limit="5", offset="1", snap=first["snap"])
        self.assertEqual((ids(first), ids(second), second["next"]), ([NEXT], rest[1:], 3))

    def test_nothing_loved(self):
        catalog.db().execute("DELETE FROM marks")
        catalog.db().commit()
        recommend.changed("marks")
        out = self.picks()
        self.assertEqual((out["items"], out["loved"], out["total"]), ([], [], 0))


class Search(Base):
    def search(self, text):
        return server.get_search({"q": [text]})

    def test_title(self):
        self.assertEqual(ids(self.search("dune")), [DUNE, DUNE84])              # most votes first
        self.assertEqual(ids(self.search("  DUNE 1984 ")), [DUNE84])
        self.assertEqual(ids(self.search("dune 1999")), [])

    def test_a_film_at_home_is_marked(self):
        film = self.search("home vault")["items"][0]
        self.assertEqual((film["id"], film["lib"], film["play"]), (HOME, "library", "http://jf/home"))

    def test_short_or_missing_text(self):
        for q in ({}, {"q": [""]}, {"q": ["d"]}):
            with self.subTest(q=q):
                self.assertEqual(server.get_search(q), {"items": [], "people": []})

    def test_people(self):
        self.assertEqual([p["name"] for p in self.search("ann lee")["people"]], ["Ann Lee"])

    def test_quotes_are_only_text(self):
        self.assertEqual(ids(self.search("dune' OR '1'='1")), [])


class Movie(Base):
    def test_full_answer(self):
        film = server.get_movie(NEXT)
        self.assertEqual((film["title"], film["directors"], film["keywords"]), ("New Vault", ["Ann Lee"], ["heist", "vault"]))
        self.assertEqual((film["fit"]["kind"], film["fit"]["name"]), ("director", "Ann Lee"))
        self.assertEqual([f["id"] for f in film["fit"]["films"]], [LOVED])
        like = {f["id"] for f in film["like"]}
        self.assertTrue(like and like <= {THIRD, KOREAN, LOW}, like)

    def test_unknown(self):
        self.assertIsNone(server.get_movie(MISSING))

    def test_unfilled_film_is_filled_first(self):
        def fill(film_id):
            catalog.db().execute("UPDATE movies SET overview = 'Now known', filled = ? WHERE id = ?", (time.time(), film_id))
            catalog.db().commit()
            return True
        with mock.patch.object(catalog, "fill", side_effect=fill) as called:
            film = server.get_movie(BLANK)
            server.get_movie(BLANK)
        called.assert_called_once_with(BLANK)
        self.assertEqual((film["overview"], film["filled"]), ("Now known", True))

    def test_fill_error_still_answers(self):
        with mock.patch.object(catalog, "fill", side_effect=RuntimeError("TMDb down")), self.assertLogs(server.log, "WARNING"):
            film = server.get_movie(BLANK)
        self.assertEqual((film["title"], film["filled"]), ("Blank Page", False))


class Match(Base):
    def match(self, text):
        code, out = server.post_match({"text": text})
        self.assertEqual(code, 200)
        return [(i["line"], i["film"] and i["film"]["id"]) for i in out["items"]]

    def test_lines(self):
        self.assertEqual(self.match("Dune (1984)\n\n  new vault \r\nNo Such Film\nDune [2021]"),
                         [("Dune (1984)", DUNE84), ("new vault", NEXT), ("No Such Film", None), ("Dune [2021]", DUNE)])

    def test_no_text(self):
        self.assertEqual(self.match(""), [])
        self.assertEqual(server.post_match({}), (200, {"items": []}))

    def test_at_most_60_lines(self):
        self.assertEqual(len(self.match("\n".join(["zz"] * 70))), 60)


class _Server(ThreadingHTTPServer):
    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            Base._close()           # this thread's own database connection


class Http(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.httpd = _Server(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(5)
        super().tearDownClass()

    def ask(self, method, path, body=None, host="127.0.0.1:8089", **headers):
        """(status, headers, body) of one request; host=None sends no Host header."""
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            headers = {k.replace("_", "-"): v for k, v in headers.items()}
            if host is not None:
                headers["Host"] = host
            if body is not None:
                headers.setdefault("Content-Length", str(len(body)))
            for k, v in headers.items():
                conn.putheader(k, v)
            conn.endheaders(body)
            res = conn.getresponse()
            return res.status, res.headers, res.read()
        finally:
            conn.close()

    def post(self, path, body, **headers):
        if not isinstance(body, (bytes, type(None))):
            body = json.dumps(body).encode()
        code, _, out = self.ask("POST", path, body, **{"X_Movies": "1", **headers})
        return code, json.loads(out)

    def marks(self):
        return {r["id"]: r["list"] for r in catalog.db().execute("SELECT id, list FROM marks")}

    def test_unknown_host_is_421(self):
        for method, path in (("GET", "/"), ("GET", "/api/ping"), ("POST", "/api/mark"), ("OPTIONS", "/api/mark")):
            for host in ("rebind.example:8089", None):
                with self.subTest(method=method, path=path, host=host):
                    code, _, out = self.ask(method, path, host=host, X_Movies="1")
                    self.assertEqual((code, json.loads(out)), (421, {"error": "unknown host"}))

    def test_get_answers(self):
        self.assertEqual(json.loads(self.ask("GET", "/api/ping")[2]), {"ok": True})
        for path, want in (("/api/explore?sort=votes&limit=1", [DUNE]), ("/api/picks?lang=ko", [KOREAN]),
                           ("/api/search?q=dune+1984", [DUNE84]), ("/api/marks?list=hidden", [HIDDEN])):
            with self.subTest(path=path):
                code, headers, out = self.ask("GET", path)
                self.assertEqual((code, headers["Content-Type"], ids(json.loads(out))), (200, "application/json", want))
        for path in ("/api/status", "/api/settings", "/api/shelf", "/api/taste"):
            with self.subTest(path=path):
                self.assertEqual(self.ask("GET", path)[0], 200)

    def test_get_movie(self):
        code, _, out = self.ask("GET", f"/api/movie/{NEXT}")
        self.assertEqual((code, json.loads(out)["title"]), (200, "New Vault"))
        code, _, out = self.ask("GET", f"/api/movie/{MISSING}")
        self.assertEqual((code, json.loads(out)), (404, {"error": "not in the catalogue"}))

    def test_get_unknown_paths(self):
        for path in ("/nope", "/api/", "/api/movie/abc", f"/api/movie/{NEXT}/x", "/../server.py", "/%2e%2e/server.py"):
            with self.subTest(path=path):
                code, _, out = self.ask("GET", path)
                self.assertEqual((code, json.loads(out)), (404, {"error": "not found"}))

    def test_page_headers(self):
        code, headers, out = self.ask("GET", "/")
        self.assertEqual((code, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual((headers["X-Content-Type-Options"], headers["Cache-Control"]), ("nosniff", "no-cache"))
        self.assertEqual(int(headers["Content-Length"]), len(out))
        self.assertIsNone(headers["Access-Control-Allow-Origin"])

    def test_etag_304(self):
        for path in ("/", f"/api/movie/{NEXT}"):
            with self.subTest(path=path):
                code, headers, _ = self.ask("GET", path)
                etag = headers["ETag"]
                self.assertEqual(code, 200)
                code, headers, out = self.ask("GET", path, If_None_Match=etag)
                self.assertEqual((code, headers["ETag"], out), (304, etag, b""))
                self.assertEqual(self.ask("GET", path, If_None_Match='"old"')[0], 200)

    def test_etag_changes_with_the_answer(self):
        path = f"/api/movie/{NEXT}"
        etag = self.ask("GET", path)[1]["ETag"]
        self.assertEqual(self.post("/api/mark", {"id": NEXT, "list": "watchlist"})[0], 200)
        code, headers, out = self.ask("GET", path, If_None_Match=etag)
        self.assertEqual((code, json.loads(out)["mark"]), (200, "watchlist"))
        self.assertNotEqual(headers["ETag"], etag)

    def test_errors_have_no_etag(self):
        self.assertIsNone(self.ask("GET", "/nope")[1]["ETag"])

    def test_head(self):
        code, headers, out = self.ask("HEAD", "/api/ping")
        self.assertEqual((code, out, headers["Content-Length"]), (200, b"", str(len(b'{"ok": true}'))))

    def test_get_error_is_500_without_details(self):
        with mock.patch.object(server, "get_status", side_effect=RuntimeError("private")), self.assertLogs(server.log, "ERROR"):
            code, _, out = self.ask("GET", "/api/status")
        self.assertEqual((code, json.loads(out)), (500, {"error": "server error"}))

    def test_post_without_x_movies_is_403(self):
        body = json.dumps({"id": NEXT, "list": "hidden"}).encode()
        before = self.marks()
        for headers in ({}, {"X_Movies": "0"}, {"X_Movies": ""}):
            with self.subTest(headers=headers):
                code, _, out = self.ask("POST", "/api/mark", body, **headers)
                self.assertEqual((code, json.loads(out)), (403, {"error": "missing X-Movies header"}))
        self.assertEqual(self.marks(), before)

    def test_post_bad_body_is_400(self):
        for body in (None, b"", b"{", b"not json", b"\xff\xfe\xff", b"[]", b'"text"', b"null", b"1"):
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/mark", body), (400, {"error": "bad body"}))
        for length in ("0", "-1", "abc", "32769"):
            with self.subTest(length=length):
                self.assertEqual(self.post("/api/mark", None, Content_Length=length), (400, {"error": "bad body"}))

    def test_post_largest_body(self):
        body = json.dumps({"text": "Dune"}).encode()
        code, out = self.post("/api/match", body + b" " * (32768 - len(body)))
        self.assertEqual((code, out["items"][0]["film"]["id"]), (200, DUNE))

    def test_post_unknown_path(self):
        for path in ("/api/nope", "/api/picks", "/api/mark?x=1", "/"):
            with self.subTest(path=path):
                self.assertEqual(self.post(path, {}), (404, {"error": "not found"}))

    def test_post_mark(self):
        code, out = self.post("/api/mark", {"id": NEXT, "list": "watchlist"})
        self.assertEqual((code, out["mark"], self.marks()[NEXT]), (200, "watchlist", "watchlist"))
        self.assertEqual(self.post("/api/mark", {"id": NEXT, "list": "liked"})[0], 400)
        self.assertEqual(self.post("/api/mark", {"id": MISSING, "list": "seen"})[0], 404)

    def test_post_error_is_500_without_details(self):
        with mock.patch.object(server, "post_match", side_effect=RuntimeError("private")), self.assertLogs(server.log, "ERROR"):
            self.assertEqual(self.post("/api/match", {"text": "x"}), (500, {"error": "server error"}))

    def test_cors(self):
        own, other = "http://127.0.0.1:8089", "http://192.168.0.50"
        code, headers, _ = self.ask("OPTIONS", "/api/mark", Origin=own)
        self.assertEqual((code, headers["Access-Control-Allow-Origin"]), (204, own))
        code, headers, _ = self.ask("OPTIONS", "/api/mark", Origin=other)
        self.assertEqual((code, headers["Access-Control-Allow-Origin"]), (403, None))
        self.assertIsNone(self.ask("GET", "/api/ping", Origin=other)[1]["Access-Control-Allow-Origin"])


if __name__ == "__main__":
    unittest.main()
