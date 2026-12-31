"""Regression tests: bare JWTs, bare proxy credentials and prefixed secret
names must not survive log/diagnostic redaction.

Stdlib-only (unittest), importing app.logging_setup directly.
"""
import unittest

from app.logging_setup import sanitize_for_export, sanitize_log_text

FAKE = "fake-value-123456"


class BareCredentialRedactionTest(unittest.TestCase):
    def test_bare_jwt_redacted(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0." + FAKE
        out = sanitize_log_text(f"upstream rejected {jwt} retry")
        self.assertNotIn(FAKE, out)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", out)

    def test_bare_proxy_credentials_redacted(self):
        for text in (
            f"proxy proxyuser:{FAKE}@proxy.example.com:8080 failed",
            f"proxy 203.0.113.7:8080:proxyuser:{FAKE} failed",
        ):
            with self.subTest(text=text):
                out = sanitize_for_export(text)
                self.assertNotIn(FAKE, out)
                self.assertNotIn("proxyuser", out)

    def test_prefixed_secret_assignments_redacted(self):
        for name in ("client_secret", "id_token", "csrf_token", "private_key"):
            with self.subTest(name=name):
                out = sanitize_log_text(f"config {name}={FAKE} end")
                self.assertNotIn(FAKE, out)

    def test_sensitive_query_keys_redacted(self):
        url = (
            "https://example.com/cb?client_secret=" + FAKE
            + "&id_token=" + FAKE + "&csrf=" + FAKE + "&ok=1"
        )
        out = sanitize_for_export(url)
        self.assertNotIn(FAKE, out)
        self.assertIn("ok=1", out)

    def test_ordinary_text_survives(self):
        text = "meeting at 12:30:45, see https://example.com/path?page=2"
        self.assertEqual(sanitize_log_text(text), text)


if __name__ == "__main__":
    unittest.main()
