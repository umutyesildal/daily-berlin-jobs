import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from daily_jobs.postgres_storage import (
    PostgresJobStorage,
    _posted_date,
    canonicalize_url,
    job_keys,
    linkedin_duplicate_ids,
)


class PostgresIdentityTests(unittest.TestCase):
    def test_tracking_parameters_and_fragments_do_not_change_url(self):
        first = canonicalize_url("https://EXAMPLE.com/jobs/42/?utm_source=x&lang=en#apply")
        second = canonicalize_url("https://example.com/jobs/42?lang=en")
        self.assertEqual(first, second)

    def test_changed_url_does_not_change_semantic_identity(self):
        base = {
            "Company Name": "München Labs",
            "Job Title": "Junior Software Engineer (m/f/d)",
            "Location": "Berlin, Germany",
        }
        changed = {
            "Company Name": "Munchen Labs",
            "Job Title": "Junior Software Engineer - m/f/d",
            "Location": "Berlin Germany",
        }
        first_identity, first_url, _ = job_keys({**base, "Job Link": "https://example.com/old"})
        second_identity, second_url, _ = job_keys({**changed, "Job Link": "https://example.com/new"})
        self.assertEqual(first_identity, second_identity)
        self.assertNotEqual(first_url, second_url)

    def test_location_is_part_of_identity(self):
        berlin, _, _ = job_keys({
            "Company Name": "Example", "Job Title": "Engineer", "Location": "Berlin"
        })
        munich, _, _ = job_keys({
            "Company Name": "Example", "Job Title": "Engineer", "Location": "Munich"
        })
        self.assertNotEqual(berlin, munich)

    def test_relative_posted_date_is_normalized(self):
        self.assertEqual(
            _posted_date("0 hours ago"),
            datetime.now(ZoneInfo("Europe/Berlin")).date(),
        )


class LinkedInAtsDedupeTests(unittest.TestCase):
    def test_only_linkedin_rows_with_retained_ats_twins_are_deleted(self):
        rows = [
            (1, "Example GmbH", "Backend Engineer (m/w/d)", "greenhouse"),
            (2, "Example", "Backend Engineer", "LinkedIn"),
            (3, "Example", "Data Engineer", "LinkedIn"),
            (4, "Different Company", "Backend Engineer", "LinkedIn"),
            (5, "Doctolib SE", "Fullstack Engineer", "ashby"),
            (6, "Doctolib", "Fullstack Engineer", "LinkedIn"),
        ]

        self.assertEqual(linkedin_duplicate_ids(rows), [2, 6])


class DisableCompanySuggestionTests(unittest.TestCase):
    def _storage_with_cursor(self, cursor):
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        connection.cursor.return_value.__exit__.return_value = False
        storage = PostgresJobStorage.__new__(PostgresJobStorage)
        storage.connect = MagicMock()
        storage.connect.return_value.__enter__.return_value = connection
        storage.connect.return_value.__exit__.return_value = False
        return storage

    def test_disable_uses_the_approved_source_not_the_edited_issue_body(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            (
                "Approved Co",
                "https://approved.example",
                "https://boards.greenhouse.io/approved",
                "greenhouse",
                "https://approved.example/berlin",
                "approved notes",
                datetime(2026, 1, 1),
            ),
            (11,),
        ]
        storage = self._storage_with_cursor(cursor)
        edited = {
            "name": "Unrelated Co",
            "website": "https://unrelated.example",
            "career_page": "https://boards.greenhouse.io/unrelated",
            "ats": "greenhouse",
            "berlin_evidence": "https://unrelated.example/berlin",
            "notes": "edited",
        }
        with patch.object(storage, "record_company_suggestion", return_value=7) as record:
            self.assertEqual(
                storage.disable_company_suggestion(
                    edited,
                    source_issue=42,
                    source_url="https://github.com/example/repo/issues/42",
                    actor="maintainer",
                ),
                7,
            )
        executed = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("https://boards.greenhouse.io/approved", str(cursor.execute.call_args_list))
        self.assertNotIn("https://boards.greenhouse.io/unrelated", str(cursor.execute.call_args_list))
        self.assertIn("UPDATE career_sources", executed)
        self.assertIn("company_id = %s", executed)
        self.assertIn("WHERE name = %s", executed)
        self.assertNotIn("lower(name)", executed)
        self.assertNotIn("RETURNING company_id", executed)
        self.assertEqual(record.call_args.args[0]["career_page"], "https://boards.greenhouse.io/approved")
        self.assertEqual(record.call_args.args[0]["name"], "Approved Co")

    def test_disable_without_a_prior_approval_does_not_touch_production(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        storage = self._storage_with_cursor(cursor)
        suggestion = {
            "name": "Unrelated Co",
            "career_page": "https://boards.greenhouse.io/unrelated",
        }
        with patch.object(storage, "record_company_suggestion", return_value=3) as record:
            storage.disable_company_suggestion(
                suggestion,
                source_issue=43,
                source_url="https://github.com/example/repo/issues/43",
            )
        executed = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertNotIn("UPDATE career_sources", executed)
        self.assertNotIn("UPDATE companies", executed)
        self.assertEqual(record.call_args.args[0], suggestion)


if __name__ == "__main__":
    unittest.main()
