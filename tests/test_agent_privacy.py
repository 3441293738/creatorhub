"""Unit tests for free-form secret redaction in app/agent/privacy.py.

Loads privacy.py directly by path so the tests do not depend on the full
app package (the module's top level is stdlib-only).
"""
from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

_PRIVACY_PATH = Path(__file__).resolve().parent.parent / "app" / "agent" / "privacy.py"
_spec = importlib.util.spec_from_file_location("creatorhub_agent_privacy", _PRIVACY_PATH)
privacy = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = privacy
_spec.loader.exec_module(privacy)

# Obviously fake values; each must never survive redaction.
FAKE = "fake-secret-value-123"


class RedactFreeFormTest(unittest.TestCase):
    def assert_redacted(self, text: str) -> str:
        result = privacy.redact(text)
        self.assertNotIn(FAKE, result)
        self.assertIn("[已脱敏]", result)
        return result

    def test_bare_and_prefixed_token_assignments(self) -> None:
        for name in ("token", "refresh_token", "auth-token", "csrftoken",
                     "access_token", "xsec_token"):
            with self.subTest(name=name):
                self.assert_redacted(f"request failed: {name}={FAKE} retry later")

    def test_json_style_token_assignment(self) -> None:
        self.assert_redacted('upstream error {"token": "%s", "code": 401}' % FAKE)
        self.assert_redacted("upstream error {'refresh_token': '%s'}" % FAKE)

    def test_secret_and_password_family_assignments(self) -> None:
        for name in ("secret", "client_secret", "password", "passwd",
                     "private_key", "api_key", "sessionid"):
            with self.subTest(name=name):
                self.assert_redacted(f"config dump {name}: {FAKE}")

    def test_bearer_and_basic_credentials_without_header_name(self) -> None:
        self.assert_redacted(f"auth failed, sent Bearer {FAKE} to upstream")
        self.assert_redacted(f"auth failed, sent Basic {FAKE} to upstream")

    def test_existing_header_and_url_redaction_unchanged(self) -> None:
        self.assert_redacted(f"Authorization: Bearer {FAKE}")
        self.assert_redacted(f"Cookie: sessionid={FAKE}; theme=dark")
        # Userinfo and query are stripped wholesale, so no marker remains.
        result = privacy.redact(
            f"GET https://user:{FAKE}@example.com/path?token={FAKE} failed")
        self.assertNotIn(FAKE, result)
        self.assertIn("https://example.com/path", result)

    def test_dict_keys_still_redacted(self) -> None:
        result = privacy.redact({"token": FAKE, "nested": {"refresh_token": FAKE},
                                 "note": f"token={FAKE}"})
        self.assertEqual(result["token"], "[已脱敏]")
        self.assertEqual(result["nested"]["refresh_token"], "[已脱敏]")
        self.assertNotIn(FAKE, result["note"])

    def test_ordinary_prose_is_not_redacted(self) -> None:
        text = "token count is 5; the password policy and secretary were updated"
        self.assertEqual(privacy.redact(text), text)
        # Plain mentions without an assignment shape must survive untouched.
        self.assertEqual(
            privacy.redact("secret recipe and token economy are public"),
            "secret recipe and token economy are public",
        )


class RedactBoundaryTest(unittest.TestCase):
    """Boundaries: many credentials at once, scheme casing, prose, persistence."""

    def test_multiple_credentials_in_one_string_all_redacted(self) -> None:
        values = [
            "fake-alpha-value-111",   # token=
            "fake-bravo-value-222",   # client_secret:
            "fake-charlie-value-333",  # bare Bearer
            "Zm9vOmZha2UtNDQ0",       # bare Basic (fake base64)
            "fake-delta-value-555",   # JSON form
            "fake-echo-value-666",    # single-quoted JSON form
        ]
        text = (
            f"upstream 401 token={values[0]}; client_secret: {values[1]}, "
            f"sent Bearer {values[2]} and Basic {values[3]}; "
            f'body {{"refresh_token": "{values[4]}", "code": 401}} '
            f"retry {{'passwd': '{values[5]}'}} later"
        )
        result = privacy.redact(text)
        for value in values:
            self.assertNotIn(value, result)
        self.assertGreaterEqual(result.count("[已脱敏]"), len(values))
        # Non-secret context survives.
        self.assertIn("upstream 401", result)
        self.assertIn("retry", result)
        self.assertIn("later", result)

    def test_bearer_basic_case_insensitive_variants(self) -> None:
        schemes = ("BEARER", "bearer", "BeArEr", "BASIC", "basic", "BaSiC")
        for index, scheme in enumerate(schemes):
            value = f"fake-case-value-{index}11"
            with self.subTest(scheme=scheme):
                result = privacy.redact(f"auth failed, sent {scheme} {value} upstream")
                self.assertNotIn(value, result)
                self.assertIn(f"{scheme} [已脱敏]", result)

    def test_bearer_basic_prose_is_not_redacted(self) -> None:
        for text in (
            "the header was Bearer <redacted> in the log",
            "follow the basic instructions carefully",
            "Bearer authentication is documented here",
            "the Basic authentication scheme uses base64",
            "a bearer of news arrived",
        ):
            with self.subTest(text=text):
                self.assertEqual(privacy.redact(text), text)

    def test_assignment_value_that_is_an_auth_scheme(self) -> None:
        # The assignment pattern must not consume the scheme word and leave
        # the credential behind: "auth_token: Bearer <value>".
        for text, value in (
            ("auth_token: Bearer fake-scheme-value-111 end", "fake-scheme-value-111"),
            ("client_secret=Basic Zm9vOmZha2UtMjIy end", "Zm9vOmZha2UtMjIy"),
        ):
            with self.subTest(text=text.split()[0]):
                self.assertNotIn(value, privacy.redact(text))

    def test_escaped_json_assignment_is_redacted(self) -> None:
        # JSON embedded (escaped) inside another log/JSON string.
        result = privacy.redact(r'error {\"token\": \"fake-escaped-value-111\"} end')
        self.assertNotIn("fake-escaped-value-111", result)
        self.assertIn("[已脱敏]", result)


def _load_runtime_bounded():
    """Extract runtime.bounded() source without importing the app package.

    app/agent/runtime.py imports fastapi/sqlmodel/etc., which the stdlib-only
    test environment does not have. bounded() itself only needs redact()+json,
    so compile its real source (located via AST) in a minimal namespace.
    """
    runtime_path = _PRIVACY_PATH.parent / "runtime.py"
    tree = ast.parse(runtime_path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "bounded":
            module = ast.Module(body=[node], type_ignores=[])
            namespace = {"redact": privacy.redact, "json": json}
            exec(compile(module, str(runtime_path), "exec"), namespace)
            return namespace["bounded"]
    raise AssertionError("bounded() not found in app/agent/runtime.py")


class RedactPersistenceTest(unittest.TestCase):
    """No plaintext credential in the persisted tool-evidence serialization.

    Mirrors the real path in app/agent/runtime.py: a tool result goes through
    bounded() (redact + json.dumps) into evidence, step arguments go through
    redact(), and persist() writes json.dumps(evidence/steps,
    ensure_ascii=False) into the AgentRun evidence_json/steps_json columns
    via update_run(). Limitation: the full runtime/DB layer is not imported
    (fastapi/sqlmodel unavailable here); bounded() is the real extracted
    function and the column serialization is reproduced exactly, then stored
    in a real on-disk sqlite file whose bytes are checked.
    """

    def test_persisted_evidence_and_steps_contain_no_plaintext(self) -> None:
        bounded = _load_runtime_bounded()
        values = [
            "fake-persist-value-111",  # token= in tool error text
            "fake-persist-value-222",  # bare Bearer in tool error text
            "fake-persist-value-333",  # client_secret: in nested note
            "fake-persist-value-444",  # dict-key redaction in arguments
            "fake-persist-value-555",  # free-form note in arguments
        ]
        tool_result = {
            "error": f"upstream 401 token={values[0]} sent Bearer {values[1]}",
            "detail": {"note": f"client_secret: {values[2]}", "code": 401},
        }
        arguments = {"refresh_token": values[3], "note": f"passwd={values[4]}"}

        # runtime.read(): evidence item + step record.
        evidence = [{"id": "e1", "tool": "get_task", "data": bounded(tool_result)}]
        steps = [{
            "tool": "get_task",
            "arguments": privacy.redact(arguments),
            "status": "done",
            "evidence_id": "e1",
        }]
        # runtime.persist(): exact column serialization.
        evidence_json = json.dumps(evidence, ensure_ascii=False)
        steps_json = json.dumps(steps, ensure_ascii=False)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "agent_run.sqlite3"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "CREATE TABLE agent_run (id TEXT PRIMARY KEY,"
                    " evidence_json TEXT, steps_json TEXT)")
                conn.execute(
                    "INSERT INTO agent_run VALUES (?, ?, ?)",
                    ("run-fake-1", evidence_json, steps_json))
                conn.commit()
                stored = conn.execute(
                    "SELECT evidence_json, steps_json FROM agent_run"
                    " WHERE id = ?", ("run-fake-1",)).fetchone()
            finally:
                conn.close()
            on_disk = db_path.read_bytes()

        for value in values:
            self.assertNotIn(value, stored[0])
            self.assertNotIn(value, stored[1])
            self.assertNotIn(value.encode(), on_disk)
        self.assertIn("[已脱敏]", stored[0])
        self.assertIn("[已脱敏]", stored[1])
        # Structure/context is preserved, only credentials are gone.
        self.assertEqual(json.loads(stored[0])[0]["data"]["detail"]["code"], 401)
        self.assertEqual(json.loads(stored[1])[0]["status"], "done")


if __name__ == "__main__":
    unittest.main()
