"""Structural checks for the shipped HTML pages and single-page navigation."""

from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import unittest
from unittest.mock import patch

from backend import database

with patch.object(database, "init_db"):
    from backend.server import app


ROOT = Path(__file__).resolve().parents[1]


class PageStructure(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.sections = set()
        self.nav_targets = []
        self.labels = []
        self.labelled_inputs = set()
        self.footers = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("id"):
            self.ids.append(values["id"])
        if tag == "div" and values.get("id", "").startswith("sec-"):
            self.sections.add(values["id"][4:])
        if "nav-item" in values.get("class", "").split() and values.get("data-section"):
            self.nav_targets.append(values["data-section"])
        if tag == "label" and values.get("for"):
            self.labels.append(values["for"])
        if tag in {"input", "select", "textarea"} and values.get("id"):
            self.labelled_inputs.add(values["id"])
        if tag == "footer":
            self.footers.append(values.get("class", ""))


class FrontendStructureTests(unittest.TestCase):
    def parse(self, filename):
        parser = PageStructure()
        parser.feed((ROOT / "frontend" / filename).read_text(encoding="utf-8"))
        parser.close()
        return parser

    def test_dashboard_navigation_points_to_existing_sections(self):
        page = self.parse("index.html")
        duplicates = [element for element, count in Counter(page.ids).items() if count > 1]
        self.assertEqual(duplicates, [], "Dashboard IDs must be unique")
        self.assertTrue(page.nav_targets)
        self.assertEqual(set(page.nav_targets) - page.sections, set())
        self.assertTrue(any("site-footer" in footer for footer in page.footers))
        source = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertLess(source.index('data-section="location"'), source.index('data-section="weather"'))
        self.assertLess(source.index('data-section="weather"'), source.index('data-section="soil"'))
        self.assertLess(source.index('data-section="soil"'), source.index('data-section="pricepred"'))
        self.assertLess(source.index('data-section="pricepred"'), source.index('data-section="msp"'))
        self.assertIn('id="sec-about"', source)
        self.assertIn('id="sec-contact"', source)
        self.assertIn('id="contactForm"', source)
        self.assertIn('class="model-metric-sections"', source)
        self.assertIn("model-evaluation-notes-grid", source)
        self.assertIn("<h3>Reading the metrics</h3>", source)
        self.assertIn("<h3>Data limits</h3>", source)
        self.assertNotIn("contactDeliveryStatus", source)
        self.assertNotIn("This is an educational decision-support project", source)
        self.assertNotIn("Contact the project", source)
        self.assertNotIn("Project support</span>", source)
        self.assertIn("<div class=\"page-title\">Annapurna AI Support</div>", source)
        self.assertIn('id="contactMobile"', source)
        self.assertIn('pattern="[0-9]{10}"', source)
        self.assertIn('id="contactMobile" name="mobile"', source)
        self.assertIn(".contact-format-hint { margin:.4rem 0 1.35rem;", source)

    def test_login_page_has_responsive_auth_sections_and_footer(self):
        source = (ROOT / "frontend" / "login.html").read_text(encoding="utf-8")
        page = self.parse("login.html")
        duplicates = [element for element, count in Counter(page.ids).items() if count > 1]
        self.assertEqual(duplicates, [], "Login IDs must be unique")
        self.assertIn("section-login", page.ids)
        self.assertIn("section-register", page.ids)
        self.assertTrue(any("login-footer" in footer for footer in page.footers))
        self.assertTrue(set(page.labels) <= page.labelled_inputs)
        self.assertIn("fetch('/api/integrations')", source)
        self.assertIn("integrations.telegram_configured === true", source)
        self.assertIn("id=\"signinOtpToggle\"", source)
        self.assertIn("id=\"phoneOtpAvailabilityNote\"", source)

    def test_msp_chart_displays_sugarcane_by_crop_name_and_explains_frp(self):
        source = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn("name: c === 'sugarcane' ? 'Sugarcane'", source)
        self.assertIn("Sugarcane</option>", source)
        self.assertIn("Fair and Remunerative Price (FRP)", source)
        self.assertIn("Price (₹/quintal)", source)
        self.assertIn('option value="all">Key crops</option>', source)
        self.assertIn("filter === 'all' ? 'Key crops'", source)

    def test_logo_artwork_uses_natural_banner_ratio_without_black_frames(self):
        dashboard = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        login = (ROOT / "frontend" / "login.html").read_text(encoding="utf-8")
        self.assertIn(".hero { border-left: 0;", dashboard)
        self.assertIn(".footer-brand img { display:block; width:min(100%, 270px); height:auto;", dashboard)
        self.assertIn("background:transparent; border:0; border-radius:0; padding:0;", dashboard)
        self.assertIn(".topbar-logo { width: clamp(110px, 14vw, 185px); height: auto;", login)
        self.assertIn(".login-footer-brand img { display:block; width:min(100%,250px); height:auto;", login)
        self.assertNotIn(".login-footer-brand img { display:block; width:min(100%,190px); height:94px;", login)

    def test_app_has_contact_delivery_route(self):
        client = app.test_client()
        response = client.get("/api/integrations")
        self.assertEqual(response.status_code, 200)
        self.assertIn("contact_email_configured", response.get_json())

    def test_model_evaluation_endpoint_returns_real_holdout_metrics(self):
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = 1
        response = client.get("/api/accuracies")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        evaluation = payload["evaluation"]
        self.assertGreater(evaluation["train_rows"], 0)
        self.assertGreater(evaluation["test_rows"], 0)
        self.assertIsNotNone(evaluation["district"]["mae_kg_per_ha"])
        self.assertIsNotNone(evaluation["state_fallback"]["rmse_kg_per_ha"])

    def test_home_login_and_brand_asset_routes_render(self):
        client = app.test_client()
        for route, marker in (("/", "Recommended Workflow"), ("/login", "Welcome to Annapurna AI"),
                              ("/static/Logo.png", None)):
            with self.subTest(route=route):
                response = client.get(route)
                self.assertEqual(response.status_code, 200)
                if marker:
                    self.assertIn(marker.encode(), response.data)
                else:
                    self.assertTrue(response.data)
                response.close()


if __name__ == "__main__":
    unittest.main()
