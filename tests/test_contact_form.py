"""Validation and delivery checks for the public contact form."""

import os
import unittest
from unittest.mock import MagicMock, patch

from backend import database

with patch("backend.database.init_db"):
    from backend.server import app


class ContactFormTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.payload = {
            "name": "Farmer Example",
            "email": "farmer@example.in",
            "mobile": "9876543210",
            "topic": "Website issue",
            "message": "The weather page is not loading my selected location.",
        }

    def test_contact_is_public_but_requires_valid_form_fields(self):
        response = self.client.post("/api/contact", json={**self.payload, "message": "short"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("20 and 5,000", response.get_json()["error"])

    def test_contact_requires_well_formed_email_and_ten_digit_mobile(self):
        invalid_email = self.client.post("/api/contact", json={**self.payload, "email": "farmer@gmail"})
        self.assertEqual(invalid_email.status_code, 400)
        self.assertIn("valid email", invalid_email.get_json()["error"])
        invalid_mobile = self.client.post("/api/contact", json={**self.payload, "mobile": "98765 43210"})
        self.assertEqual(invalid_mobile.status_code, 400)
        self.assertIn("10-digit", invalid_mobile.get_json()["error"])

    def test_contact_reports_unconfigured_mail_delivery(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.client.post("/api/contact", json=self.payload)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("SMTP", response.get_json()["error"])

    def test_contact_sends_to_configured_project_inbox_and_sets_reply_to(self):
        config = {
            "CONTACT_RECIPIENT_EMAIL": "owner@example.com",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "587",
            "SMTP_USER": "sender@example.com",
            "SMTP_PASSWORD": "mail-app-password",
        }
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        with patch.dict(os.environ, config, clear=True), patch("backend.server.smtplib.SMTP", return_value=smtp):
            response = self.client.post("/api/contact", json=self.payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["message"], "Thanks for your message. We’ll get in touch within 2 days.")
        sent = smtp.send_message.call_args.args[0]
        self.assertEqual(sent["To"], "owner@example.com")
        self.assertEqual(sent["Reply-To"], "farmer@example.in")
        self.assertIn("Mobile number: 9876543210", sent.get_content())
        self.assertIn("weather page", sent.get_content())


if __name__ == "__main__":
    unittest.main()
