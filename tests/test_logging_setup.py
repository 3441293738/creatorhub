"""Regression tests for app.logging_setup redaction.

Stdlib-only (unittest) so they run without the desktop dependency set:
``python -m unittest discover -s tests`` from the repo root.
"""
import unittest

from app.logging_setup import sanitize_for_export, sanitize_log_text


class HeaderRedactionTest(unittest.TestCase):
    def test_multi_cookie_header_fully_redacted(self):
        # A Cookie header is many ``name=value`` pairs separated by ``;``.
        # Stopping at the first ``;`` left the session cookies behind,
        # and they rode along in the exported diagnostic zip.
        line = (
            "Cookie: theme=dark; sessionid_ss=SECRET1; "
            "sid_guard=SECRET2; uid_tt=SECRET3; ttwid=SECRET4"
        )
        out = sanitize_for_export(line)
        for secret in ("SECRET1", "SECRET2", "SECRET3", "SECRET4"):
            self.assertNotIn(secret, out)

    def test_set_cookie_and_authorization_redacted(self):
        self.assertNotIn(
            "SECRET", sanitize_log_text("Set-Cookie: sessionid=SECRET; Path=/; HttpOnly")
        )
        self.assertNotIn(
            "SECRET", sanitize_log_text("Authorization: Bearer SECRET")
        )

    def test_quoted_json_value_redacted_without_eating_siblings(self):
        out = sanitize_for_export(
            '{"cookie": "a=1; sessionid_ss=SECRET", "ok": true}'
        )
        self.assertNotIn("SECRET", out)
        self.assertIn('"ok": true', out)

    def test_quoted_value_with_escaped_quote_redacted(self):
        out = sanitize_for_export(
            r'{"cookie": "a=\"; sessionid_ss=SECRET", "ok": true}'
        )
        self.assertNotIn("SECRET", out)
        self.assertIn('"ok": true', out)

    def test_partially_redacted_header_still_redacts_rest(self):
        # Re-sanitizing (log write, then diagnostic export) must not let
        # an already-masked first pair shield the pairs after it.
        out = sanitize_for_export("Cookie: [REDACTED]; sessionid_ss=SECRET")
        self.assertNotIn("SECRET", out)

    def test_already_redacted_value_keeps_siblings(self):
        out = sanitize_for_export('{"cookie": [REDACTED], "ok": true}')
        self.assertIn('"ok": true', out)

    def test_quote_inside_unquoted_value_does_not_stop_redaction(self):
        out = sanitize_for_export("Cookie: a=it's; sessionid_ss=SECRET")
        self.assertNotIn("SECRET", out)
        out = sanitize_for_export('Cookie: a=1"; sessionid_ss=SECRET')
        self.assertNotIn("SECRET", out)

    def test_unterminated_quoted_value_redacted_to_line_end(self):
        out = sanitize_for_export('{"cookie": "a=1; sessionid_ss=SECRET')
        self.assertNotIn("SECRET", out)

    def test_ordinary_line_unchanged(self):
        line = "request done trace_id=abc123 status=200 path=/api/accounts"
        self.assertEqual(sanitize_log_text(line), line)


if __name__ == "__main__":
    unittest.main()
