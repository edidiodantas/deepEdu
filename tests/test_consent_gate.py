"""Testes da verificação de consentimento antes do atendimento."""

import os
import tempfile
import unittest

os.environ.setdefault("AUDIT_DB_PATH", tempfile.mktemp(suffix=".db"))
os.environ.setdefault("AUDIT_PHONE_SALT", "test-salt-min-16-chars")
os.environ.setdefault("PHONE_ENCRYPTION_KEY", "")
os.environ.setdefault("CONSENT_TERMS_VERSION", "1.0")

from app.audit import init_audit
from app.audit.consent import consent_notice, consent_prompt, has_active_consent, optout_confirmation
from app.audit.repository import fetch_audit_logs
from app.services.consent_gate import (
    CONSENT_GRANTED_MESSAGE,
    accept_by_button,
    consent_gate,
    consent_status,
)


class ConsentGateTests(unittest.TestCase):
    def setUp(self):
        init_audit()

    def test_question_without_consent_is_blocked(self):
        phone = "aluno-gate-1"
        result = consent_gate(phone, "Quanto é 2+2?", correlation_id="g1")
        self.assertIsNotNone(result)
        self.assertEqual(result["answer"], consent_prompt())
        self.assertFalse(result["consent_active"])
        self.assertFalse(has_active_consent(phone))
        actions = [row["action"] for row in fetch_audit_logs() if row["correlation_id"] == "g1"]
        self.assertIn("consent.required", actions)

    def test_accept_grants_consent_and_then_question_passes(self):
        phone = "aluno-gate-2"
        accepted = consent_gate(phone, "ACEITO", correlation_id="g2")
        self.assertEqual(accepted["answer"], CONSENT_GRANTED_MESSAGE)
        self.assertTrue(has_active_consent(phone))
        self.assertIsNone(consent_gate(phone, "Quanto é 2+2?", correlation_id="g3"))

    def test_optout_revokes_consent(self):
        phone = "aluno-gate-3"
        consent_gate(phone, "aceito", correlation_id="g4")
        self.assertTrue(has_active_consent(phone))
        result = consent_gate(phone, "SAIR", correlation_id="g5")
        self.assertEqual(result["answer"], optout_confirmation())
        self.assertFalse(has_active_consent(phone))
        blocked = consent_gate(phone, "Quanto é 2+2?", correlation_id="g6")
        self.assertEqual(blocked["answer"], consent_prompt())

    def test_status_does_not_register_anything(self):
        phone = "aluno-botao-1"
        before = len(fetch_audit_logs())
        status = consent_status(phone)
        self.assertFalse(status["consent_active"])
        self.assertEqual(status["notice"], consent_notice())
        self.assertNotIn("ACEITO", status["notice"])
        self.assertFalse(has_active_consent(phone))
        self.assertEqual(len(fetch_audit_logs()), before)

    def test_button_grants_same_consent_as_typed_accept(self):
        phone = "aluno-botao-2"
        result = accept_by_button(phone, correlation_id="b1")
        self.assertTrue(result["consent_active"])
        self.assertTrue(has_active_consent(phone))
        self.assertTrue(consent_status(phone)["consent_active"])
        self.assertIsNone(consent_gate(phone, "Quanto é 2+2?", correlation_id="b2"))
        actions = [row["action"] for row in fetch_audit_logs() if row["correlation_id"] == "b1"]
        self.assertEqual(actions, ["consent.granted"])

    def test_button_twice_registers_once(self):
        phone = "aluno-botao-3"
        accept_by_button(phone, correlation_id="b3")
        accept_by_button(phone, correlation_id="b4")
        actions = [row["action"] for row in fetch_audit_logs() if row["correlation_id"] == "b4"]
        self.assertEqual(actions, [])

    def test_optout_after_button_blocks_again(self):
        phone = "aluno-botao-4"
        accept_by_button(phone, correlation_id="b5")
        consent_gate(phone, "SAIR", correlation_id="b6")
        self.assertFalse(consent_status(phone)["consent_active"])
        blocked = consent_gate(phone, "Quanto é 2+2?", correlation_id="b7")
        self.assertEqual(blocked["answer"], consent_prompt())

    def test_school_name_saved_by_admin_appears_in_notice(self):
        from app.audit.consent import school_name, set_school_name
        from app.core.config import settings

        old_dir = settings.MATERIALS_DIR
        with tempfile.TemporaryDirectory() as tmp:
            settings.MATERIALS_DIR = os.path.join(tmp, "materials")
            try:
                self.assertEqual(school_name(), settings.CONSENT_SCHOOL_NAME.strip() or "sua escola")
                self.assertEqual(set_school_name("  Escola   Estadual Exemplo \n"), "Escola Estadual Exemplo")
                self.assertIn("Escola Estadual Exemplo", consent_notice())
                self.assertIn("Escola Estadual Exemplo", consent_prompt())
                with self.assertRaises(ValueError):
                    set_school_name("x" * 121)
                self.assertEqual(school_name(), "Escola Estadual Exemplo")
                set_school_name("")
                self.assertEqual(school_name(), settings.CONSENT_SCHOOL_NAME.strip() or "sua escola")
            finally:
                settings.MATERIALS_DIR = old_dir

    def test_perguntar_endpoint_calls_consent_gate_first(self):
        path = os.path.join(os.path.dirname(__file__), "..", "app", "api", "main.py")
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        body = source.split("def perguntar", 1)[1]
        self.assertIn("consent_gate(", body)
        self.assertLess(body.index("consent_gate("), body.index("answer_question_detailed("))


if __name__ == "__main__":
    unittest.main()
