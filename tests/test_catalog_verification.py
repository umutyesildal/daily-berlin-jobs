import ipaddress
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import yaml

from daily_jobs.company_catalog import AtsCatalog, SuggestionVerification, verify_suggestion
from daily_jobs.scrapers.done.greenhouse_scraper import (
    greenhouse_board_token,
    greenhouse_known_board_token,
)
from scripts import catalog


class CatalogVerificationTests(unittest.TestCase):
    def test_greenhouse_empty_board_is_valid_but_failed_fetch_is_not(self):
        def check():
            return catalog.smoke_scraper("Example", "https://boards.greenhouse.io/example", "greenhouse")[0]

        with patch("requests.Session.get") as get:
            get.return_value.json.return_value = {"jobs": []}
            self.assertTrue(check())
            get.return_value.json.return_value = {}
            self.assertFalse(check())
            get.side_effect = requests.Timeout()
            self.assertFalse(check())

    def test_socket_guard_checks_each_destination(self):
        guard = catalog.PublicConnections()
        guard("socket.connect", (None, ("1.1.1.1", 443)))
        self.assertFalse(guard.blocked)
        for host in ("127.0.0.1", "10.0.0.1", "::1", "localhost"):
            with self.subTest(host=host), self.assertRaises(PermissionError):
                guard("socket.connect", (None, (host, 443)))
        self.assertTrue(guard.blocked)

    def test_swallowed_connection_error_cannot_pass(self):
        verification = SuggestionVerification("verified", {}, [])
        issue = {"number": 1, "html_url": "https://example.com/1"}
        with patch.object(catalog.sys, "addaudithook"), patch.object(
            catalog, "PublicConnections", return_value=Mock(blocked=True)
        ), patch.object(catalog, "verification_from_event", return_value=(issue, {}, verification)), patch("builtins.print"):
            self.assertEqual(catalog.verify_issue_command(None), 1)
        self.assertEqual(verification.status, "needs_info")

    def test_greenhouse_board_token_reads_embed_and_job_board_urls(self):
        self.assertEqual(
            greenhouse_board_token("https://boards.greenhouse.io/embed/job_board?for=example"),
            "example",
        )
        self.assertEqual(
            greenhouse_board_token("https://boards.greenhouse.io/embed/job_board/js?for=example"),
            "example",
        )
        self.assertEqual(
            greenhouse_board_token("https://job-boards.eu.greenhouse.io/eu-example/jobs/1"),
            "eu-example",
        )
        self.assertEqual(
            greenhouse_board_token("https://boards.greenhouse.io/cultureamp"),
            "cultureamp",
        )
        self.assertEqual(
            greenhouse_board_token("https://boards.us.greenhouse.io/example"),
            "example",
        )
        self.assertEqual(
            greenhouse_board_token("https://job-boards.us.greenhouse.io/example"),
            "example",
        )
        self.assertEqual(
            greenhouse_board_token("https://careers.example.com/example"),
            "example",
        )
        self.assertEqual(
            greenhouse_known_board_token("https://careers.example.com/example"),
            "",
        )
        self.assertEqual(
            greenhouse_known_board_token(
                "https://careers.example.com/embed/job_board?for=example"
            ),
            "",
        )
        self.assertEqual(greenhouse_known_board_token("https://[::1/careers"), "")

    def test_custom_careers_url_uses_the_linked_board_not_the_path_suffix(self):
        suggestion = {
            "name": "Acme",
            "website": "https://acme.example",
            "career_page": "https://careers.acme.example/berlin",
            "ats": "greenhouse",
            "berlin_evidence": "https://acme.example/berlin",
        }
        catalog_ats = AtsCatalog.load(Path(__file__).resolve().parents[1] / "catalog" / "ats.yaml")

        def resolve(url):
            self.assertEqual(url, "https://careers.acme.example/berlin")
            return True, "https://boards.greenhouse.io/acme", "linked"

        smoked = []

        def smoke(company, career_page, ats):
            smoked.append(career_page)
            return True, "ok"

        result = verify_suggestion(
            suggestion,
            [],
            catalog_ats,
            url_checker=lambda url: (True, "ok"),
            scraper_smoke=smoke,
            career_resolver=resolve,
        )
        self.assertEqual(result.status, "verified")
        self.assertEqual(result.normalized["career_page"], "https://boards.greenhouse.io/acme")
        self.assertEqual(smoked, ["https://boards.greenhouse.io/acme"])

    def test_custom_suffix_alone_does_not_verify_an_unrelated_board(self):
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "https://careers.acme.example/berlin returned HTTP 200", "https://careers.acme.example/berlin", "<html>Jobs in Berlin</html>"),
        ):
            ok, canonical, detail = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/berlin"
            )
        self.assertFalse(ok)
        self.assertEqual(canonical, "")
        self.assertIn("not linked", detail)

    def test_custom_careers_redirect_resolves_the_destination_board(self):
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(
                True,
                "https://boards.greenhouse.io/acme returned HTTP 200",
                "https://boards.greenhouse.io/acme",
                "",
            ),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/berlin"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_custom_careers_page_embed_resolves_the_linked_board(self):
        html = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>'
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/berlin", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/berlin"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_same_site_embed_path_does_not_resolve_a_greenhouse_board(self):
        html = '<iframe src="/embed/job_board?for=acme"></iframe>'
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/berlin", html),
        ):
            ok, canonical, detail = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/berlin"
            )
        self.assertFalse(ok)
        self.assertEqual(canonical, "")
        self.assertIn("not linked", detail)

    def test_malformed_page_link_does_not_hide_a_greenhouse_embed(self):
        html = (
            '<a href="https://["></a>'
            '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>'
        )
        tokens = catalog.greenhouse_tokens_in_text(html, "https://careers.acme.example/berlin")
        self.assertEqual(tokens, {"acme"})

    def test_greenhouse_base_href_resolves_a_relative_embed(self):
        html = (
            '<base href="https://boards.greenhouse.io/">'
            '<iframe src="/embed/job_board?for=acme"></iframe>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_greenhouse_base_href_ignores_relative_stylesheets(self):
        html = (
            '<base href="https://boards.greenhouse.io/">'
            '<link rel="stylesheet" href="/assets/careers.css">'
            '<script src="/assets/app.js"></script>'
            '<iframe src="/embed/job_board?for=acme"></iframe>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_fragment_and_current_document_links_do_not_inherit_the_base_board(self):
        html = (
            '<base href="https://boards.greenhouse.io/acme/">'
            '<a href="#jobs">Jobs</a>'
            '<a href="./">Home</a>'
            '<a href="?ref=nav">Nav</a>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, detail = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertFalse(ok)
        self.assertEqual(canonical, "")
        self.assertIn("not linked", detail)

    def test_dot_link_from_a_nested_greenhouse_base_reaches_the_board(self):
        html = (
            '<base href="https://boards.greenhouse.io/acme/jobs">'
            '<a href="./">All jobs</a>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_explicit_relative_board_path_still_resolves_against_the_same_base(self):
        html = '<base href="https://boards.greenhouse.io/acme/"><a href="/acme">Open jobs</a>'
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_board_filter_query_does_not_hide_a_real_embed(self):
        html = (
            '<base href="https://boards.greenhouse.io/acme/">'
            '<a href="?for=engineering">Engineering</a>'
            '<iframe src="/embed/job_board?for=acme-berlin"></iframe>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme-berlin")

    def test_embed_query_still_counts_when_the_base_already_names_the_board(self):
        html = (
            '<base href="https://boards.greenhouse.io/embed/job_board?for=acme">'
            '<iframe src="?for=acme"></iframe>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_same_path_embed_query_supplies_the_greenhouse_board(self):
        html = (
            '<base href="https://boards.greenhouse.io/embed/job_board/">'
            '<iframe src="./?for=acme"></iframe>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_query_only_embed_supplies_the_greenhouse_board(self):
        html = (
            '<base href="https://boards.greenhouse.io/embed/job_board">'
            '<iframe src="?for=acme"></iframe>'
        )
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(True, "ok", "https://careers.acme.example/jobs", html),
        ):
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/jobs"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")

    def test_fragment_link_does_not_hide_a_relative_greenhouse_embed(self):
        html = (
            '<base href="https://boards.greenhouse.io/">'
            '<a href="#jobs">Jobs</a>'
            '<iframe src="/embed/job_board?for=acme"></iframe>'
        )
        tokens = catalog.greenhouse_tokens_in_text(html, "https://careers.acme.example/jobs")
        self.assertEqual(tokens, {"acme"})

    def test_greenhouse_base_href_alone_is_not_a_board_link(self):
        html = '<base href="https://boards.greenhouse.io/acme"><p>Jobs in Berlin</p>'
        tokens = catalog.greenhouse_tokens_in_text(html, "https://careers.acme.example/jobs")
        self.assertEqual(tokens, set())

    def test_percent_encoded_greenhouse_embed_resolves_the_board(self):
        html = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme%2Dlabs"></script>'
        tokens = catalog.greenhouse_tokens_in_text(html, "https://careers.acme.example/berlin")
        self.assertEqual(tokens, {"acme-labs"})

    def test_redirect_to_a_board_does_not_read_the_destination_body(self):
        with patch.object(
            catalog,
            "fetch_public_url",
            return_value=(
                True,
                "https://boards-api.greenhouse.io/v1/boards/acme/jobs returned HTTP 200",
                "https://boards-api.greenhouse.io/v1/boards/acme/jobs",
                "",
            ),
        ) as fetch:
            ok, canonical, _ = catalog.resolve_greenhouse_career_page(
                "https://careers.acme.example/berlin"
            )
        self.assertTrue(ok)
        self.assertEqual(canonical, "https://boards.greenhouse.io/acme")
        fetch.assert_called_once_with("https://careers.acme.example/berlin", read_body=False)

    def test_unknown_page_charset_falls_back_to_utf8(self):
        response = Mock()
        response.is_redirect = False
        response.is_permanent_redirect = False
        response.status_code = 200
        response.encoding = "not-a-real-charset"
        response.iter_content.return_value = [b"<html>ok</html>"]
        response.close = Mock()
        with patch.object(
            catalog, "_public_addresses", return_value={ipaddress.ip_address("1.1.1.1")}
        ), patch.object(catalog.requests, "get", return_value=response):
            ok, _, _, body = catalog.fetch_public_url("https://careers.acme.example/berlin", read_body=True)
        self.assertTrue(ok)
        self.assertIn("ok", body)

    def test_greenhouse_board_aliases_count_as_the_same_careers_source(self):
        catalog_ats = AtsCatalog.load(Path(__file__).resolve().parents[1] / "catalog" / "ats.yaml")
        result = verify_suggestion(
            {
                "name": "Other Co",
                "website": "https://other.example",
                "career_page": "https://boards.greenhouse.io/acme",
                "ats": "greenhouse",
                "berlin_evidence": "https://other.example/berlin",
            },
            [{
                "name": "Acme",
                "website": "https://acme.example",
                "career_page": "https://job-boards.greenhouse.io/acme",
                "ats": "greenhouse",
                "active": True,
            }],
            catalog_ats,
        )
        self.assertEqual(result.status, "needs_info")
        self.assertTrue(any(finding.code == "duplicate_career_url" for finding in result.findings))

    def test_greenhouse_embed_url_uses_the_for_board_identifier(self):
        with patch("requests.Session.get") as get:
            get.return_value.json.return_value = {"jobs": []}
            ok, _ = catalog.smoke_scraper(
                "Example",
                "https://boards.greenhouse.io/embed/job_board?for=example",
                "greenhouse",
            )
        self.assertTrue(ok)
        self.assertIn("/v1/boards/example/jobs", get.call_args[0][0])

    def test_database_sync_requires_a_separate_verified_job(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/company-suggestions.yml"
        jobs = yaml.safe_load(path.read_text())["jobs"]
        self.assertNotIn("DATABASE_URL", str(jobs["verify"]))
        self.assertIn("--smoke-test", str(jobs["verify"]))
        approval = jobs["approve"]
        self.assertEqual(approval["needs"], "verify")
        self.assertIn("needs.verify.outputs.status == 'verified'", approval["if"])
        named = {step.get("name"): step for step in approval["steps"]}
        reverify, sync = named["Re-verify suggestion"], named["Sync verified company"]
        self.assertIn("--check-urls", str(reverify))
        self.assertIn("--smoke-test", str(reverify))
        self.assertNotIn("DATABASE_URL", str(reverify))
        self.assertIn("DATABASE_URL", str(sync))
        self.assertIn("--result suggestion-result.json", str(sync))
        self.assertNotIn("--check-urls", str(sync))
        self.assertNotIn("--smoke-test", str(sync))
