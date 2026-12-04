from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.db import IntegrityError, transaction
from django.test import TransactionTestCase
from .models import User

import re


class RegisterTests(TestCase):
    def test_register_candidate(self):
        response = self.client.post(reverse("accounts:register"), {
            "username": "newcand",
            "email": "newcand@example.com",
            "role": "candidate",
            "password1": "StrongPass123!",
            "password2": "StrongPass123!",
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username="newcand")
        self.assertEqual(user.role, "candidate")
        self.assertTrue(user.check_password("StrongPass123!"))

    def test_register_employer(self):
        response = self.client.post(reverse("accounts:register"), {
            "username": "newemp",
            "email": "newemp@example.com",
            "role": "employer",
            "password1": "StrongPass123!",
            "password2": "StrongPass123!",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(username="newemp").role, "employer")

    def test_duplicate_username_rejected(self):
        User.objects.create_user(username="dup", email="a@a.com", password="x")
        response = self.client.post(reverse("accounts:register"), {
            "username": "dup",
            "email": "b@b.com",
            "role": "candidate",
            "password1": "StrongPass123!",
            "password2": "StrongPass123!",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username="dup").count(), 1)

    def test_duplicate_email_rejected(self):
        User.objects.create_user(username="first", email="same@example.com", password="x")
        response = self.client.post(reverse("accounts:register"), {
            "username": "second",
            "email": "SAME@example.com",   # case-insensitive
            "role": "candidate",
            "password1": "StrongPass123!",
            "password2": "StrongPass123!",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="second").exists())


class LoginLogoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="logintest", email="login@example.com",
            password="testpass123", role="candidate",
        )

    def test_login_success_redirects(self):
        response = self.client.post(reverse("accounts:login"), {
            "username": "logintest",
            "password": "testpass123",
        })
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse("accounts:dashboard"))

    def test_login_wrong_password_fails(self):
        response = self.client.post(reverse("accounts:login"), {
            "username": "logintest",
            "password": "wrongpass",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_logout_requires_post(self):
        # GET on LogoutView should not log out (Django 5 returns 405)
        self.client.login(username="logintest", password="testpass123")
        response = self.client.get(reverse("accounts:logout"))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(self.client.session.get("_auth_user_id"))

    def test_logout_post_works(self):
        self.client.login(username="logintest", password="testpass123")
        response = self.client.post(reverse("accounts:logout"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)


class PasswordStorageTests(TestCase):
    def test_password_is_hashed(self):
        user = User.objects.create_user(
            username="hashme", email="hash@example.com",
            password="testpass123", role="candidate",
        )
        self.assertNotEqual(user.password, "testpass123")
        self.assertTrue(user.password.startswith("pbkdf2_"))
        self.assertTrue(user.check_password("testpass123"))

    def test_password_hash_never_rendered(self):
        user = User.objects.create_user(
            username="nohash", email="nohash@example.com",
            password="testpass123", role="candidate",
        )
        self.client.login(username="nohash", password="testpass123")
        for name in ("accounts:dashboard", "accounts:candidate_profile"):
            response = self.client.get(reverse(name))
            self.assertNotContains(response, user.password)
            self.assertNotContains(response, "testpass123")


class AuthRequiredTests(TestCase):
    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)

    def test_candidate_sees_candidate_dashboard(self):
        User.objects.create_user(
            username="c1", email="c1@example.com",
            password="testpass123", role="candidate",
        )
        self.client.login(username="c1", password="testpass123")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertTemplateUsed(response, "accounts/candidate_dashboard.html")

    def test_employer_sees_employer_dashboard(self):
        User.objects.create_user(
            username="e1", email="e1@example.com",
            password="testpass123", role="employer",
        )
        self.client.login(username="e1", password="testpass123")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertTemplateUsed(response, "accounts/employer_dashboard.html")

class ProfileTests(TestCase):
    def test_candidate_can_edit_own_profile(self):
        u = User.objects.create_user(username="cp", email="cp@e.com",
                                     password="pw", role="candidate")
        self.client.login(username="cp", password="pw")
        response = self.client.post(reverse("accounts:candidate_profile"), {
            "display_name": "Alice",
            "skills": "Python, SQL",
            "resume_text": "Experienced dev.",
        })
        self.assertEqual(response.status_code, 302)
        u.candidate_profile.refresh_from_db()
        self.assertEqual(u.candidate_profile.display_name, "Alice")
        self.assertEqual(u.candidate_profile.skills, ["Python", "SQL"])

    def test_resume_saved_viewed_and_replaced(self):
        u = User.objects.create_user(username="rs", email="rs@e.com",
                                     password="pw", role="candidate")
        self.client.login(username="rs", password="pw")
        url = reverse("accounts:candidate_profile")
        self.client.post(url, {"display_name": "R", "skills": "Python", "resume_text": "First resume"})
        u.candidate_profile.refresh_from_db()
        self.assertEqual(u.candidate_profile.resume_text, "First resume")
        self.assertContains(self.client.get(url), "First resume")
        self.client.post(url, {"display_name": "R", "skills": "Python", "resume_text": "Second resume"})
        u.candidate_profile.refresh_from_db()
        self.assertEqual(u.candidate_profile.resume_text, "Second resume")
    
    def test_resume_whitespace_preserved(self):
        """Issue #66: the raw-text resume must be stored exactly as submitted,
        including first-line indentation and trailing blank lines."""
        u = User.objects.create_user(username="ws", email="ws@e.com",
                                     password="pw", role="candidate")
        self.client.login(username="ws", password="pw")
        url = reverse("accounts:candidate_profile")
        resume = "    ALICE EXAMPLE\r\n    Backend engineer\r\n\r\nEXPERIENCE\r\n  - 5 years Python\r\n\r\n"
        response = self.client.post(url, {
            "display_name": "Alice", "skills": "Python, SQL", "resume_text": resume,
        })
        self.assertEqual(response.status_code, 302)
        u.candidate_profile.refresh_from_db()
        self.assertEqual(u.candidate_profile.resume_text, resume)
        # Re-opening Edit Profile must show the same text, so a later save doesn't alter it.
        self.assertEqual(self.client.get(url).context["form"]["resume_text"].value(), resume)

    def test_candidate_profile_403_for_employer(self):
        u = User.objects.create_user(username="ep", email="ep@e.com",
                                     password="pw", role="employer")
        self.client.login(username="ep", password="pw")
        response = self.client.get(reverse("accounts:candidate_profile"))
        self.assertEqual(response.status_code, 403)

    def test_employer_can_edit_own_profile(self):
        u = User.objects.create_user(username="em", email="em@e.com",
                                     password="pw", role="employer")
        self.client.login(username="em", password="pw")
        response = self.client.post(reverse("accounts:employer_profile"), {
            "company_name": "Honk Inc",
            "description": "We honk.",
        })
        self.assertEqual(response.status_code, 302)
        u.employer_profile.refresh_from_db()
        self.assertEqual(u.employer_profile.company_name, "Honk Inc")

    def test_employer_profile_403_for_candidate(self):
        u = User.objects.create_user(username="c2", email="c2@e.com",
                                     password="pw", role="candidate")
        self.client.login(username="c2", password="pw")
        response = self.client.get(reverse("accounts:employer_profile"))
        self.assertEqual(response.status_code, 403)

    def test_profile_requires_login(self):
        response = self.client.get(reverse("accounts:candidate_profile"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_root_redirects_to_home(self):
        response = self.client.get("/")
        self.assertRedirects(response, reverse("accounts:home"), fetch_redirect_response=False)
    
    def test_profile_name_fields_have_no_browser_maxlength(self):
        """Issue #62: display_name and company_name must not carry a UTF-16 maxlength."""
        User.objects.create_user(username="ml_c", email="ml_c@e.com", password="pw", role="candidate")
        self.client.login(username="ml_c", password="pw")
        response = self.client.get(reverse("accounts:candidate_profile"))
        self.assertContains(response, 'name="display_name"')   # the input is really on this page
        self.assertNotContains(response, "maxlength")
        self.client.logout()

        User.objects.create_user(username="ml_e", email="ml_e@e.com", password="pw", role="employer")
        self.client.login(username="ml_e", password="pw")
        response = self.client.get(reverse("accounts:employer_profile"))
        self.assertContains(response, 'name="company_name"')
        self.assertNotContains(response, "maxlength")

class EmailUniquenessRaceTests(TransactionTestCase):
    """FP-AUTH-1: email uniqueness enforced at the DB level, not just the form."""

    def test_duplicate_email_at_db_level_raises_integrity_error(self):
        User.objects.create_user(
            username="first", email="dup@example.com", password="pw"
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(
                    username="second", email="dup@example.com", password="pw"
                )
        self.assertEqual(
            User.objects.filter(email__iexact="dup@example.com").count(), 1
        )

    def test_case_insensitive_duplicate_raises(self):
        User.objects.create_user(
            username="first", email="dup@example.com", password="pw"
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(
                    username="second", email="DUP@example.com", password="pw"
                )

class RegisterRaceTests(TestCase):
    """Issue #53 / FP-AUTH-1: the concurrent same-username registration conflict path. When two
    registrations both pass form validation for the same username but the DB unique constraint
    fires on insert, register() must yield exactly one account plus a 'username' form error — the
    IntegrityError branch of accounts/views.py::register — not a 500."""
 
    def test_concurrent_same_username_one_wins_one_form_error(self):
        from unittest.mock import patch
        from accounts.forms import RegisterForm
        # The winner already holds the username.
        User.objects.create_user(
            username="racer", email="winner@example.com", password="pw", role="candidate"
        )
        # Simulate the TOCTOU window: the loser's form passed uniqueness validation (the username
        # looked free), so bypass the two uniqueness pre-checks and let the DB constraint fire
        # inside register()'s transaction.atomic() save. The loser's email is distinct, so the
        # conflict is specifically on the username constraint.
        with patch.object(RegisterForm, "clean_username", lambda self: self.cleaned_data.get("username")), \
             patch.object(User, "validate_unique", lambda self, exclude=None: None):
            resp = self.client.post(reverse("accounts:register"), {
                "username": "racer",
                "email": "loser@example.com",
                "role": "candidate",
                "password1": "Sup3rSecret!",
                "password2": "Sup3rSecret!",
            })
        self.assertEqual(resp.status_code, 200)                              # re-rendered form, not a 500
        self.assertEqual(User.objects.filter(username="racer").count(), 1)   # exactly one account
        # the error must come from register()'s IntegrityError handler, not form-level validation
        self.assertIn("That username is already taken.", resp.context["form"].errors["username"])

    def test_concurrent_same_email_containing_username_reports_email(self):
        """Issue #54: when two registrations race for the same email and that email contains the
        substring 'username', the loser must still get the EMAIL conflict on the email field."""
        from unittest.mock import patch
        from accounts.forms import RegisterForm
        # The winner holds an email that contains "username".
        User.objects.create_user(
            username="winner", email="username1@example.com", password="pw", role="candidate"
        )
        # The loser uses a FREE username but the same email; bypass the email/uniqueness pre-checks
        # so the DB email constraint (uniq_user_email_ci) is what fires inside register()'s atomic().
        with patch.object(RegisterForm, "clean_email", lambda self: self.cleaned_data["email"].strip().lower()), \
             patch.object(User, "validate_unique", lambda self, exclude=None: None), \
             patch.object(User, "validate_constraints", lambda self, exclude=None: None):
            resp = self.client.post(reverse("accounts:register"), {
                "username": "loser_free",
                "email": "username1@example.com",
                "role": "candidate",
                "password1": "Zx9!long-pass",
                "password2": "Zx9!long-pass",
            })
        self.assertEqual(resp.status_code, 200)
        form = resp.context["form"]
        self.assertIn("email", form.errors)          # reported on the EMAIL field
        self.assertNotIn("username", form.errors)    # NOT misclassified as a username conflict
        self.assertIn("An account with that email already exists.", form.errors["email"])
        self.assertEqual(User.objects.filter(username="loser_free").count(), 0)  # free username untouched        

class DashboardCalendarTests(TestCase):
    """Issue #12: dashboard calendar uses UTC and auto-jumps to the month of the first upcoming interview."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from accounts.models import CandidateProfile
        from jobs.models import Application, Booking, Job, Slot

        self.emp = User.objects.create_user(
            username="cal_emp", email="cal_emp@example.com",
            password="pw", role="employer",
        )
        self.cand = User.objects.create_user(
            username="cal_cand", email="cal_cand@example.com",
            password="pw", role="candidate",
        )
        CandidateProfile.objects.create(user=self.cand, display_name="Cal Cand", skills=["Python"])

        job = Job.objects.create(employer=self.emp, title="Cal Job", description="d", required_skills=[])
        app = Application.objects.create(candidate=self.cand, job=job, status="interviewing")

        # A booking ~1 year out — in a different month from "now", so the calendar must auto-jump.
        start = (timezone.now() + timedelta(days=365)).replace(microsecond=0)
        slot = Slot.objects.create(
            employer=self.emp,
            start_time=start,
            end_time=start + timedelta(minutes=30),
        )
        Booking.objects.create(application=app, slot=slot)

    def test_candidate_dashboard_uses_utc_today(self):
        self.client.login(username="cal_cand", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "getUTCFullYear")
        self.assertContains(response, "getUTCMonth")
        self.assertContains(response, "getUTCDate")

    def test_candidate_dashboard_auto_jumps_to_upcoming_interview(self):
        self.client.login(username="cal_cand", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "upcoming")
        self.assertContains(response, "iv.time.split")

    def test_employer_dashboard_uses_utc_today(self):
        self.client.login(username="cal_emp", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "getUTCFullYear")

    def test_employer_dashboard_auto_jumps_to_upcoming_interview(self):
        self.client.login(username="cal_emp", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "upcoming")
        self.assertContains(response, "iv.time.split")

    def test_candidate_dashboard_has_month_navigation(self):
        self.client.login(username="cal_cand", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, 'id="cal-prev"')
        self.assertContains(response, 'id="cal-next"')

    def test_employer_dashboard_has_month_navigation(self):
        self.client.login(username="cal_emp", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, 'id="cal-prev"')
        self.assertContains(response, 'id="cal-next"')

    def test_candidate_calendar_filters_on_end_time(self):
        """Issue #33: same-day ended interviews must not count as upcoming."""
        self.client.login(username="cal_cand", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "iv.time.split")
        self.assertContains(response, "getTime() > nowMs")

    def test_employer_calendar_filters_on_end_time(self):
        """Issue #33: same-day ended interviews must not count as upcoming."""
        self.client.login(username="cal_emp", password="pw")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "iv.time.split")
        self.assertContains(response, "getTime() > nowMs")

class RecommendedJobsLongCompanyTests(TestCase):
    """Issue #76: a long company name must not squeeze the job title or hide the
    match score in the candidate dashboard's Recommended Jobs card."""

    def setUp(self):
        from accounts.models import CandidateProfile, EmployerProfile
        from jobs.models import Job
        emp = User.objects.create_user(
            username="lc_emp", email="lc_emp@e.com", password="pw", role="employer")
        EmployerProfile.objects.create(user=emp, company_name="A" * 120)
        Job.objects.create(employer=emp, title="Backend Engineer",
                           description="d", required_skills=[])
        cand = User.objects.create_user(
            username="lc_cand", email="lc_cand@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=cand, display_name="LC", skills=[])
        self.client.login(username="lc_cand", password="pw")
        self.html = self.client.get(reverse("accounts:dashboard")).content.decode()

    def test_long_company_row_is_rendered_in_scoped_list(self):
        self.assertIn("A" * 120, self.html)
        self.assertIn('class="mini-list rec-list"', self.html)

    def test_meta_can_shrink_and_is_capped(self):
        rule = re.search(r"\.rec-list \.mini-meta\s*\{([^}]*)\}", self.html)
        self.assertIsNotNone(rule)
        self.assertRegex(rule.group(1), r"flex:\s*0 1 auto")
        self.assertIn("max-width: 50%", rule.group(1))
        self.assertIn("min-width: 0", rule.group(1))

class OvernightInterviewDisplayTests(TestCase):
    """Issue #46: a 30-min slot that crosses midnight UTC must carry its end date so the
    label is unambiguous and the calendar dates/filters it on the real end day."""
 
    def setUp(self):
        from datetime import datetime, timedelta, timezone as dt_tz
        from django.utils import timezone
        from accounts.models import CandidateProfile
        from jobs.models import Application, Booking, Job, Slot
 
        self.emp = User.objects.create_user(
            username="on_emp", email="on_emp@e.com", password="pw", role="employer")
        self.cand = User.objects.create_user(
            username="on_cand", email="on_cand@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.cand, display_name="On Cand", skills=["Python"])
        job = Job.objects.create(employer=self.emp, title="Night Job", description="d", required_skills=[])
        app = Application.objects.create(candidate=self.cand, job=job, status="interviewing")
 
        day = (timezone.now() + timedelta(days=30)).date()
        self.start = datetime(day.year, day.month, day.day, 23, 45, tzinfo=dt_tz.utc)
        self.end = self.start + timedelta(minutes=30)
        slot = Slot.objects.create(employer=self.emp, start_time=self.start, end_time=self.end)
        Booking.objects.create(application=app, slot=slot)

    def test_dashboard_interview_carries_distinct_end_date(self):
        self.client.login(username="on_cand", password="pw")
        resp = self.client.get(reverse("accounts:dashboard"))
        interviews = resp.context["interviews"]
        self.assertEqual(len(interviews), 1)
        iv = interviews[0]
        self.assertEqual(iv["date"], self.start.strftime("%Y-%m-%d"))
        self.assertEqual(iv["end_date"], self.end.strftime("%Y-%m-%d"))
        self.assertNotEqual(iv["date"], iv["end_date"])
        self.assertContains(resp, "iv.end_date")
 
    def test_my_applications_label_shows_end_date_for_overnight(self):
        self.client.login(username="on_cand", password="pw")
        resp = self.client.get(reverse("jobs:my_applications"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.end.strftime("%Y-%m-%d %H:%M"))

from django.test import Client


class AnonymousPostContractTests(TestCase):
    """FP-AUTH-3 / issue #19: anonymous POSTs to protected routes.

    A well-formed anonymous POST (valid CSRF token, no session) passes CSRF
    and hits @login_required, which redirects to login per SPEC.md §3.
    A malformed anonymous POST (no CSRF token) is rejected by the CSRF
    middleware with 403 — correct CSRF behaviour, not a missing-auth
    response. Reordering middleware to make the no-token case 302 would
    weaken CSRF protection, which the issue explicitly asks to avoid.
    """

    POST_ROUTES = [
        ("jobs:job_create", []),
        ("jobs:job_edit", [999]),
        ("jobs:job_delete", [999]),
        ("jobs:slot_create", []),
        ("jobs:slot_delete", [999]),
        ("jobs:apply_to_job", [999]),
        ("jobs:book_slot", [999]),
        ("jobs:update_application_status", [999]),
    ]

    def _csrf_client(self):
        """A test client that enforces CSRF, with a valid token in its jar."""
        c = Client(enforce_csrf_checks=True)
        c.get(reverse("accounts:login"))   # sets the csrftoken cookie
        return c

    def test_anonymous_post_with_csrf_redirects_to_login(self):
        for name, args in self.POST_ROUTES:
            with self.subTest(route=name):
                c = self._csrf_client()
                token = c.cookies["csrftoken"].value
                response = c.post(reverse(name, args=args),
                                  {"csrfmiddlewaretoken": token})
                self.assertEqual(response.status_code, 302, name)
                self.assertIn("/accounts/login/", response.url, name)
                self.assertIn("next=", response.url, name)

    def test_anonymous_post_without_csrf_returns_403(self):
        for name, args in self.POST_ROUTES:
            with self.subTest(route=name):
                c = Client(enforce_csrf_checks=True)
                response = c.post(reverse(name, args=args), {})
                self.assertEqual(response.status_code, 403, name)

class PageScrollRegressionTests(TestCase):
    """Issue #31: page-level `overflow-y: hidden` blocked window scrolling in
    short viewports (1280x450), hiding the calendar controls and day grid.

    Card-level overflow rules (.dash-card, .mini-scroll, ...) are intentional
    and allowed; only rules on the page root/wrappers are checked.
    """

    PAGE_LEVEL_SELECTORS = {"html", "body", ":root", "main", ".dash-wrap"}
    CLIP = r"overflow(?:-y)?\s*:\s*(?:hidden|clip)\b"

    PAGES = [
        ("candidate", "accounts:dashboard"),        # accounts - candidate dashboard
        ("employer",  "accounts:dashboard"),        # accounts - employer dashboard
        ("candidate", "jobs:candidate_dashboard"),  # jobs - candidate dashboard
        ("employer",  "jobs:job_list"),             # jobs - job list (employer only)
        ("candidate", "jobs:my_applications"),      # jobs - my applications
        ("employer",  "jobs:slot_list"),            # jobs - slot list (employer only)
    ]

    @classmethod
    def page_level_clipping(cls, html):
        """Return descriptions of any page-level rule that clips vertical overflow."""
        problems = []
        for style in re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I):
            for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", style):
                names = {s.strip().lower() for s in selector.split(",")}
                if names & cls.PAGE_LEVEL_SELECTORS and re.search(cls.CLIP, body, re.I):
                    problems.append(f"{selector.strip()} {{ {body.strip()} }}")
        for tag in re.findall(r"<(?:html|body)\b[^>]*>", html, re.I):
            if re.search(r'style="[^"]*' + cls.CLIP, tag, re.I):
                problems.append(tag)
        return problems

    def setUp(self):
        self.users = {
            "candidate": User.objects.create_user(
                username="scroll_cand", email="scroll_cand@example.com",
                password="pw", role="candidate"),
            "employer": User.objects.create_user(
                username="scroll_emp", email="scroll_emp@example.com",
                password="pw", role="employer"),
        }

    def test_checker_detects_the_original_bug(self):
        """Guard the guard: the helper must flag the pre-fix markup."""
        self.assertTrue(self.page_level_clipping(
            "<style>html, body { overflow-y: hidden; }</style>"))
        self.assertTrue(self.page_level_clipping(
            '<html><body style="overflow-y: hidden">'))

    def test_checker_allows_card_level_overflow(self):
        ok = "<style>.dash-card { overflow-y: auto; } .mini-scroll { overflow-y: auto; }</style>"
        self.assertEqual(self.page_level_clipping(ok), [])

    def test_pages_do_not_block_page_scrolling(self):
        for role, url_name in self.PAGES:
            with self.subTest(role=role, page=url_name):
                self.client.login(username=self.users[role].username, password="pw")
                response = self.client.get(reverse(url_name))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.page_level_clipping(response.content.decode()), [],
                    f"{url_name} ({role}) clips page scrolling",
                )
                self.client.logout()
 
class MalformedSessionCookieTests(TestCase):
    """Issue #93: a session cookie containing a NUL byte must be treated as no session,
    not crash. PostgreSQL rejects a NUL byte in a text parameter, so the session lookup
    would otherwise raise DataError and return HTTP 500 on every page -- including the
    public home and login pages -- before authentication. SPEC.md section 3 / FP-AUTH-3
    require an unknown or malformed session cookie to behave like no session."""
 
    # Django's cookie parser decodes the \000 escape in a quoted value to a NUL byte.
    NUL_COOKIE = 'sessionid="abcdefgh\\000ijk"'
 
    def test_nul_byte_session_cookie_does_not_crash_public_pages(self):
        for name in ("accounts:home", "accounts:login"):
            with self.subTest(page=name):
                resp = self.client.get(reverse(name), HTTP_COOKIE=self.NUL_COOKIE)
                self.assertEqual(resp.status_code, 200)
 
    def test_nul_byte_session_cookie_dashboard_redirects_to_login(self):
        resp = self.client.get(reverse("accounts:dashboard"), HTTP_COOKIE=self.NUL_COOKIE)
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])
 
class StaticPathTraversalTests(SimpleTestCase):
    """Issue #83: runserver --insecure serves static files through StaticFilesHandler,
    which runs before Django's middleware and only converts Http404. A /static/ path
    decoding to a '..' segment makes the finder raise SuspiciousFileOperation, which
    escapes as an unauthenticated HTTP 500. SafeStaticFilesHandler maps it to 404 --
    the same as any other /static/ path that resolves to nothing (SPEC.md section 3)."""
 
    def _safe_handler(self):
        from django.core.handlers.wsgi import WSGIHandler
        from accounts.staticfiles_handler import SafeStaticFilesHandler
        return SafeStaticFilesHandler(WSGIHandler())
 
    def test_encoded_dotdot_static_path_returns_404(self):
        from django.test import RequestFactory
        handler = self._safe_handler()
        for path in (
            "/static/%2e%2e",
            "/static/%2e%2e/config/settings.py",
            "/static/x/%2e%2e/%2e%2e/manage.py",
        ):
            with self.subTest(path=path):
                resp = handler.get_response(RequestFactory().get(path))
                self.assertEqual(resp.status_code, 404)
 
    def test_missing_static_file_still_returns_404(self):
        from django.test import RequestFactory
        resp = self._safe_handler().get_response(RequestFactory().get("/static/nonexistent.css"))
        self.assertEqual(resp.status_code, 404)
    
    def test_stock_handler_raises_suspicious_operation(self):
        # Pins the regression cause: the stock StaticFilesHandler raises
        # SuspiciousFileOperation (which runserver turns into a 500) for the same input.
        from django.test import RequestFactory
        from django.contrib.staticfiles.handlers import StaticFilesHandler
        from django.core.handlers.wsgi import WSGIHandler
        from django.core.exceptions import SuspiciousFileOperation
        base = StaticFilesHandler(WSGIHandler())
        with self.assertRaises(SuspiciousFileOperation):
            base.get_response(RequestFactory().get("/static/%2e%2e/config/settings.py"))