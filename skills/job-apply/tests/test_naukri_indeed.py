"""Offline unit tests for Naukri and Indeed handlers plus qa/setup_job fixes.

Run from repo root: python -m unittest discover -s skills/job-apply/tests
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SKILL_DIR = Path(__file__).resolve().parents[1]
HARNESS_DIR = SKILL_DIR / "scripts" / "harness"
sys.path.insert(0, str(HARNESS_DIR))


def _load_harness_with_dummy_answer_bank(tmp_dir: Path):
    profile = tmp_dir / "profile"
    profile.mkdir(parents=True, exist_ok=True)
    bank = {
        "personal": {
            "first_name": "Jane",
            "last_name": "Doe",
            "full_name": "Jane Doe",
            "email": "jane@example.com",
            "phone": "+919999999999",
            "phone_display": "+91-9999999999",
            "current_location": {"city": "Mumbai", "state": "Maharashtra", "country": "India"},
            "postal_address": {"street": "1 Main St", "postal_code": "400001", "country": "India"},
        },
        "compensation": {
            "currency": "INR",
            "current_ctc": 500000,
            "current_ctc_display": "INR 5,00,000 per annum",
            "expected_ctc_numeric": 1200000,
            "expected_ctc_display": "INR 12,00,000 per annum",
        },
        "availability": {"notice_period_days": 90, "notice_period_quoted_days": 30},
        "experience_summary": {"years_experience": 2, "current_company": "Acme", "current_title": "Engineer"},
    }
    (profile / "answer-bank.json").write_text(json.dumps(bank), encoding="utf-8")
    with patch.dict("os.environ", {"JOB_AUTOMATION_ROOT": str(tmp_dir)}):
        for mod in ("handlers", "qa", "lib", "setup_job"):
            sys.modules.pop(mod, None)
        import handlers
        import qa
        import setup_job
        return handlers, qa, setup_job


class NaukriIndeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.handlers, cls.qa, cls.setup_job = _load_harness_with_dummy_answer_bank(Path(cls._tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_workday_gate_and_exact_options(self):
        h = self.handlers
        self.assertIs(h.HANDLERS["workday"], h.h_workday)
        self.assertEqual(self.setup_job.infer_board("https://example.myworkdaysite.com/jobs/1"), "workday")
        page = MagicMock()
        page.inner_text.return_value = "Apply"
        for password in (True, False):
            def locator(sel):
                loc = MagicMock()
                loc.count.return_value = int(password and "password" in sel)
                return loc
            page.locator.side_effect = locator
            self.assertEqual(h._wd_detect_account_gate(page)[0], password)
        option = MagicMock()
        self.assertIsNone(h._wd_choose_option(None, [("Female", option)], "Male"))
        option.click.assert_not_called()

    def test_unconfigured_status_and_proficiency(self):
        for question in ("Current visa status", "English proficiency"):
            self.assertEqual(self.qa.resolve(question)["kind"], "unknown")

    def test_workday_review_guards(self):
        h = self.handlers
        for label, submit, terms, blocked in (
            ("Submit", False, False, False),
            ("Submit", True, True, True),
            ("Send Application", False, False, True),
        ):
            session = MagicMock()
            page = session.page
            page.url = "https://example.myworkdayjobs.com/apply"
            page.inner_text.return_value = "Current Step 5 of 5"
            page.locator.return_value.count.return_value = 0
            button = page.locator.return_value.first
            button.count.return_value = 1
            button.inner_text.return_value = label
            button.is_disabled.return_value = False
            button.is_checked.return_value = not terms
            with (
                patch.object(h.time, "sleep"),
                patch.object(h, "save_artifacts", return_value={}),
                patch.object(h, "_wd_fill_known_fields"),
                patch.object(h, "_wd_fill_experience_education"),
            ):
                result = h.h_workday(session, {"url": page.url}, ".", {"submit": submit})
            self.assertEqual(bool(result["blocked_reason"]), blocked)
            button.click.assert_not_called()

    def test_registry_and_infer_board(self):
        self.assertIn("naukri", self.handlers.HANDLERS)
        self.assertIn("indeed", self.handlers.HANDLERS)
        self.assertIs(self.handlers.HANDLERS["naukri"], self.handlers.h_naukri)
        self.assertIs(self.handlers.HANDLERS["indeed"], self.handlers.h_indeed)
        self.assertEqual(
            self.setup_job.infer_board("https://www.naukri.com/job-listings-ai-engineer-acme-123456789012"),
            "naukri",
        )
        self.assertEqual(self.setup_job.infer_board("https://in.indeed.com/viewjob?jk=abcdef"), "indeed")
        self.assertEqual(
            self.setup_job.infer_board("https://smartapply.indeed.com/beta/indeedapply/form/review-module"),
            "indeed",
        )

    def test_naukri_job_id_and_multi_apply_resp(self):
        h = self.handlers
        self.assertEqual(
            h._naukri_job_id("https://www.naukri.com/job-listings-role-co-pune-1-to-3-years-311226011429"),
            "311226011429",
        )
        self.assertEqual(
            h._naukri_job_id("https://www.naukri.com/x", {"jobDetails": {"jobId": 999888777666}}),
            "999888777666",
        )
        code, raw = h._naukri_parse_save_apply_resp(
            "https://www.naukri.com/myapply/saveApply?multiApplyResp=%7B%22111%22%3A200%2C%22222%22%3A406%7D",
            "222",
        )
        self.assertEqual(code, 406)
        self.assertEqual(raw, {"111": 200, "222": 406})
        code_ok, _ = h._naukri_parse_save_apply_resp(
            "https://www.naukri.com/myapply/saveApply?multiApplyResp=%7B%22111%22%3A200%2C%22222%22%3A406%7D",
            "111",
        )
        self.assertEqual(code_ok, 200)

    def test_naukri_drawer_visible_checks_all_drawer_elements(self):
        # Regression: ._chatBotContainer can have height 0 when .chatbot_Drawer is fixed-position.
        class FakePage:
            def evaluate(self, script):
                return script

        # Run the actual JS predicate against a tiny fake DOM via a real page is covered in E2E;
        # here we assert the selector set includes the fixed-position drawer wrapper.
        src = self.handlers._naukri_drawer_visible.__doc__ or ""
        import inspect
        code = inspect.getsource(self.handlers._naukri_drawer_visible)
        self.assertIn(".chatbot_DrawerContentWrapper", code)
        self.assertIn(".chatbot_Drawer", code)
        self.assertIn("els.some", code)

    def test_naukri_gate_detection(self):
        g = self.handlers._naukri_gate_from_state
        u = "https://www.naukri.com/job-listings-test-123456789012"
        self.assertIn("reCAPTCHA", g(u, "To continue your request please check the box to let us know you're human", has_apply=False))
        self.assertIn("reCAPTCHA", g(u, "", jobapi={"message": "recaptcha required"}, jobapi_status=406, has_apply=False))
        self.assertIn("sign-in", g(u, "Apply", jobapi={"loggedIn": False}, has_apply=True))
        self.assertIn("already applied", g(u, "Applied", has_apply=True, apply_text="Applied"))
        self.assertIn("company site", g(u, "Apply on company site", has_apply=False, has_company_site=True))
        self.assertIsNone(g(u, "Apply", jobapi={"loggedIn": True}, has_apply=True, apply_text="Apply"))

    def test_indeed_gate_and_step_kind(self):
        g = self.handlers._indeed_gate_from_state
        u = "https://in.indeed.com/viewjob?jk=abc"
        self.assertIn("Cloudflare", g(u, "Just a moment...", "Checking your browser"))
        self.assertIn("Cloudflare", g(u, "Role", "normal", has_turnstile=True))
        self.assertIn("sign-in", g("https://secure.indeed.com/auth?continue=x", "Sign in", "Sign in to apply"))
        self.assertIn("expired", g(u, "Role", "This job has expired"))
        self.assertIsNone(g(u, "SDE 2", "Apply with Indeed", has_smartapply_link=True))

        k = self.handlers._indeed_step_kind
        self.assertEqual(k("https://smartapply.indeed.com/beta/indeedapply/form/profile-location"), "location")
        self.assertEqual(k("https://smartapply.indeed.com/beta/indeedapply/form/resume-selection-module/resume-selection"), "resume")
        self.assertEqual(k("https://smartapply.indeed.com/beta/indeedapply/form/questions-module/questions/1"), "questions")
        self.assertEqual(k("https://smartapply.indeed.com/beta/indeedapply/form/review-module", "Preparing review"), "review")
        self.assertEqual(k("https://smartapply.indeed.com/beta/indeedapply/form/post-apply"), "confirmation")

    def test_qa_specific_skill_years_and_ctc_and_join_time(self):
        q = self.qa
        for prompt in (
            "How many years of NBFC experience do you have? *",
            "How many years of Node.js experience do you have? *",
            "How many years of Microservices experience do you have? *",
            "Years of experience with Kubernetes",
            "How many years of experience do you have in Large Language Model?",
            "How many years of experience do you have with LangChain and LangGraph?",
            "How many years of relevant experience do you have in Data Science / AI / ML?",
            "How many years of hands-on experience do you have in Agentic AI development?",
        ):
            ans = q.resolve(prompt, "text", None, {})
            self.assertEqual(ans["kind"], "unknown", prompt)
            self.assertIsNone(ans["value"], prompt)

        for prompt in (
            "Total years of experience",
            "How many years of work experience do you have?",
            "How many years of experience do you have?",
            "Overall IT experience (in years)",
        ):
            ans = q.resolve(prompt, "text", None, {})
            self.assertEqual(ans["value"], "2", prompt)

        # Explicit custom_answers override still wins
        ans_ov = q.resolve(
            "How many years of Node.js experience do you have? *",
            "text",
            None,
            {},
            job_overrides={"node\\.js": "1"},
        )
        self.assertEqual(ans_ov["value"], "1")

        # Combined CTC question returns both current and expected
        ctc = q.resolve("Current CTC and Expected CTC?", "textarea", None, {})
        self.assertEqual(ctc["rule"], "current_and_expected_ctc")
        self.assertIn("5,00,000", ctc["value"])
        self.assertIn("12,00,000", ctc["value"])

        # CTC asked in "Lacs per annum" must use the LPA value, not the raw rupee amount
        self.assertEqual(q.resolve("What is your current CTC in Lacs per annum?", "text", None, {})["value"], "5")
        self.assertEqual(q.resolve("What is your expected CTC in Lacs per annum?", "text", None, {})["value"], "12")

        # "residing in X or willing to relocate to X?" is a relocation yes (open to any location in India)
        reloc = q.resolve(
            "Are you currently residing in Hyderabad or willing to relocate to Hyderabad?",
            "radio", ["Yes", "No"], {},
        )
        self.assertEqual(reloc["value"], "Yes")
        self.assertEqual(q.resolve_yesno("Are you currently residing in Hyderabad or willing to relocate to Hyderabad?", {}), "Yes")
        self.assertEqual(q.resolve("Are you currently residing in Pune?", "radio", ["Yes", "No"], {})["value"], "No")

        # "How soon you Can join us?" resolves to quoted notice period
        join_ta = q.resolve("How soon you Can join us?", "textarea", None, {})
        self.assertEqual(join_ta["value"], "30 days")
        join_sel = q.resolve("How soon can you join?", "select", ["Immediate", "15-30 days", "60 days"], {})
        self.assertEqual(join_sel["value"], "30")

    def test_qa_technology_years_from_answer_bank(self):
        q = self.qa
        old = q.YOE_BY_TECH
        try:
            q.YOE_BY_TECH = {
                "python": 2, "golang": 1, "langchain": 2, "langgraph": 2,
                "large language model": 2, "fullstack development": 2,
                "generative ai": 2, "machine learning": 2, "deep learning": 2,
                "rag": 2, "llm orchestration": 2, "agentic ai development": 2,
                "react.js": 2, "express.js": 1,
            }
            cases = {
                "How many years of Python experience do you have? *": "2",
                "How many years of experience do you have in Golang?": "1",
                "How many years of experience do you have with LangChain and LangGraph?": "2",
                "How many years of experience do you have in Large Language Model?": "2",
                "How many years of experience do you have in Fullstack Development?": "2",
                "How many years of experience do you have in Generative AI?": "2",
                "How many years of work experience do you have with Agentic AI Development? *": "2",
                "How many years of RAG (Retrieval-Augmented Generation) and LLM orchestration experience (e.g., LangChain, LlamaIndex, vector databases) do you have? (Core requirement)": "2",
                # conservative: smallest documented value when several technologies match
                "How many years of experience do you have with React.js and Express.js?": "1",
            }
            for prompt, expected in cases.items():
                ans = q.resolve(prompt, "text", None, {})
                self.assertEqual(ans["value"], expected, prompt)
                self.assertEqual(ans["kind"], "number", prompt)
            # still unknown when the question names an undocumented technology
            self.assertEqual(q.resolve("How many years of Kubernetes experience do you have?", "text", None, {})["kind"], "unknown")
            # total years still works
            self.assertEqual(q.resolve("How many years of experience do you have?", "text", None, {})["value"], "2")
            # custom_answers override still wins
            ov = q.resolve("How many years of Python experience do you have?", "text", None, {}, job_overrides={"python": "3"})
            self.assertEqual(ov["value"], "3")
        finally:
            q.YOE_BY_TECH = old


if __name__ == "__main__":
    unittest.main()
