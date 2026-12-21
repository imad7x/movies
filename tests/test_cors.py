"""Unit tests for the CORS origin check in app/server.py (Handler._own_origin).

Stdlib unittest only, no network, no server: the method is called on a stand-in object that only carries request
headers. Only the page this server sent itself (Origin = Host) gets CORS headers.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(prefix="movies-cors-test-"), "movies.db"))

import server  # noqa: E402

LAB = "192.168.0.10:8089"


class _Req:
    """Stand-in for the request handler: just the headers _own_origin reads."""

    def __init__(self, origin, host):
        self.headers = {k: v for k, v in (("Origin", origin), ("Host", host)) if v is not None}


def allowed(origin, host=LAB):
    return server.Handler._own_origin(_Req(origin, host))


class OwnOrigin(unittest.TestCase):
    def test_own_page(self):
        self.assertTrue(allowed("http://192.168.0.10:8089"))
        self.assertTrue(allowed("http://localhost:8089", "localhost:8089"))

    def test_own_name(self):
        with mock.patch.object(server, "ALLOWED_HOSTS", {"movies.lan"}):
            self.assertTrue(allowed("http://movies.lan:8089", "movies.lan:8089"))
            self.assertFalse(allowed("http://movies.lan:8089"))

    def test_name_not_allowed(self):
        self.assertFalse(allowed("http://rebind.example:8089", "rebind.example:8089"))

    def test_everyone_else_is_refused(self):
        for origin in ("http://192.168.0.50", "http://192.168.0.10", "http://192.168.0.10:8086", "http://127.0.0.1:8089",
                       "http://localhost:5173", "http://8.8.8.8", "https://evil.example.com", "null", "file://", "", None,
                       "http://[bad"):
            with self.subTest(origin=origin):
                self.assertFalse(allowed(origin))


if __name__ == "__main__":
    unittest.main()
