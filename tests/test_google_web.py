import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from fastapi import HTTPException
from src.backend import google_web

class GoogleWebTests(unittest.TestCase):
    def test_redirect_and_reject_wrong_state(self):
        req = Mock(cookies={})
        req.url_for.return_value = "http://127.0.0.1:54141/auth/google/callback"
        with patch.object(google_web, "config", return_value={"client_id": "demo"}):
            start = google_web.begin(req)
        params = parse_qs(urlsplit(start.headers["location"]).query)
        self.assertEqual(params["redirect_uri"], [req.url_for.return_value])
        self.assertIn("openid", params["scope"][0].split())
        with self.assertRaises(HTTPException) as caught:
            google_web.google_callback(req, state="other", code="x")
        self.assertEqual(caught.exception.status_code, 400)

    def test_connect_requires_existing_session(self):
        with patch.object(google_web, "config", return_value={"client_id": "demo"}):
            with self.assertRaises(HTTPException) as caught:
                google_web.begin(Mock(cookies={}), connect=True)
        self.assertEqual(caught.exception.status_code, 401)
