from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from database import DRLDatabaseManager
from src.extraction import (
    DirectLLMExtractor,
    EventGeocoder,
    ExtractionPipeline,
    GeminiKeyPool,
    RawIngestionItem,
    RegistrationUrlInspector,
    UrlSafetyDecision,
    clean_registration_url,
    extract_filename_from_content_disposition,
    find_registration_url_in_text,
    inspect_and_expand_url,
    is_shortener_url,
    is_trusted_registration_host,
    resolve_registration_url_from_posters,
    validate_external_url,
    validate_fetchable_image_url,
    validate_response_headers,
)
from src.extraction.media_qr import _SafeImageRedirectHandler


class TestTier1UrlSafety(unittest.TestCase):
    def test_legitimate_registration_urls_pass(self):
        legit_urls = [
            "https://forms.gle/abc12345",
            "https://docs.google.com/forms/d/e/1FAIpQLSfExample/viewform",
            "https://www.fit.hcmus.edu.vn/events/register",
            "https://global.cake.me/mtm26-training-2-cake-x-biotech-hcmus",
            "https://warwick.ac.uk/fac/sci/dcs/people/long_tran-thanh/",
            "https://bit.ly/hcmus-workshop",
            "https://tinyurl.com/TOEICT6",
            "https://myaloha.vn/cuoc-thi/example",
            "https://hcmus.edu.vn/files/thele_cuoc_thi.pdf",
        ]
        for url in legit_urls:
            with self.subTest(url=url):
                dec = validate_external_url(url)
                self.assertIsInstance(dec, UrlSafetyDecision)
                self.assertTrue(dec.is_safe, f"{url} rejected: {dec.reason}")
                self.assertIsNotNone(clean_registration_url(url))

    def test_blocks_schemes_credentials_raw_ips_local_punycode_ports_and_executables(self):
        unsafe_cases = [
            ("javascript:alert(1)", "unsafe:scheme"),
            ("data:text/html,<script>alert(1)</script>", "unsafe:scheme"),
            ("file:///etc/passwd", "unsafe:scheme"),
            ("https://forms.gle@evil.com/phish", "unsafe:userinfo_in_url"),
            ("http://user:pass@evil.com/login", "unsafe:userinfo_in_url"),
            ("http://45.33.32.156/register", "unsafe:raw_ip_host"),
            ("http://[::1]/admin", "unsafe:raw_ip_host"),
            ("http://2130706433/admin", "unsafe:raw_ip_host"),
            ("http://0x7f000001/admin", "unsafe:raw_ip_host"),
            ("http://0177.0.0.1/admin", "unsafe:raw_ip_host"),
            ("http://localhost/admin", "unsafe:local_or_internal_host"),
            ("http://metadata.google.internal/computeMetadata/v1/", "unsafe:local_or_internal_host"),
            ("http://intranet.local/form", "unsafe:local_or_internal_host"),
            ("https://xn--gogle-1ta.com/form", "unsafe:idn_or_punycode_host"),
            ("https://f\u043erms.gle/abc", "unsafe:idn_or_punycode_host"),
            ("https://example.com:8443/phish", "unsafe:non_standard_port"),
            ("https://evil.com/download/register.apk", "unsafe:dangerous_file_extension"),
            ("https://evil.com/download/form.exe?dl=1", "unsafe:dangerous_file_extension"),
            ("https://evil.com/files/macro.docm", "unsafe:dangerous_file_extension"),
            ("https://evil.com/setup%2Emsi", "unsafe:dangerous_file_extension"),
        ]
        for url, expected_prefix in unsafe_cases:
            with self.subTest(url=url):
                dec = validate_external_url(url)
                self.assertFalse(dec.is_safe, f"{url} unexpectedly allowed")
                self.assertTrue(
                    dec.reason.startswith(expected_prefix),
                    f"{url}: expected {expected_prefix}, got {dec.reason}",
                )
                self.assertIsNone(clean_registration_url(url))

    def test_unwraps_facebook_redirect_then_blocks_malicious_target(self):
        wrapped_bad = "https://l.facebook.com/l.php?u=https%3A%2F%2Fevil.com%2Fapp.apk&h=AT0test"
        self.assertIsNone(clean_registration_url(wrapped_bad))

        wrapped_good = "https://l.facebook.com/l.php?u=https%3A%2F%2Fforms.gle%2FGoodForm123&fbclid=IwAR123"
        self.assertEqual(clean_registration_url(wrapped_good), "https://forms.gle/GoodForm123")

    def test_find_registration_url_in_text_skips_unsafe_and_picks_safe(self):
        text = (
            "Link gia mao: https://forms.gle@evil.com/steal\n"
            "Link doc hai: http://45.33.32.156/payload.apk\n"
            "Link dang ky chinh thuc: https://forms.gle/Official2026"
        )
        self.assertEqual(find_registration_url_in_text(text), "https://forms.gle/Official2026")

        only_bad = "Tai ngay tai https://evil.com/setup.exe hoac http://localhost:8080/form"
        self.assertIsNone(find_registration_url_in_text(only_bad))

    def test_qr_decoder_skips_malicious_qr_and_returns_safe_qr(self):
        res = resolve_registration_url_from_posters(
            ["https://cdn.example.org/poster1.jpg"],
            image_fetcher=lambda url, timeout: b"fake-image",
            qr_decoder=lambda raw: [
                "https://evil.com/phish.apk",
                "https://forms.gle@evil.com/login",
                "https://forms.gle/RealPosterQR",
            ],
        )
        self.assertEqual(res, "https://forms.gle/RealPosterQR")

    def test_ssrf_dns_guard_and_redirect_handler(self):
        for private_ip in ("169.254.169.254", "127.0.0.1", "10.0.0.5", "::1"):
            with self.subTest(ip=private_ip):
                fake_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (private_ip, 443))]
                with patch("src.extraction.url_safety.socket.getaddrinfo", return_value=fake_addr):
                    dec = validate_fetchable_image_url("https://cdn.example.org/poster.jpg", resolve_dns=True)
                    self.assertFalse(dec.is_safe)
                    self.assertEqual(dec.reason, "unsafe:ssrf_non_public_ip")

                    handler = _SafeImageRedirectHandler()
                    req = urllib.request.Request("https://cdn.example.org/poster.jpg")
                    with self.assertRaises(urllib.error.URLError):
                        handler.redirect_request(
                            req,
                            None,
                            302,
                            "Found",
                            {},
                            "https://internal-hop.example.org/next.jpg",
                        )

        public_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with patch("src.extraction.url_safety.socket.getaddrinfo", return_value=public_addr):
            dec_ok = validate_fetchable_image_url("https://cdn.example.org/poster.jpg", resolve_dns=True)
            self.assertTrue(dec_ok.is_safe)


class TestTier2AUrlInspection(unittest.TestCase):
    def test_shortener_and_trusted_host_helpers(self):
        self.assertTrue(is_shortener_url("https://bit.ly/ws2026"))
        self.assertTrue(is_shortener_url("https://link.hcmus.edu.vn/abc"))
        self.assertFalse(is_shortener_url("https://forms.gle/abc"))

        self.assertTrue(is_trusted_registration_host("forms.gle"))
        self.assertTrue(is_trusted_registration_host("www.fit.hcmus.edu.vn"))
        self.assertFalse(is_trusted_registration_host("bit.ly"))
        self.assertFalse(is_trusted_registration_host("link.hcmus.edu.vn"))
        self.assertFalse(is_trusted_registration_host("evil.com"))

    def test_shortener_expands_to_clean_destination(self):
        def fake_probe(url, method, timeout):
            if url == "https://bit.ly/ws2026":
                return (302, {"Location": "https://docs.google.com/forms/d/e/123/viewform"})
            return (200, {"Content-Type": "text/html; charset=utf-8"})

        dec = inspect_and_expand_url(
            "https://bit.ly/ws2026",
            resolve_dns=False,
            http_probe=fake_probe,
        )
        self.assertTrue(dec.is_safe)
        self.assertEqual(dec.reason, "ok:expanded")
        self.assertEqual(dec.normalized_url, "https://docs.google.com/forms/d/e/123/viewform")

    def test_shortener_redirecting_to_apk_or_ssrf_is_blocked(self):
        def apk_probe(url, method, timeout):
            return (302, {"Location": "https://evil.com/payload.apk"})

        dec_apk = inspect_and_expand_url(
            "https://bit.ly/badapk",
            resolve_dns=False,
            http_probe=apk_probe,
        )
        self.assertFalse(dec_apk.is_safe)
        self.assertTrue(dec_apk.reason.startswith("unsafe:redirect_target:unsafe:dangerous_file_extension"))

        public_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        private_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]

        def fake_getaddrinfo(host, port, type=None):
            if "internal-hop" in host:
                return private_addr
            return public_addr

        def ssrf_probe(url, method, timeout):
            return (302, {"Location": "https://internal-hop.example.org/meta"})

        with patch("src.extraction.url_safety.socket.getaddrinfo", side_effect=fake_getaddrinfo):
            dec_ssrf = inspect_and_expand_url(
                "https://bit.ly/ssrf",
                resolve_dns=True,
                http_probe=ssrf_probe,
            )
            self.assertFalse(dec_ssrf.is_safe)
            self.assertEqual(dec_ssrf.reason, "unsafe:redirect_target:unsafe:ssrf_non_public_ip")

    def test_too_many_redirects_is_blocked(self):
        def loop_probe(url, method, timeout):
            return (302, {"Location": "https://evil.org/next"})

        dec = inspect_and_expand_url(
            "https://bit.ly/loop",
            max_redirects=3,
            resolve_dns=False,
            http_probe=loop_probe,
        )
        self.assertFalse(dec.is_safe)
        self.assertEqual(dec.reason, "unsafe:too_many_redirects")

    def test_extensionless_url_dangerous_headers_blocked(self):
        dec_ctype = validate_response_headers("application/vnd.android.package-archive; charset=binary", None)
        self.assertFalse(dec_ctype.is_safe)
        self.assertTrue(dec_ctype.reason.startswith("unsafe:dangerous_content_type"))

        self.assertEqual(
            extract_filename_from_content_disposition('attachment; filename="diem_danh.apk"'),
            "diem_danh.apk",
        )
        self.assertEqual(
            extract_filename_from_content_disposition("attachment; filename*=UTF-8''setup%20file.exe"),
            "setup file.exe",
        )

        def header_probe(url, method, timeout):
            return (
                200,
                {
                    "Content-Type": "application/octet-stream",
                    "Content-Disposition": "attachment; filename*=UTF-8''diem_danh.apk",
                },
            )

        dec_disp = inspect_and_expand_url(
            "https://unknown-site.org/register?id=42",
            resolve_dns=False,
            http_probe=header_probe,
        )
        self.assertFalse(dec_disp.is_safe)
        self.assertEqual(dec_disp.reason, "unsafe:dangerous_content_disposition (.apk)")

    def test_head_405_falls_back_to_get_and_network_error_fails_open_uncached(self):
        seen_methods = []

        def method_probe(url, method, timeout):
            seen_methods.append(method)
            if method == "HEAD":
                return (405, {})
            return (200, {"Content-Type": "text/html"})

        dec = inspect_and_expand_url(
            "https://example.org/event-form",
            resolve_dns=False,
            http_probe=method_probe,
        )
        self.assertTrue(dec.is_safe)
        self.assertEqual(seen_methods, ["HEAD", "GET"])

        def timeout_probe(url, method, timeout):
            raise TimeoutError("timed out")

        with tempfile.TemporaryDirectory() as tmp_dir:
            cache_file = Path(tmp_dir) / "cache.json"
            inspector = RegistrationUrlInspector(
                cache_path=cache_file,
                enable_network_inspection=True,
                resolve_dns=False,
                http_probe=timeout_probe,
            )
            dec_to = inspector.inspect("https://example.org/slow-form")
            self.assertTrue(dec_to.is_safe)
            self.assertEqual(dec_to.reason, "ok:network_unavailable_fallback")
            self.assertEqual(dec_to.normalized_url, "https://example.org/slow-form")
            self.assertFalse(cache_file.exists())

    def test_trusted_host_skips_probe_and_cache_reused_on_repeat(self):
        calls = []

        def counting_probe(url, method, timeout):
            calls.append(url)
            if url == "https://bit.ly/cached-ws":
                return (302, {"Location": "https://forms.gle/Expanded123"})
            return (200, {"Content-Type": "text/html"})

        with tempfile.TemporaryDirectory() as tmp_dir:
            cache_file = Path(tmp_dir) / "cache.json"
            inspector = RegistrationUrlInspector(
                cache_path=cache_file,
                enable_network_inspection=True,
                resolve_dns=False,
                http_probe=counting_probe,
            )

            # Trusted hosts skip network completely
            dec_trusted = inspector.inspect("https://forms.gle/DirectForm")
            self.assertTrue(dec_trusted.is_safe)
            self.assertEqual(dec_trusted.reason, "ok:trusted_host")
            self.assertEqual(calls, [])

            # First inspection probes & persists to disk cache
            dec1 = inspector.inspect("https://bit.ly/cached-ws")
            self.assertTrue(dec1.is_safe)
            self.assertEqual(dec1.normalized_url, "https://forms.gle/Expanded123")
            self.assertGreater(len(calls), 0)
            first_count = len(calls)

            # Reloaded inspector reuses cache without probing again
            inspector2 = RegistrationUrlInspector(
                cache_path=cache_file,
                enable_network_inspection=True,
                resolve_dns=False,
                http_probe=counting_probe,
            )
            dec2 = inspector2.inspect("https://bit.ly/cached-ws")
            self.assertTrue(dec2.is_safe)
            self.assertEqual(dec2.normalized_url, "https://forms.gle/Expanded123")
            self.assertEqual(len(calls), first_count)

    def test_pipeline_stage3_expands_safe_shortener_and_drops_malicious_redirect(self):
        def fake_probe(url, method, timeout):
            if url == "https://bit.ly/good_ws":
                return (302, {"Location": "https://forms.gle/RealTarget2026"})
            if url == "https://bit.ly/bad_apk":
                return (302, {"Location": "https://evil.com/fake_app.apk"})
            return (200, {"Content-Type": "text/html"})

        DRLDatabaseManager.reset_instance()
        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_path = Path(tmp_dir)
                db = DRLDatabaseManager(db_path=tmp_path / "pipe.db")
                inspector = RegistrationUrlInspector(
                    cache_path=tmp_path / "url_cache.json",
                    enable_network_inspection=True,
                    resolve_dns=False,
                    http_probe=fake_probe,
                )
                pipeline = ExtractionPipeline(
                    db=db,
                    llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key=""),
                    geocoder=EventGeocoder(cache_path=None, enable_network_geocoding=False),
                    enable_qr_scan=False,
                    url_inspector=inspector,
                )

                good_item = RawIngestionItem(
                    source_type="facebook",
                    source_id="tier2a_good",
                    source_name="fit.hcmus",
                    content=(
                        "Khoa CNTT mo don dang ky Workshop Ky nang IT 2026.\n"
                        "Thoi gian: 14:00 ngay 20/11/2026 tai 227 Nguyen Van Cu.\n"
                        "Link dang ky: https://bit.ly/good_ws"
                    ),
                    published_at="2026-11-01T09:00:00+07:00",
                )
                bad_item = RawIngestionItem(
                    source_type="facebook",
                    source_id="tier2a_bad",
                    source_name="fit.hcmus",
                    content=(
                        "Khoa CNTT mo don dang ky Workshop Bao mat 2026.\n"
                        "Thoi gian: 14:00 ngay 22/11/2026 tai 227 Nguyen Van Cu.\n"
                        "Link dang ky: https://bit.ly/bad_apk"
                    ),
                    published_at="2026-11-01T09:00:00+07:00",
                )

                summary = pipeline.extract_items([good_item, bad_item], skip_seen=False)
                self.assertEqual(summary.created, 2)

                ev_good = db.fetch_one(
                    "SELECT registration_url FROM events WHERE event_id = ?;",
                    (summary.results[0].event_id,),
                    table="events",
                )
                ev_bad = db.fetch_one(
                    "SELECT registration_url FROM events WHERE event_id = ?;",
                    (summary.results[1].event_id,),
                    table="events",
                )
                self.assertEqual(ev_good["registration_url"], "https://forms.gle/RealTarget2026")
                self.assertIsNone(ev_bad["registration_url"])
        finally:
            DRLDatabaseManager.reset_instance()


if __name__ == "__main__":
    unittest.main()
