"""Unit tests for the CORS origin check in app/server.py (Handler._is_lan_origin, card t121).

Stdlib unittest only, no network, no server: the method is called on a stand-in object that only
carries request headers. Only LAN/loopback origins (or the server's own Host) get CORS headers;
public IPs, "null", odd schemes and a missing Origin are refused.
Run: python3 -m unittest discover -s /docker/movies/tests
"""

import os
import sys
import tempfile
import unittest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.abspath(APP))
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(prefix="movies-cors-test-"), "movies.db"))

import server  # noqa: E402


class _Req:
    """Stand-in for the request handler: just the headers _is_lan_origin reads."""

    def __init__(self, origin=None, host="192.168.0.10:8089"):
        self.headers = {}
        if origin is not None:
            self.headers["Origin"] = origin
        if host is not None:
            self.headers["Host"] = host


def allowed(origin, host="192.168.0.10:8089"):
    return server.Handler._is_lan_origin(_Req(origin, host))


class LanOriginAllowed(unittest.TestCase):
    def test_private_ipv4(self):
        for origin in ("http://192.168.0.10:8089", "http://192.168.1.50", "http://10.0.0.5:3000",
                       "https://172.16.4.2"):
            with self.subTest(origin=origin):
                self.assertTrue(allowed(origin))

    def test_loopback_and_localhost(self):
        for origin in ("http://127.0.0.1:8089", "http://localhost:5173", "http://[::1]:8089"):
            with self.subTest(origin=origin):
                self.assertTrue(allowed(origin))

    def test_ipv4_mapped_private(self):
        self.assertTrue(allowed("http://[::ffff:192.168.0.10]:8089"))

    def test_own_host_name(self):
        # A name in ALLOWED_HOSTS matching this request's Host is the app's own page.
        old = set(server.ALLOWED_HOSTS)
        server.ALLOWED_HOSTS.add("movies.lan")
        try:
            self.assertTrue(allowed("http://movies.lan:8089", host="movies.lan:8089"))
            # Same name but the Host differs: not the own origin, and not an IP.
            self.assertFalse(allowed("http://movies.lan:8089", host="192.168.0.10:8089"))
        finally:
            server.ALLOWED_HOSTS.clear()
            server.ALLOWED_HOSTS.update(old)


class OriginRefused(unittest.TestCase):
    def test_public_ip(self):
        for origin in ("http://8.8.8.8", "https://1.1.1.1:443", "http://[2606:4700::1111]",
                       "http://[::ffff:8.8.8.8]"):
            with self.subTest(origin=origin):
                self.assertFalse(allowed(origin))

    def test_null_origin(self):
        self.assertFalse(allowed("null"))

    def test_no_origin_header(self):
        self.assertFalse(allowed(None))
        self.assertFalse(allowed(""))

    def test_public_hostname(self):
        self.assertFalse(allowed("https://evil.example.com"))

    def test_unspecified_address(self):
        self.assertFalse(allowed("http://0.0.0.0:8089"))

    def test_bad_scheme(self):
        for origin in ("file://", "ftp://192.168.0.10", "chrome-extension://abcdef"):
            with self.subTest(origin=origin):
                self.assertFalse(allowed(origin))


if __name__ == "__main__":
    unittest.main()
