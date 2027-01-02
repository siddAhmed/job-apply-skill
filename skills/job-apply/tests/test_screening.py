"""Run with python -m unittest discover -s skills/job-apply/tests. No credentials or network."""

import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

scripts = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(scripts))
import hard_filter as hf
import normalize as n
import hiringcafe_source as hc
import jobspy_provider as jp
import discover_jobs as dj
from harness import approval, pool


class PipelineTests(unittest.TestCase):
    def test_word_experience_ranges(self):
        self.assertEqual(n.parse_yoe_from_text("Three to seven years of experience"), {"min": 3, "max": 7})
        self.assertEqual(n.parse_yoe_from_text("Five years of professional software engineering experience")["min"], 5)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "jobs/search").mkdir(parents=True)
        (self.root / "profile").mkdir()
        self.prefs = {
            "locations": {
                "country": "India",
                "country_codes": ["IN", "IND"],
                "blocked_regions": ["US", "Indiana", "Indianapolis"],
                "home_regions": ["Karnataka", "Kolkata"],
                "aliases": {"Bengaluru": ["BLR", "Banglore"]},
            },
            "experience": {"hard_reject_min_yoe_above": 4},
            "roles": {
                "core": ["AI Engineer"],
                "adjacent_wiggle_room": ["Member of the Technical Staff", "Software Dev Engineer"],
            },
            "tech_stack": {"hard_blacklist_primary_stack": ["PHP", "Laravel"]},
            "llm_screening": {"min_description_chars": 20},
        }
        self.write("profile/job-preferences.json", self.prefs)
        self.today = datetime.date.today()
        self.c = {
            "url": "https://example.org/jobs?gh_jid=111",
            "location": "BLR",
            "date_posted": self.today.isoformat(),
            "role": "AI Engineer",
            "company": "Example",
            "description_text": "Develop production models in Python.",
        }

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data), encoding="utf-8")

    def evaluate(self, **fields):
        return hf.evaluate_candidate({**self.c, **fields}, self.prefs, set(), set(), self.today)

    def test_identity(self):
        for key in ["gh_jid", "ashby_jid", "jobId"]:
            a = "https://example.org/jobs?" + key + "=A"
            self.assertNotEqual(n.url_key(a), n.url_key(a.lower()))
            for fn in [pool.canonical_url, hf.canonical_url, n.url_key]:
                self.assertEqual(fn(a), fn(a + "&utm_source=referral"))
                self.assertNotEqual(fn(a), fn(a + "2"))
        self.assertNotEqual(
            n.url_key("https://example.org/#/jobs/a"), n.url_key("https://example.org/#/jobs/b")
        )

    def test_locations(self):
        loc = self.prefs["locations"]
        for place in ["BLR", "IN-KA-BLR", "Banglore", "Greater Kolkata Area", "Karnataka", "Remote - India"]:
            self.assertEqual(hf.location_verdict({"location": place}, loc), (True, "home_city"))
            self.assertTrue(
                hc.location_allowed(
                    {"location_raw": place},
                    "home_or_remote",
                    location_config=loc,
                    allowed_locations=["India"],
                    blocked_regions=loc["blocked_regions"],
                )
            )
        for place in ["Remote Worldwide", "Indianapolis, IN", "Indiana", "US only (India excluded)"]:
            self.assertFalse(hf.location_verdict({"location": place}, loc)[0])
        self.assertEqual(hf.location_verdict({"country_code": "IN"}, loc), (True, "home_city"))
        for place in ["Remote - IN", "Remote - IST", "", "US and India", "Unlisted city"]:
            self.assertEqual(self.evaluate(location=place)[2]["decision"], "review")

    def test_sponsorship(self):
        self.prefs["locations"]["review_sponsored_abroad"] = True
        self.assertIn(
            "verify_sponsorship",
            self.evaluate(location="US", description_text="Visa sponsorship provided.")[2]["review_reasons"],
        )
        self.assertFalse(self.evaluate(location="US", description_text="No visa sponsorship provided.")[0])

    def test_compensation(self):
        cfg = {"currency": "INR", "min_annual": 900000}
        for value, ok in [
            ("6-8 LPA", False),
            ("From ₹8 LPA", True),
            ("₹60,000 per month", False),
            ("₹75,000 per month", True),
            ("8-9 LPA", True),
            ("up to ₹8 LPA", False),
        ]:
            self.assertEqual(
                hf.salary_verdict({"salary_range": n.parse_salary_string(value)}, cfg)[0], ok, value
            )
        self.assertEqual(n.parse_salary_string("12-18LPA")["min"], 1200000)
        self.assertIsNone(n.salary_from_any({"min": 123})["max"])
        self.assertIsNone(jp._salary({"min_amount": 123})["max"])
        self.assertTrue(
            hf.salary_verdict({"salary_range": n.parse_salary_string("6 LPA"), "board": "glassdoor"}, cfg)[0]
        )

    def test_experience(self):
        for txt in [
            "Minimum five years of experience",
            "3+ years of experience in Python\n5+ years of software development experience",
        ]:
            self.assertFalse(self.evaluate(description_text=txt)[0], txt)
        self.assertIsNone(n.parse_yoe_from_text("5 years of experience preferred"))
        self.assertEqual(self.evaluate(yoe_range={"min": 7})[2]["decision"], "review")
        self.assertEqual(
            self.evaluate(yoe_range={"min": 7}, description_text="2 years of experience required")[2][
                "decision"
            ],
            "review",
        )
        self.assertEqual(
            self.evaluate(description_text="5 years of experience or 2 years with a Masters")[2]["decision"],
            "review",
        )

    def test_stack_and_stub(self):
        self.assertEqual(
            self.evaluate(description_text="PHP and Laravel are optional.")[2]["decision"], "review"
        )
        self.assertFalse(self.evaluate(description_text="Build services using PHP and Laravel.")[0])
        self.assertIn("fetch_description", self.evaluate(description_text="")[2]["review_reasons"])

    def test_rotation(self):
        terms = list("abcdefghi")
        cities = list("123456")
        plan = jp._query_plan(terms, cities, 54)
        self.assertEqual(len(set(plan)), 54)
        self.assertEqual(plan[9:18], jp._query_plan(terms, cities, 9, 9))
        for title in self.prefs["roles"]["adjacent_wiggle_room"]:
            self.assertTrue(n.match_title(title, n.title_vocabulary(self.root, ["ai"])))

    def test_pool_and_audit(self):
        self.write(
            "jobs/search/disc-example.json",
            {
                "jobs": [
                    self.c,
                    dict(self.c, url=self.c["url"] + "&utm_campaign=x"),
                    dict(self.c, url=self.c["url"] + "2", location="Kolkata"),
                ]
            },
        )
        raw, _ = pool.build_pool(self.root)
        self.assertEqual(raw["count"], 2)
        with patch.dict(os.environ, JOB_AUTOMATION_ROOT=str(self.root)):
            hf.main(["--show", "0"])
        audit = json.loads((self.root / "jobs/filter_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["review_summary"]["similar_postings"], 2)
        self.assertEqual(len(audit["pool_merges"]), 1)

    def test_new_passes(self):
        file = self.root / "jobs/search/disc-example.json"
        batch = n.merge_output_file(file, [dict(self.c, application_link=self.c["url"])], "example")
        viable = set()
        self.assertEqual(dj.count_passes(self.root, self.prefs, file, set(batch["_new_keys"]), viable), 1)
        self.assertEqual(dj.count_passes(self.root, self.prefs, file, set(batch["_new_keys"]), viable), 0)

    def test_approval(self):
        url = self.c["url"]
        row = dict(self.c, job_id="demo", approval_status="approved")
        job = dict(self.c, id="demo")
        self.write("jobs/active_batch.json", [row])
        approval.require_approval(self.root, url, job)
        for candidate in [dict(job, id="other"), dict(job, apply_url=url + "2"), dict(job, status="applied")]:
            with self.assertRaises(SystemExit):
                approval.require_approval(self.root, url, candidate)
        with self.assertRaises(SystemExit):
            approval.require_approval(self.root, url + "2")
        self.write("jobs/active_batch.json", [dict(row, approval_status="pending_approval")])
        with self.assertRaises(SystemExit):
            approval.require_approval(self.root, url)
        self.write("jobs/single_approval.json", row)
        with self.assertRaises(SystemExit):
            approval.require_approval(self.root, url, job, True)
        self.write("jobs/single_approval.json", dict(row, submit_approved=True))
        approval.require_approval(self.root, url, job, True)
        self.write("jobs/applications.jsonl", dict(job, status="discovered"))
        self.assertNotIn(n.url_key(url), pool.tracked_urls(self.root))
        self.write("jobs/applications.jsonl", dict(job, status="applied"))
        with self.assertRaises(SystemExit):
            approval.require_approval(self.root, url, job, True)

    def test_provider_coverage_and_budget(self):
        import search_fetch_router
        from contextlib import redirect_stdout
        from io import StringIO

        cfg = {"sources": {"jobspy": {"max_rounds": 2}}}
        with (
            patch.object(dj, "workspace_root", return_value=self.root),
            patch.object(dj, "load_pipeline_config", return_value=cfg),
            patch.object(dj, "_run_hiringcafe", return_value={"filtered_new": 100}),
            patch.object(dj, "_run_jobspy", return_value={"filtered_new": 100}) as jobspy,
            patch.object(dj, "_run_ats", return_value={"filtered_new": 100}) as ats,
            patch.object(dj, "_run_search", return_value={"filtered_new": 100}) as search,
            patch.object(search_fetch_router, "missing_env_vars", return_value=[]),
            redirect_stdout(StringIO()),
        ):
            dj.main(["--target-new", "1"])
            self.assertEqual(jobspy.call_count, 2)
            self.assertTrue(ats.called and search.called)
            with (
                patch.object(dj, "count_passes", side_effect=lambda *a: a[-1].add("one") or 1),
                patch.object(dj, "_run_hiringcafe", return_value={"_new_keys": ["one"], "path": "fixture"}),
            ):
                dj.main(["--target-new", "1"])
            self.assertEqual(jobspy.call_count, 3)

    def test_relative_date_and_requisition(self):
        _, item = pool._new_candidate_from_normalized(
            dict(self.c, date_posted="yesterday", fetched_at="2020-01-03"), "test", "test"
        )
        self.assertEqual(item["date_posted"], "2020-01-02")
        rows = [
            dict(self.c, requisition_id="foo"),
            dict(self.c, url=self.c["url"] + "2", requisition_id="foo"),
        ]
        self.write("jobs/candidates.json", {"candidates": rows})
        with patch.dict(os.environ, JOB_AUTOMATION_ROOT=str(self.root)):
            hf.main(["--show", "0"])
        audit = json.loads((self.root / "jobs/filter_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["merges"][0]["reason"], "requisition")

    def test_history_cannot_reopen_completed_application(self):
        rows = [dict(self.c, status=status, id="demo") for status in ["applied", "shortlisted"]]
        (self.root / "jobs/applications.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        self.assertIn(n.url_key(self.c["url"]), pool.tracked_urls(self.root))

    def test_worldwide_and_foreign_eligibility(self):
        loc = self.prefs["locations"]
        loc.update(
            blocked_regions=[],
            foreign_regions=["US", "Pakistan", "UK"],
            review_international=True,
            allow_remote_global=True,
        )
        for label in ["Remote Worldwide", "Remote - India", "Kolkata"]:
            self.assertEqual(self.evaluate(location=label)[2]["decision"], "pass")
        for label in [
            "Remote - US",
            "Anywhere but India",
            "Remote outside of India",
            "London, UK",
            "Hyderabad, Pakistan",
        ]:
            self.assertEqual(self.evaluate(location=label)[2]["decision"], "review")
        self.assertFalse(
            self.evaluate(location="London, UK", description_text="No visa sponsorship available.")[0]
        )
        self.assertTrue(self.evaluate(location="London, UK", description_text="Visa sponsorship: Yes.")[0])

    def test_opt_in_board_filter(self):
        for host, board in [
            ("www.amazon.jobs", "amazon"),
            ("demo.myworkdayjobs.com", "workday"),
            ("demo.avature.net", "avature"),
            ("example.oraclecloud.com", "oraclecloud"),
        ]:
            url = "https://" + host + "/jobs/123"
            self.prefs["boards"] = {"blocked": []}
            self.assertTrue(self.evaluate(apply_url=url, board="indeed")[0])
            self.prefs["boards"]["blocked"] = [board]
            self.assertFalse(self.evaluate(apply_url=url, board="indeed")[0])

    def test_boundaries_and_negation(self):
        for text in [
            "No PHP or Laravel required.",
            "Integrate with PHP and Laravel using APIs.",
            "Our team brings 12 years of experience.",
            "Up to 6 years of experience.",
            "5+ years strongly preferred.",
        ]:
            self.assertTrue(self.evaluate(description_text=text)[0], text)
        for text in [
            "Minimum 60 months of professional experience.",
            "5+ YOE required",
            "Minimum 5 years as a developer",
            "5 or more years of experience",
        ]:
            self.assertFalse(self.evaluate(description_text=text)[0], text)
        self.prefs["experience"].update(start_month="2020-01", notice_days=30)
        for text in ["Immediate joiners only.", "Salary: 6 LPA", "Maximum 24 months only"]:
            self.assertEqual(self.evaluate(description_text=text)[2]["decision"], "review")
        self.assertEqual(self.evaluate(yoe_range={"min": 1, "max": 2})[2]["decision"], "review")
        self.assertTrue(n.parse_salary_string("₹5L fixed + ₹2L variable")["ambiguous"])
        self.assertEqual(n.parse_salary_string("Rs. 6,00,000 per annum")["currency"], "INR")

    def test_skip_overrides_old_approval(self):
        row = dict(self.c, job_id="demo", approval_status="approved")
        for status in ["skipped_pay", "skipped_experience", "blocked_question", "ignored"]:
            self.write("jobs/active_batch.json", [dict(row, outcome_status=status)])
            with self.assertRaises(SystemExit):
                approval.require_approval(self.root, row["url"])
        self.write("jobs/active_batch.json", [row])
        self.write(
            "jobs/applications.jsonl", dict(self.c, id="demo", status="skipped", updated_at="2020-01-01")
        )
        with self.assertRaises(SystemExit):
            approval.require_approval(self.root, row["url"])
        self.write("jobs/active_batch.json", [dict(row, retry_event_ids=["demo"], approved_at="2020-01-02")])
        approval.require_approval(self.root, row["url"])
        self.write(
            "jobs/applications.jsonl", dict(self.c, id="demo", status="applied", updated_at="2020-01-01")
        )
        with self.assertRaises(SystemExit):
            approval.require_approval(self.root, row["url"])

    def test_conflicting_dates_and_invalid_records(self):
        for order in [(1, 20), (20, 1)]:
            merged = {}
            for age in order:
                pool._add(
                    merged,
                    self.c["url"],
                    dict(self.c, date_posted=(self.today - datetime.timedelta(days=age)).isoformat()),
                )
            self.assertIn(
                "verify_conflicting_dates", self.evaluate(**next(iter(merged.values())))[2]["review_reasons"]
            )
        self.assertFalse(self.evaluate(date_posted="300 hours ago")[0])
        self.assertEqual(self.evaluate(date_posted="2099-01-01")[2]["decision"], "review")
        for field, value in [("location", []), ("yoe_range", "5+"), ("company", {}), ("board", 2)]:
            self.assertFalse(self.evaluate(**{field: value})[0])
