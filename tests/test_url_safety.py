import socket
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from src.extraction import (
    UrlSafetyDecision,
    clean_registration_url,
    find_registration_url_in_text,
    resolve_registration_url_from_posters,
    validate_external_url,
    validate_fetchable_image_url,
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


if __name__ == "__main__":
    unittest.main()
