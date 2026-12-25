import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import yaml

from daily_jobs.company_catalog import SuggestionVerification
from daily_jobs.scrapers.done.greenhouse_scraper import greenhouse_board_token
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
        self.assertNotIn("--check-urls", str(approval))
        self.assertNotIn("--smoke-test", str(approval))
