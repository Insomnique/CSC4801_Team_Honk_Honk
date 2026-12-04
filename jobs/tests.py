from django.test import SimpleTestCase
from django.test import TransactionTestCase

from .matching import (
    candidate_job_sort_key,
    employer_applicant_sort_key,
    match_score,
    normalize_skills,
)

from datetime import timedelta
from django.utils import timezone

from django.db import IntegrityError

from django.test import TestCase
from django.urls import reverse
from accounts.models import User
from .models import Job, Application, Slot, Booking
from django.db import IntegrityError, OperationalError, transaction

def _slot_window(offset):
    """Start/end for a valid 30-minute slot, computed from one clock reading."""
    start = timezone.now() + offset
    return {"start_time": start, "end_time": start + timedelta(minutes=30)}

class NormalizeSkillsTests(SimpleTestCase):
    def test_trims_lowercases_dedupes(self):
        self.assertEqual(
            normalize_skills([" Python ", "python", "SQL", ""]),
            {"python", "sql"},
        )

    def test_none_and_empty(self):
        self.assertEqual(normalize_skills(None), set())
        self.assertEqual(normalize_skills([]), set())
        self.assertEqual(normalize_skills([None, "", "   "]), set())


class MatchScoreRequiredExamplesTests(SimpleTestCase):
    """The four examples required by FP-MATCH-1."""

    def test_full_match(self):
        self.assertEqual(match_score(["Python", "SQL"], ["Python", "SQL"]), 100)

    def test_half_match(self):
        self.assertEqual(match_score(["Python"], ["Python", "SQL"]), 50)

    def test_no_match(self):
        self.assertEqual(match_score(["Rust"], ["Python", "SQL"]), 0)

    def test_empty_required(self):
        self.assertEqual(match_score(["anything"], []), 100)


class MatchScoreEdgeCaseTests(SimpleTestCase):
    def test_floor_not_round(self):
        # 2 of 3 = 66.66..., floor to 66
        self.assertEqual(match_score(["a", "b"], ["a", "b", "c"]), 66)

    def test_normalization_applies(self):
        self.assertEqual(match_score([" PYTHON "], ["python"]), 100)

    def test_duplicates_in_required_dont_inflate(self):
        # Required with duplicates normalizes to {python}; candidate has python => 100
        self.assertEqual(match_score(["Python"], ["Python", "python", "PYTHON"]), 100)

    def test_empty_candidate_nonempty_required(self):
        self.assertEqual(match_score([], ["python"]), 0)

    def test_both_empty(self):
        self.assertEqual(match_score([], []), 100)

    def test_score_is_int_in_range(self):
        s = match_score(["a", "b", "c"], ["a", "b", "c", "d", "e"])
        self.assertIsInstance(s, int)
        self.assertGreaterEqual(s, 0)
        self.assertLessEqual(s, 100)


# --- Tie-breaker tests use lightweight stand-ins, no DB needed ---

class _FakeJob:
    def __init__(self, id, title):
        self.id = id
        self.title = title

class CandidateSortKeyTests(SimpleTestCase):
    def test_higher_score_first(self):
        jobs = [(_FakeJob(1, "A"), 80), (_FakeJob(2, "B"), 90)]
        pairs = [(score, job) for job, score in jobs]
        sorted_pairs = sorted(pairs, key=candidate_job_sort_key)
        self.assertEqual([j.id for _, j in sorted_pairs], [2, 1])

    def test_tie_broken_by_case_insensitive_title(self):
        pairs = [(50, _FakeJob(1, "banana")), (50, _FakeJob(2, "Apple"))]
        sorted_pairs = sorted(pairs, key=candidate_job_sort_key)
        self.assertEqual([j.title for _, j in sorted_pairs], ["Apple", "banana"])

    def test_tie_broken_by_stable_id(self):
        pairs = [(50, _FakeJob(3, "Same")), (50, _FakeJob(1, "same"))]
        sorted_pairs = sorted(pairs, key=candidate_job_sort_key)
        self.assertEqual([j.id for _, j in sorted_pairs], [1, 3])


class EmployerSortKeyTests(TestCase):
    """FP-MATCH-1 employer tie-break, using the same real objects the applicants page sorts."""

    def setUp(self):
        from accounts.models import CandidateProfile
        self.emp = User.objects.create_user(username="sk_emp", email="sk_emp@e.com", password="pw", role="employer")
        self.job = Job.objects.create(employer=self.emp, title="SK", description="d", required_skills=[])
        self.CandidateProfile = CandidateProfile

    def _applicant(self, username, display_name):
        user = User.objects.create_user(username=username, email=f"{username}@e.com", password="pw", role="candidate")
        self.CandidateProfile.objects.create(user=user, display_name=display_name, skills=[])
        return Application.objects.create(candidate=user, job=self.job)
    def test_higher_score_first(self):
        low, high = self._applicant("low_u", "Low"), self._applicant("high_u", "High")
        ordered = sorted([(80, low), (90, high)], key=employer_applicant_sort_key)
        self.assertEqual([a.candidate.username for _, a in ordered], ["high_u", "low_u"])

    def test_tie_broken_by_case_insensitive_name(self):
        # Sorted by display name, not username: z_user ("adam") comes before a_user ("Zoe").
        zoe, adam = self._applicant("a_user", "Zoe"), self._applicant("z_user", "adam")
        ordered = sorted([(50, zoe), (50, adam)], key=employer_applicant_sort_key)
        self.assertEqual([a.candidate.candidate_profile.display_name for _, a in ordered], ["adam", "Zoe"])

    def test_tie_broken_by_stable_id(self):
        first, second = self._applicant("same_1", "Same"), self._applicant("same_2", "same")
        ordered = sorted([(50, second), (50, first)], key=employer_applicant_sort_key)
        self.assertEqual([a.candidate.id for _, a in ordered], [first.candidate.id, second.candidate.id])

    def test_falls_back_to_username_without_display_name(self):
        named, unnamed = self._applicant("zz_named", "Bob"), self._applicant("aa_unnamed", "")
        ordered = sorted([(50, named), (50, unnamed)], key=employer_applicant_sort_key)
        self.assertEqual([a.candidate.username for _, a in ordered], ["aa_unnamed", "zz_named"])

from accounts.models import User
from .models import Job


class JobCrudTests(TestCase):
    def setUp(self):
        self.emp = User.objects.create_user(
            username="emp1", email="e1@e.com", password="pw", role="employer"
        )
        self.other_emp = User.objects.create_user(
            username="emp2", email="e2@e.com", password="pw", role="employer"
        )
        self.cand = User.objects.create_user(
            username="cand1", email="c1@e.com", password="pw", role="candidate"
        )

    def test_applicants_popup_navigates_to_login_on_session_expiry(self):
        # Issue #79: when the employer's session has expired, the Applicants popup's
        # fetch() silently follows the 302 to /accounts/login/ (res.ok === true), so the
        # handler must detect the followed redirect and send the whole window to login
        # rather than injecting the login HTML into the modal. FP-AUTH-3 / FP-EMP-3.
        self.client.login(username="emp1", password="pw")
        resp = self.client.get(reverse("jobs:job_list"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("res.redirected", body)
        self.assertIn("/accounts/login/", body)
        self.assertIn("window.location.href = res.url", body)

    def test_employer_can_create_job(self):
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_create"), {
            "title": "Backend Dev",
            "description": "Write code.",
            "required_skills": "Python, SQL",
        })
        self.assertEqual(response.status_code, 302)
        job = Job.objects.get(title="Backend Dev")
        self.assertEqual(job.employer, self.emp)
        self.assertEqual(job.required_skills, ["Python", "SQL"])

    def test_empty_title_rejected(self):
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_create"), {
            "title": "", "description": "x", "required_skills": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Job.objects.count(), 0)

    def test_employer_list_shows_only_own_jobs(self):
        Job.objects.create(employer=self.emp, title="MyOnlyJob", description="x")
        Job.objects.create(employer=self.other_emp, title="NotMineJob", description="x")
        self.client.login(username="emp1", password="pw")
        response = self.client.get(reverse("jobs:job_list"))
        self.assertContains(response, "MyOnlyJob")
        self.assertNotContains(response, "NotMineJob")

    def test_job_form_submit_guards_against_stale_response(self):
        """Issue #55: the job form submit handler must drop a superseded response, so a late edit
        400 can't pop an error over a different, valid new-job draft. Guard mirrors applGeneration (#17)."""
        self.client.login(username="emp1", password="pw")
        js = self.client.get(reverse("jobs:job_list")).content.decode()
        self.assertIn("jobFormGeneration", js)                          # generation counter exists
        self.assertIn("const myGen = jobFormGeneration;", js)           # captured at submit time
        self.assertIn("if (myGen !== jobFormGeneration) return;", js)   # late responses are dropped        

    def test_edit_own_job(self):
        job = Job.objects.create(employer=self.emp, title="Old", description="x")
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_edit", args=[job.pk]), {
            "title": "New", "description": "x", "required_skills": "",
        })
        self.assertEqual(response.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.title, "New")

    def test_edit_other_employers_job_403(self):
        job = Job.objects.create(employer=self.other_emp, title="X", description="x")
        self.client.login(username="emp1", password="pw")
        response = self.client.get(reverse("jobs:job_edit", args=[job.pk]))
        self.assertEqual(response.status_code, 403)

    def test_delete_own_empty_job_soft_deletes(self):
        job = Job.objects.create(employer=self.emp, title="X", description="x")
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_delete", args=[job.pk]))
        self.assertEqual(response.status_code, 302)
        job.refresh_from_db()
        self.assertTrue(job.is_deleted)

    def test_delete_other_employers_job_403(self):
        job = Job.objects.create(employer=self.other_emp, title="X", description="x")
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_delete", args=[job.pk]))
        self.assertEqual(response.status_code, 403)

    def test_missing_job_returns_404(self):
        self.client.login(username="emp1", password="pw")
        response = self.client.get(reverse("jobs:job_edit", args=[99999]))
        self.assertEqual(response.status_code, 404)

    def test_candidate_cannot_access_employer_jobs(self):
        self.client.login(username="cand1", password="pw")
        response = self.client.get(reverse("jobs:job_list"))
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_redirected(self):
        response = self.client.get(reverse("jobs:job_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)
    
    def test_title_with_line_break_rejected_on_create(self):
        """Issue #69: a title the single-line edit popup cannot round-trip must not be stored."""
        self.client.login(username="emp1", password="pw")
        for bad in ("Backend\nEngineer", "Data\r\nAnalyst"):
            with self.subTest(title=bad):
                response = self.client.post(reverse("jobs:job_create"), {
                    "title": bad, "description": "d", "required_skills": "",
                })
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "single line")
        self.assertEqual(Job.objects.count(), 0)

    def test_title_with_line_break_rejected_on_edit(self):
        job = Job.objects.create(employer=self.emp, title="Original", description="x")
        self.client.login(username="emp1", password="pw")
        response = self.client.post(
            reverse("jobs:job_edit", args=[job.pk]),
            {"title": "Back\nend", "description": "x", "required_skills": ""},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400)
        job.refresh_from_db()
        self.assertEqual(job.title, "Original")

    def test_description_only_edit_keeps_title(self):
        job = Job.objects.create(employer=self.emp, title="One line title", description="old")
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_edit", args=[job.pk]), {
            "title": "One line title", "description": "new", "required_skills": "",
        })
        self.assertEqual(response.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.title, "One line title")
        self.assertEqual(job.description, "new")
    
    def test_job_title_has_no_browser_maxlength_and_long_title_saves(self):
        """Issue #62: the HTML maxlength counts UTF-16 units and would cut a valid title."""
        self.client.login(username="emp1", password="pw")
        html = self.client.get(reverse("jobs:job_create")).content.decode()
        self.assertNotIn('maxlength="200"', html)
        title = "Backend Engineer " + "\U00020BB7" * 100      # 117 code points
        response = self.client.post(reverse("jobs:job_create"), {
            "title": title, "description": "d", "required_skills": "",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Job.objects.get().title, title)

    def test_job_title_over_server_limit_still_rejected(self):
        self.client.login(username="emp1", password="pw")
        response = self.client.post(reverse("jobs:job_create"), {
            "title": "x" * 201, "description": "d", "required_skills": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Job.objects.count(), 0)

class CandidateDashboardTests(TestCase):
    def setUp(self):
        self.cand = User.objects.create_user(
            username="candx", email="cx@e.com", password="pw", role="candidate"
        )
        self.emp = User.objects.create_user(
            username="empx", email="ex@e.com", password="pw", role="employer"
        )
        # Profile: Python, SQL
        from accounts.models import CandidateProfile
        CandidateProfile.objects.create(
            user=self.cand, display_name="Cand X", skills=["Python", "SQL"]
        )
        self.job_full = Job.objects.create(
            employer=self.emp, title="Full",
            description="d", required_skills=["Python", "SQL"],
        )
        self.job_half = Job.objects.create(
            employer=self.emp, title="Half",
            description="d", required_skills=["Python", "Rust"],
        )
        self.job_zero = Job.objects.create(
            employer=self.emp, title="Zero",
            description="d", required_skills=["Rust", "Go"],
        )

    def test_dashboard_sorts_by_score(self):
        self.client.login(username="candx", password="pw")
        response = self.client.get(reverse("jobs:candidate_dashboard"))
        self.assertEqual(response.status_code, 200)
        jobs_in_order = [item[1].title for item in response.context["scored"]]
        self.assertEqual(jobs_in_order, ["Full", "Half", "Zero"])
        scores = [item[0] for item in response.context["scored"]]
        self.assertEqual(scores, [100, 50, 0])

    def test_deleted_jobs_excluded(self):
        self.job_zero.is_deleted = True
        self.job_zero.save()
        self.client.login(username="candx", password="pw")
        response = self.client.get(reverse("jobs:candidate_dashboard"))
        titles = [item[1].title for item in response.context["scored"]]
        self.assertNotIn("Zero", titles)

    def test_employer_cannot_access_dashboard(self):
        self.client.login(username="empx", password="pw")
        response = self.client.get(reverse("jobs:candidate_dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_job_detail_shows_score_for_candidate(self):
        self.client.login(username="candx", password="pw")
        response = self.client.get(reverse("jobs:job_detail", args=[self.job_full.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["score"], 100)

    def test_job_detail_404_for_deleted(self):
        self.job_zero.is_deleted = True
        self.job_zero.save()
        self.client.login(username="candx", password="pw")
        response = self.client.get(reverse("jobs:job_detail", args=[self.job_zero.pk]))
        self.assertEqual(response.status_code, 404)

    def test_dashboard_renders_score_in_html(self):
        self.client.login(username="candx", password="pw")
        response = self.client.get(reverse("jobs:candidate_dashboard"))
        self.assertContains(response, "Match: 100%")
        self.assertContains(response, "Match: 50%")
        self.assertContains(response, "Match: 0%")

from .models import Application


class ApplicationTests(TestCase):
    def setUp(self):
        self.cand = User.objects.create_user(
            username="acand", email="ac@e.com", password="pw", role="candidate"
        )
        self.other_cand = User.objects.create_user(
            username="bcand", email="bc@e.com", password="pw", role="candidate"
        )
        self.emp = User.objects.create_user(
            username="aemp", email="ae@e.com", password="pw", role="employer"
        )
        self.job = Job.objects.create(
            employer=self.emp, title="Dev", description="d",
            required_skills=["Python"],
        )

    def test_candidate_can_apply(self):
        self.client.login(username="acand", password="pw")
        response = self.client.post(reverse("jobs:apply_to_job", args=[self.job.pk]))
        self.assertEqual(response.status_code, 302)
        app = Application.objects.get(candidate=self.cand, job=self.job)
        self.assertEqual(app.status, "pending")

    def test_duplicate_apply_returns_409(self):
        self.client.login(username="acand", password="pw")
        self.client.post(reverse("jobs:apply_to_job", args=[self.job.pk]))
        response = self.client.post(reverse("jobs:apply_to_job", args=[self.job.pk]))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            Application.objects.filter(candidate=self.cand, job=self.job).count(), 1
        )

    def test_employer_cannot_apply(self):
        self.client.login(username="aemp", password="pw")
        response = self.client.post(reverse("jobs:apply_to_job", args=[self.job.pk]))
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_redirected(self):
        response = self.client.post(reverse("jobs:apply_to_job", args=[self.job.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_apply_to_deleted_job_404(self):
        self.job.is_deleted = True
        self.job.save()
        self.client.login(username="acand", password="pw")
        response = self.client.post(reverse("jobs:apply_to_job", args=[self.job.pk]))
        self.assertEqual(response.status_code, 404)

    def test_my_applications_shows_only_own(self):
        Application.objects.create(candidate=self.cand, job=self.job)
        Application.objects.create(candidate=self.other_cand, job=self.job)
        self.client.login(username="acand", password="pw")
        response = self.client.get(reverse("jobs:my_applications"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["apps"]), 1)
        self.assertEqual(response.context["apps"][0].candidate, self.cand)

    def test_employer_cannot_see_my_applications(self):
        self.client.login(username="aemp", password="pw")
        response = self.client.get(reverse("jobs:my_applications"))
        self.assertEqual(response.status_code, 403)

    def test_delete_job_with_application_returns_409(self):
        Application.objects.create(candidate=self.cand, job=self.job)
        self.client.login(username="aemp", password="pw")
        response = self.client.post(reverse("jobs:job_delete", args=[self.job.pk]))
        self.assertEqual(response.status_code, 409)
        self.job.refresh_from_db()
        self.assertFalse(self.job.is_deleted)
    
    def test_delete_job_with_slots_but_no_applications_succeeds(self):
        """Issue #58: slots are employer-scoped; an unbooked slot must not
        block deleting a job with no applications."""
        start = (timezone.now() + timedelta(days=3)).replace(second=0, microsecond=0)
        Slot.objects.create(employer=self.emp, start_time=start,
                            end_time=start + timedelta(minutes=30))
        self.client.login(username="aemp", password="pw")
        response = self.client.post(reverse("jobs:job_delete", args=[self.job.pk]))
        self.assertEqual(response.status_code, 302)
        self.job.refresh_from_db()
        self.assertTrue(self.job.is_deleted)

    def test_delete_409_message_does_not_mention_slots(self):
        Application.objects.create(candidate=self.cand, job=self.job)
        self.client.login(username="aemp", password="pw")
        response = self.client.post(reverse("jobs:job_delete", args=[self.job.pk]))
        self.assertEqual(response.status_code, 409)
        body = response.content.decode()
        self.assertIn("applications", body)
        self.assertNotIn("or slots", body)

    def test_delete_ui_message_does_not_mention_slots(self):
        self.client.login(username="aemp", password="pw")
        html = self.client.get(reverse("jobs:job_list")).content.decode()
        self.assertNotIn("or slots", html)

    def test_dashboard_template_branches_on_404(self):
        """Issue #10: dashboard apply JS must distinguish 404 from 409."""
        from accounts.models import CandidateProfile
        cand = User.objects.create_user(
            username="t10_cand", email="t10@example.com",
            password="pw", role="candidate",
        )
        CandidateProfile.objects.create(user=cand, display_name="T10", skills=["Python"])
        self.client.login(username="t10_cand", password="pw")
        response = self.client.get(reverse("jobs:candidate_dashboard"))
        self.assertContains(response, "response.status === 404")
        self.assertContains(response, "response.status === 409")

class DashboardApplyRaceRegressionTests(TestCase):
    """Issue #43: a late apply response must be reported against the job that sent
    it, not whichever job's dialog is open when the response arrives.

    Django's test client does not run JavaScript, so these check the rendered
    script for the properties that prevent the bug. A true end-to-end check
    (slow-network Apply on job A, switch to job B) needs a browser test.
    """

    def setUp(self):
        from accounts.models import CandidateProfile
        self.cand = User.objects.create_user(
            username="t43_cand", email="t43@e.com", password="pw", role="candidate"
        )
        CandidateProfile.objects.create(user=self.cand, display_name="T43", skills=["Python"])
        self.emp = User.objects.create_user(
            username="t43_emp", email="t43e@e.com", password="pw", role="employer"
        )
        Job.objects.create(employer=self.emp, title="A", description="d", required_skills=[])
        Job.objects.create(employer=self.emp, title="B", description="d", required_skills=[])
        self.client.login(username="t43_cand", password="pw")
        self.html = self.client.get(reverse("jobs:candidate_dashboard")).content.decode()

    def test_request_context_captured_before_await(self):
        h = self.html
        for snapshot in (
            "const requestPk = currentJobPk",
            "const requestUrl = applyForm.action",
            'const requestTitle = document.getElementById("job-modal-title").textContent',
            "const requestBody = new FormData(applyForm)",
        ):
            with self.subTest(snapshot=snapshot):
                self.assertIn(snapshot, h)
                self.assertLess(h.index(snapshot), h.index("await fetch("))

    def test_fetch_uses_snapshot_not_shared_form_state(self):
        # Reading applyForm.action after the await would target whichever job is open now.
        self.assertContains(self.client.get(reverse("jobs:candidate_dashboard")), "await fetch(requestUrl")
        self.assertNotIn("await fetch(applyForm.action", self.html)

    def test_alerts_name_the_job_that_sent_the_request(self):
        for message in (
            'You have already applied to "${requestTitle}".',
            '"${requestTitle}" is no longer available.',
            'You cannot apply to "${requestTitle}".',
            'Something went wrong applying to "${requestTitle}".',
            'Couldn\'t reach the server while applying to "${requestTitle}".',
        ):
            with self.subTest(message=message):
                self.assertIn(message, self.html)
        # The old generic message that relied on whatever dialog was open for context.
        self.assertNotIn(
            'openAlert("Already Applied", "You have already applied to this job.")', self.html
        )

    def test_apply_button_tracked_per_job(self):
        self.assertIn("const pendingPks = new Set()", self.html)
        self.assertIn("pendingPks.has(requestPk)", self.html)
        self.assertIn("pendingPks.delete(requestPk)", self.html)
        # A late response must not re-enable the shared button for a different job.
        self.assertNotIn("btn.disabled = false", self.html)

    def test_network_fallback_only_resubmits_for_same_job(self):
        self.assertIn("if (currentJobPk === requestPk)", self.html)

    def test_single_escape_listener(self):
        # Two listeners made Esc close the job dialog underneath an open alert.
        self.assertEqual(self.html.count('addEventListener("keydown"'), 1)

class ApplicantManagementTests(TestCase):
    def setUp(self):
        from accounts.models import CandidateProfile

        self.emp = User.objects.create_user(username="mgr", email="m@e.com", password="pw", role="employer")
        self.other_emp = User.objects.create_user(username="mgr2", email="m2@e.com", password="pw", role="employer")

        # Candidates: Alice (Python, SQL), Bob (Python), Charlie (Rust), Dave (Python, SQL) for tie test
        self.alice = User.objects.create_user(username="alice", email="a@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.alice, display_name="Alice", skills=["Python", "SQL"])
        self.bob = User.objects.create_user(username="bob", email="b@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.bob, display_name="Bob", skills=["Python"])
        self.charlie = User.objects.create_user(username="charlie", email="c@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.charlie, display_name="Charlie", skills=["Rust"])
        self.dave = User.objects.create_user(username="dave", email="d@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.dave, display_name="dave", skills=["Python", "SQL"])

        self.job = Job.objects.create(
            employer=self.emp, title="Dev", description="d",
            required_skills=["Python", "SQL"],
        )
        for u in (self.alice, self.bob, self.charlie, self.dave):
            Application.objects.create(candidate=u, job=self.job)

    def test_applicants_sorted_by_score_then_name(self):
        self.client.login(username="mgr", password="pw")
        response = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]))
        self.assertEqual(response.status_code, 200)
        names = [app.candidate.candidate_profile.display_name for _, app in response.context["scored"]]
        # Alice and Dave both 100 (tie), Alice before Dave (ci). Bob 50, Charlie 0.
        self.assertEqual(names, ["Alice", "dave", "Bob", "Charlie"])

    def test_scores_reflect_skills(self):
        self.client.login(username="mgr", password="pw")
        response = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]))
        scores = {app.candidate.username: s for s, app in response.context["scored"]}
        self.assertEqual(scores["alice"], 100)
        self.assertEqual(scores["bob"], 50)
        self.assertEqual(scores["charlie"], 0)

    def test_same_display_name_applicants_remain_distinguishable(self):
        # Issue #82: two candidates with the same display name and skills otherwise
        # render byte-identical rows, so the employer cannot tell which account an
        # Update acts on. Each row must still expose a stable account identity
        # (the unique username), in both the full page and the fetch() partial. FP-EMP-3.
        from accounts.models import CandidateProfile
        c1 = User.objects.create_user(username="alexlee1", email="al1@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=c1, display_name="Alex Lee", skills=["Python", "SQL"])
        c2 = User.objects.create_user(username="alexlee2", email="al2@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=c2, display_name="Alex Lee", skills=["Python", "SQL"])
        Application.objects.create(candidate=c1, job=self.job)
        Application.objects.create(candidate=c2, job=self.job)
        self.client.login(username="mgr", password="pw")
        for xhr in (False, True):
            with self.subTest(xhr=xhr):
                extra = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"} if xhr else {}
                resp = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]), **extra)
                self.assertContains(resp, "alexlee1")
                self.assertContains(resp, "alexlee2")

    def test_other_employer_cannot_view_applicants(self):
        self.client.login(username="mgr2", password="pw")
        response = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]))
        self.assertEqual(response.status_code, 403)

    def test_candidate_cannot_view_applicants(self):
        self.client.login(username="alice", password="pw")
        response = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]))
        self.assertEqual(response.status_code, 403)

    def test_employer_can_update_status(self):
        app_obj = Application.objects.get(candidate=self.alice, job=self.job)
        self.client.login(username="mgr", password="pw")
        for status in ("interviewing", "rejected", "accepted", "pending"):
            response = self.client.post(
                reverse("jobs:update_application_status", args=[app_obj.pk]),
                {"status": status},
            )
            self.assertEqual(response.status_code, 302)
            app_obj.refresh_from_db()
            self.assertEqual(app_obj.status, status)

    def test_invalid_status_rejected(self):
        app_obj = Application.objects.get(candidate=self.alice, job=self.job)
        self.client.login(username="mgr", password="pw")
        response = self.client.post(
            reverse("jobs:update_application_status", args=[app_obj.pk]),
            {"status": "bogus"},
        )
        self.assertEqual(response.status_code, 400)
        app_obj.refresh_from_db()
        self.assertEqual(app_obj.status, "pending")

    def test_other_employer_cannot_update_status(self):
        app_obj = Application.objects.get(candidate=self.alice, job=self.job)
        self.client.login(username="mgr2", password="pw")
        response = self.client.post(
            reverse("jobs:update_application_status", args=[app_obj.pk]),
            {"status": "accepted"},
        )
        self.assertEqual(response.status_code, 403)
        app_obj.refresh_from_db()
        self.assertEqual(app_obj.status, "pending")

    def test_candidate_cannot_update_status(self):
        app_obj = Application.objects.get(candidate=self.alice, job=self.job)
        self.client.login(username="alice", password="pw")
        response = self.client.post(
            reverse("jobs:update_application_status", args=[app_obj.pk]),
            {"status": "accepted"},
        )
        self.assertEqual(response.status_code, 403)
        app_obj.refresh_from_db()
        self.assertEqual(app_obj.status, "pending")



class SlotTests(TestCase):
    def setUp(self):
        self.emp = User.objects.create_user(
            username="semp", email="s@e.com", password="pw", role="employer"
        )
        self.other_emp = User.objects.create_user(
            username="semp2", email="s2@e.com", password="pw", role="employer"
        )
        self.cand = User.objects.create_user(
            username="scand", email="sc@e.com", password="pw", role="candidate"
        )

    def _future_dt(self, minutes=60):
        return (timezone.now() + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M")

    def test_employer_can_create_future_slot(self):
        self.client.login(username="semp", password="pw")
        response = self.client.post(reverse("jobs:slot_create"), {
            "start_time": self._future_dt(60),
        })
        self.assertEqual(response.status_code, 302)
        slot = Slot.objects.get(employer=self.emp)
        self.assertEqual(slot.duration_minutes, 30)
        self.assertTrue(slot.is_future())

    def test_past_start_rejected(self):
        self.client.login(username="semp", password="pw")
        past = (timezone.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(reverse("jobs:slot_create"), {"start_time": past})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Slot.objects.count(), 0)

    def test_slotform_rejects_utc_offset_inputs(self):
        """Issue #52: the UTC-only start field must reject offset-carrying inputs with a
        validation error — not a 500 (DataError in the overlap query) and not a stored slot
        (a large negative offset near the max date would persist an unloadable year-10000 row)."""
        from jobs.forms import SlotForm
        before = Slot.objects.count()
        for bad in ("2031-09-02T11:00+16:00", "9999-12-31T23:00-15:00", "2031-08-16T11:00+01:75"):
            with self.subTest(start_time=bad):
                form = SlotForm({"start_time": bad}, employer=self.emp)
                self.assertFalse(form.is_valid())      # rejected cleanly, no DataError
                self.assertIn("start_time", form.errors)
        self.assertEqual(Slot.objects.count(), before)  # nothing persisted
 
    def test_slotform_accepts_plain_utc(self):
        from jobs.forms import SlotForm
        form = SlotForm({"start_time": self._future_dt(60)}, employer=self.emp)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["start_time"].utcoffset(), timedelta(0))

    def test_delete_own_slot(self):
        slot = Slot.objects.create(
            employer=self.emp,
            **_slot_window(timedelta(hours=1)),
        )
        self.client.login(username="semp", password="pw")
        response = self.client.post(reverse("jobs:slot_delete", args=[slot.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Slot.objects.filter(pk=slot.pk).exists())

    def test_delete_other_employers_slot_403(self):
        slot = Slot.objects.create(
            employer=self.other_emp,
            **_slot_window(timedelta(hours=1)),
        )
        self.client.login(username="semp", password="pw")
        response = self.client.post(reverse("jobs:slot_delete", args=[slot.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Slot.objects.filter(pk=slot.pk).exists())

    def test_other_employer_slots_not_listed(self):
        Slot.objects.create(
            employer=self.emp,
            **_slot_window(timedelta(hours=1)),
        )
        Slot.objects.create(
            employer=self.other_emp,
            **_slot_window(timedelta(hours=2)),
        )
        self.client.login(username="semp", password="pw")
        response = self.client.get(reverse("jobs:slot_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["slots"]), 1)

    def test_candidate_cannot_manage_slots(self):
        self.client.login(username="scand", password="pw")
        self.assertEqual(self.client.get(reverse("jobs:slot_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("jobs:slot_create")).status_code, 403)


class BookingEligibilityTests(TestCase):
    def setUp(self):
        from accounts.models import CandidateProfile
        self.emp = User.objects.create_user(username="bemp", email="be@e.com", password="pw", role="employer")
        self.other_emp = User.objects.create_user(username="bemp2", email="be2@e.com", password="pw", role="employer")
        self.cand = User.objects.create_user(username="bcand", email="bc@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.cand, skills=["Python"])
        self.other_cand = User.objects.create_user(username="bcand2", email="bc2@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.other_cand, skills=["Python"])
        self.job = Job.objects.create(employer=self.emp, title="J", description="d", required_skills=[])
        self.other_job = Job.objects.create(employer=self.other_emp, title="OJ", description="d", required_skills=[])
        self.app = Application.objects.create(candidate=self.cand, job=self.job, status="interviewing")
        self.other_app = Application.objects.create(candidate=self.other_cand, job=self.job, status="interviewing")
        self.slot = Slot.objects.create(
            employer=self.emp,
            **_slot_window(timedelta(hours=1)),
        )

    def test_eligible_booking_created(self):
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": self.app.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Booking.objects.filter(application=self.app, slot=self.slot).exists())

    def test_non_numeric_application_id_returns_404(self):
        self.client.login(username="bcand", password="pw")
        for bad in ("abc", "", "1 OR 1=1"):
            with self.subTest(application_pk=bad):
                response = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": bad})
                self.assertEqual(response.status_code, 404)
        self.assertFalse(Booking.objects.exists())

    def test_unicode_digit_application_pk_returns_404(self):
        # U+00B2 SUPERSCRIPT TWO: str.isdigit() is True but int() raises ValueError.
        # Issue #15: the old isdigit() guard let this reach the ORM and 500'd.
        self.client.login(username="bcand", password="pw")
        response = self.client.post(
            reverse("jobs:book_slot", args=[self.slot.pk]),
            {"application_pk": "\u00b2"},
        )
        self.assertEqual(response.status_code, 404)

    def test_booking_using_other_candidates_application_403(self):
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": self.other_app.pk})
        self.assertEqual(response.status_code, 403)

    def test_slot_from_other_employer_404(self):
        other_slot = Slot.objects.create(
            employer=self.other_emp,
            **_slot_window(timedelta(hours=1)),
        )
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[other_slot.pk]), {"application_pk": self.app.pk})
        self.assertEqual(response.status_code, 404)

    def test_issue_44_no_slot_existence_oracle(self):
        """Issue #44 (FP-AUTH-3): existing vs missing objects must be indistinguishable to an
        unauthorized caller. Authorization runs before existence is exposed."""
        self.client.login(username="bcand", password="pw")
        missing = 999999
        other_slot = Slot.objects.create(employer=self.other_emp, **_slot_window(timedelta(hours=1)))
 
        # (A) another candidate's application: existing vs missing slot identical (403)
        a1 = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": self.other_app.pk})
        a2 = self.client.post(reverse("jobs:book_slot", args=[missing]), {"application_pk": self.other_app.pk})
        self.assertEqual(a1.status_code, a2.status_code); self.assertEqual(a1.status_code, 403)
 
        # (B) own application, other-employer slot vs missing slot identical (404)
        b1 = self.client.post(reverse("jobs:book_slot", args=[other_slot.pk]), {"application_pk": self.app.pk})
        b2 = self.client.post(reverse("jobs:book_slot", args=[missing]), {"application_pk": self.app.pk})
        self.assertEqual(b1.status_code, b2.status_code); self.assertEqual(b1.status_code, 404)
 
        # (C) a nonexistent application id matches another candidate's application (both 403)
        c1 = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": 999999})
        self.assertEqual(c1.status_code, 403)
 
        self.assertFalse(Booking.objects.exists())

    def test_non_interviewing_application_409(self):
        self.app.status = "pending"
        self.app.save()
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": self.app.pk})
        self.assertEqual(response.status_code, 409)

    def test_past_slot_409(self):
        past = Slot.objects.create(
            employer=self.emp,
            **_slot_window(-timedelta(hours=1)),
        )
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[past.pk]), {"application_pk": self.app.pk})
        self.assertEqual(response.status_code, 409)

    def test_already_booked_application_409(self):
        other_slot = Slot.objects.create(
            employer=self.emp,
            **_slot_window(timedelta(hours=2)),
        )
        Booking.objects.create(application=self.app, slot=self.slot)
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[other_slot.pk]), {"application_pk": self.app.pk})
        self.assertEqual(response.status_code, 409)

    def test_slot_already_booked_by_other_409(self):
        Booking.objects.create(application=self.other_app, slot=self.slot)
        self.client.login(username="bcand", password="pw")
        response = self.client.post(reverse("jobs:book_slot", args=[self.slot.pk]), {"application_pk": self.app.pk})
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "Slot already booked", status_code=409)
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 1)

    def test_delete_booked_slot_409(self):
        Booking.objects.create(application=self.app, slot=self.slot)
        self.client.login(username="bemp", password="pw")
        response = self.client.post(reverse("jobs:slot_delete", args=[self.slot.pk]))
        self.assertEqual(response.status_code, 409)
        self.assertTrue(Slot.objects.filter(pk=self.slot.pk).exists())

    def test_booking_remains_after_status_change(self):
        Booking.objects.create(application=self.app, slot=self.slot)
        self.app.status = "accepted"
        self.app.save()
        self.assertEqual(Booking.objects.filter(application=self.app).count(), 1)
        self.assertTrue(self.slot.is_booked())

    def test_bookable_slots_page_loads(self):
        self.client.login(username="bcand", password="pw")
        response = self.client.get(reverse("jobs:bookable_slots", args=[self.app.pk]))
        self.assertEqual(response.status_code, 200)

    def test_bookable_slots_409_for_pending_application(self):
        """Issue #11: Pending application must not see booking slots."""
        self.app.status = "pending"
        self.app.save()
        self.client.login(username="bcand", password="pw")
        response = self.client.get(reverse("jobs:bookable_slots", args=[self.app.pk]))
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "not in Interviewing", status_code=409)

    def test_bookable_slots_409_for_rejected_application(self):
        """Issue #11: Rejected application must not see booking slots."""
        self.app.status = "rejected"
        self.app.save()
        self.client.login(username="bcand", password="pw")
        response = self.client.get(reverse("jobs:bookable_slots", args=[self.app.pk]))
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "not in Interviewing", status_code=409)

    def test_bookable_slots_409_for_accepted_application(self):
        """Issue #11: Accepted application must not see booking slots."""
        self.app.status = "accepted"
        self.app.save()
        self.client.login(username="bcand", password="pw")
        response = self.client.get(reverse("jobs:bookable_slots", args=[self.app.pk]))
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "not in Interviewing", status_code=409)

class BookingAlertWordingTests(TestCase):
    """Issue #56: a 409 from the booking endpoint must never be headed
    "Time Conflict". A lost race ("Slot already booked") is not a candidate
    schedule conflict, and FP-SCHED-2 has no such condition."""

    def setUp(self):
        self.cand = User.objects.create_user(
            username="t56_cand", email="t56@e.com", password="pw", role="candidate"
        )
        self.client.login(username="t56_cand", password="pw")
        self.html = self.client.get(reverse("jobs:my_applications")).content.decode()

    def test_no_time_conflict_wording(self):
        self.assertNotIn("Time Conflict", self.html)
        self.assertNotIn("overlaps with another interview", self.html)

    def test_alert_heading_is_neutral_and_set_on_every_open(self):
        self.assertIn('<h3 id="alert-title">Booking Unavailable</h3>', self.html)
        self.assertIn("function openAlert(message, title =", self.html)
        self.assertIn('getElementById("alert-title").textContent = title', self.html)


class AtomicityTests(TestCase):
    """FP-SCHED-3: DB-level constraint, not application-level check."""

    def setUp(self):
        self.emp = User.objects.create_user(username="aemp3", email="ae3@e.com", password="pw", role="employer")
        self.c1 = User.objects.create_user(username="ac1", email="ac1@e.com", password="pw", role="candidate")
        self.c2 = User.objects.create_user(username="ac2", email="ac2@e.com", password="pw", role="candidate")
        self.job = Job.objects.create(employer=self.emp, title="J", description="d", required_skills=[])
        self.app1 = Application.objects.create(candidate=self.c1, job=self.job, status="interviewing")
        self.app2 = Application.objects.create(candidate=self.c2, job=self.job, status="interviewing")
        self.slot = Slot.objects.create(
            employer=self.emp,
            **_slot_window(timedelta(hours=1)),
        )

    def test_concurrent_double_booking_one_wins(self):
        Booking.objects.create(application=self.app1, slot=self.slot)
        from django.db import transaction
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Booking.objects.create(application=self.app2, slot=self.slot)
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 1)


class SecurityTests(TestCase):
    def setUp(self):
        from accounts.models import CandidateProfile
        self.emp = User.objects.create_user(username="sec_emp", email="se@e.com", password="pw", role="employer")
        self.cand = User.objects.create_user(username="sec_cand", email="sc@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.cand, display_name="Sec Cand", skills=["Python"])

    def test_sql_injection_is_bound_not_executed(self):
        """FP-SEC-2: SQL metacharacters are stored as literal data."""
        self.client.login(username="sec_emp", password="pw")
        payload = "'; DROP TABLE jobs_job; --"
        response = self.client.post(reverse("jobs:job_create"), {
            "title": payload,
            "description": "test",
            "required_skills": "",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Job.objects.count(), 1)
        job = Job.objects.get()
        self.assertEqual(job.title, payload)

    def test_xss_payload_is_escaped(self):
        """FP-SEC-3: <script> is escaped in rendered HTML."""
        self.client.login(username="sec_emp", password="pw")
        payload = "<script>alert(1)</script>"
        self.client.post(reverse("jobs:job_create"), {
            "title": payload,
            "description": "test",
            "required_skills": "",
        })
        job = Job.objects.get()
        self.client.logout()

        self.client.login(username="sec_cand", password="pw")
        response = self.client.get(reverse("jobs:job_detail", args=[job.pk]))
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>alert(1)</script>")

    def test_candidate_sees_own_profile_not_others(self):
        """FP-SEC-1: candidate cannot read another candidate's resume."""
        from accounts.models import CandidateProfile
        other = User.objects.create_user(username="sec_cand2", email="sc2@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=other, display_name="Other", skills=["Rust"], resume_text="secret resume")

        self.client.login(username="sec_cand", password="pw")
        response = self.client.get(reverse("accounts:candidate_profile"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "secret resume")
        self.assertNotContains(response, "Other")

    def test_employer_cannot_view_candidate_profile_url(self):
        """FP-SEC-1: employer hitting candidate profile URL gets 403."""
        self.client.login(username="sec_emp", password="pw")
        response = self.client.get(reverse("accounts:candidate_profile"))
        self.assertEqual(response.status_code, 403)

class SlotValidationTests(TestCase):
    """FP-SCHED-1: invalid durations and end-before-start are rejected by the database."""
 
    def setUp(self):
        self.emp = User.objects.create_user(username="vemp", email="ve@e.com", password="pw", role="employer")
        self.start = timezone.now() + timedelta(days=1)
 
    def test_valid_30_minute_slot_accepted(self):
        Slot.objects.create(employer=self.emp, start_time=self.start, end_time=self.start + timedelta(minutes=30))
        self.assertEqual(Slot.objects.count(), 1)
 
    def test_non_30_minute_slot_rejected(self):
        from django.db import transaction
        for minutes in (15, 29, 31, 45, 60):
            with self.subTest(minutes=minutes):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        Slot.objects.create(
                            employer=self.emp, start_time=self.start,
                            end_time=self.start + timedelta(minutes=minutes),
                        )
        self.assertEqual(Slot.objects.count(), 0)
 
    def test_end_before_start_rejected(self):
        from django.db import transaction
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Slot.objects.create(
                    employer=self.emp, start_time=self.start,
                    end_time=self.start - timedelta(minutes=30),
                )
        self.assertEqual(Slot.objects.count(), 0)

    def test_overlapping_slot_rejected(self):
        start = self.start.replace(second=0, microsecond=0)   # the form only takes whole minutes
        Slot.objects.create(employer=self.emp, start_time=start, end_time=start + timedelta(minutes=30))
        self.client.login(username="vemp", password="pw")
        overlap = (start + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(reverse("jobs:slot_create"), {"start_time": overlap})
        self.assertEqual(response.status_code, 200)            # form shown again with the error
        self.assertContains(response, "overlaps with a slot you already created")
        self.assertEqual(Slot.objects.filter(employer=self.emp).count(), 1)
 
    def test_back_to_back_slot_allowed(self):
        start = self.start.replace(second=0, microsecond=0)   # the form only takes whole minutes
        Slot.objects.create(employer=self.emp, start_time=start, end_time=start + timedelta(minutes=30))
        self.client.login(username="vemp", password="pw")
        nxt = (start + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
        self.client.post(reverse("jobs:slot_create"), {"start_time": nxt})
        self.assertEqual(Slot.objects.filter(employer=self.emp).count(), 2)

    def test_slot_form_shows_utc(self):
        self.client.login(username="vemp", password="pw")
        response = self.client.get(reverse("jobs:slot_create"))
        self.assertContains(response, "UTC")
    
    def test_start_time_near_datetime_max_rejected(self):
        """Issue #18: start + 30 minutes must not overflow datetime.max."""
        self.client.login(username="vemp", password="pw")
        response = self.client.post(
            reverse("jobs:slot_create"), {"start_time": "9999-12-31T23:30"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "too far in the future")
        self.assertEqual(Slot.objects.filter(start_time__year=9999).count(), 0)

    def test_start_time_with_seconds_rejected(self):
        """Issue #32: the UI is minute-granularity; reject a start_time with
        non-zero seconds so stored and displayed boundaries always agree."""
        self.client.login(username="vemp", password="pw")
        response = self.client.post(
            reverse("jobs:slot_create"),
            {"start_time": "2027-06-03T02:00:45"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "whole minute")
        self.assertEqual(Slot.objects.count(), 0)

    def test_slot_start_passing_during_save_is_rejected(self):
        """Issue #30: if the start time passes during the write, the view must
        roll back rather than persist an elapsed slot."""
        from unittest import mock

        self.client.login(username="vemp", password="pw")
        t0 = timezone.now().replace(microsecond=0)
        start = (t0 + timedelta(minutes=5)).replace(second=0)
        start_str = start.strftime("%Y-%m-%dT%H:%M")

        # Stub the form-level "must be in the future" check so the view is reached.
        # Then make timezone.now() return a time past the start, so the view's
        # post-save re-check fires.
        with mock.patch("jobs.forms.SlotForm.clean_start_time", return_value=start):
            with mock.patch("django.utils.timezone.now",
                            return_value=t0 + timedelta(minutes=10)):
                response = self.client.post(
                    reverse("jobs:slot_create"), {"start_time": start_str},
                )

        self.assertEqual(Slot.objects.filter(start_time=start).count(), 0)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "has passed")
 
 
class BookingVisibilityTests(TestCase):
    """FP-SCHED-1/2, FP-CAN-3, FP-EMP-3: booked slots hidden; booking visible to both sides."""
 
    def setUp(self):
        from accounts.models import CandidateProfile
        self.emp = User.objects.create_user(username="vis_emp", email="ve2@e.com", password="pw", role="employer")
        self.c1 = User.objects.create_user(username="vis_c1", email="v1@e.com", password="pw", role="candidate")
        self.c2 = User.objects.create_user(username="vis_c2", email="v2@e.com", password="pw", role="candidate")
        CandidateProfile.objects.create(user=self.c1, display_name="Vis One", skills=["Python"])
        CandidateProfile.objects.create(user=self.c2, display_name="Vis Two", skills=["Python"])
        self.job = Job.objects.create(employer=self.emp, title="VJ", description="d", required_skills=["Python"])
        self.app1 = Application.objects.create(candidate=self.c1, job=self.job, status="interviewing")
        self.app2 = Application.objects.create(candidate=self.c2, job=self.job, status="interviewing")
        start = (timezone.now() + timedelta(days=3)).replace(second=0, microsecond=0)
        self.slot = Slot.objects.create(employer=self.emp, start_time=start, end_time=start + timedelta(minutes=30))
        self.free = Slot.objects.create(
            employer=self.emp, start_time=start + timedelta(hours=1),
            end_time=start + timedelta(hours=1, minutes=30),
        )
        self.when = start.strftime("%Y-%m-%d %H:%M")
 
    def test_booked_slot_not_shown_as_available(self):
        Booking.objects.create(application=self.app1, slot=self.slot)
        self.client.login(username="vis_c2", password="pw")
        response = self.client.get(reverse("jobs:bookable_slots", args=[self.app2.pk]))
        self.assertEqual(response.status_code, 200)
        listed = list(response.context["slots"])
        self.assertNotIn(self.slot, listed)
        self.assertIn(self.free, listed)
 
    def test_employer_applicant_list_shows_booking(self):
        Booking.objects.create(application=self.app1, slot=self.slot)
        self.client.login(username="vis_emp", password="pw")
        response = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]))
        self.assertContains(response, "Interview (UTC)")
        self.assertContains(response, self.when)

    def test_employer_tables_show_end_date_for_overnight_interview(self):
        # Issue #98: overnight interviews must show the next-day end date in the
        # employer applicants tables, both the full page and the fetch() partial.
        # The #46 fix covered the candidate side only. FP-SCHED-1.
        start = (timezone.now() + timedelta(days=5)).replace(
            hour=23, minute=45, second=0, microsecond=0
        )
        end = start + timedelta(minutes=30)  # 00:15 the next day
        self.assertNotEqual(start.date(), end.date())
        overnight = Slot.objects.create(employer=self.emp, start_time=start, end_time=end)
        Booking.objects.create(application=self.app1, slot=overnight)
        end_label = end.strftime("%Y-%m-%d %H:%M")
        self.client.login(username="vis_emp", password="pw")
        full = self.client.get(reverse("jobs:job_applicants", args=[self.job.pk]))
        self.assertContains(full, end_label)
        partial = self.client.get(
            reverse("jobs:job_applicants", args=[self.job.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertTemplateUsed(partial, "jobs/_applicants_table.html")
        self.assertContains(partial, end_label)        
 
    def test_applicants_table_partial_shows_booking(self):
        # The employer pages load the applicant list with fetch(); that partial must show the booking too.
        Booking.objects.create(application=self.app1, slot=self.slot)
        self.client.login(username="vis_emp", password="pw")
        response = self.client.get(
            reverse("jobs:job_applicants", args=[self.job.pk]), HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertTemplateUsed(response, "jobs/_applicants_table.html")
        self.assertContains(response, "Interview (UTC)")
        self.assertContains(response, self.when)

    def test_candidate_sees_booking_after_leaving_interviewing(self):
        Booking.objects.create(application=self.app1, slot=self.slot)
        self.app1.status = "accepted"
        self.app1.save()
        self.client.login(username="vis_c1", password="pw")
        response = self.client.get(reverse("jobs:my_applications"))
        self.assertContains(response, f"Booked: {self.when}")
        # The slot stays unavailable to others.
        self.client.login(username="vis_c2", password="pw")
        response = self.client.get(reverse("jobs:bookable_slots", args=[self.app2.pk]))
        self.assertNotIn(self.slot, list(response.context["slots"]))
 
 
class SeedCommandTests(TestCase):
    """FP-DOC-3: the seed command is deterministic and covers the required data."""
 
    def _seed(self):
        from io import StringIO
        from django.core.management import call_command
        call_command("seed", stdout=StringIO(), stderr=StringIO())
 
    def test_seed_covers_required_data(self):
        self._seed()
        self.assertGreaterEqual(User.objects.filter(role="candidate").count(), 2)
        self.assertGreaterEqual(User.objects.filter(role="employer").count(), 2)
        self.assertTrue(Job.objects.filter(required_skills=[]).exists())
        self.assertEqual(            
            set(Application.objects.values_list("status", flat=True)),
            {"pending", "interviewing", "rejected", "accepted"},
        )
        self.assertGreaterEqual(Application.objects.filter(status="interviewing").count(), 2)
        self.assertTrue(Slot.objects.filter(start_time__gt=timezone.now(), booking__isnull=True).exists())
 
    def test_seed_is_repeatable(self):
        self._seed()
        first = sorted(Slot.objects.values_list("id", "start_time"))
        first_jobs = sorted(Job.objects.values_list("id", "title"))
        self._seed()
        self.assertEqual(sorted(Slot.objects.values_list("id", "start_time")), first)
        self.assertEqual(sorted(Job.objects.values_list("id", "title")), first_jobs)

class DeleteRaceTests(TransactionTestCase):
    """FP-SCHED-1 / FP-EMP-2: a delete racing a booking or an application must not lose data.

    A synchronization barrier pauses the delete right after its check, then lets the other
    request run. Each side uses its own thread and database connection, like two real users.
    """
    def _race(self, patch_target, method_name, delete, other):
        import threading
        from unittest import mock
        from django.db import connection

        checked, other_done = threading.Event(), threading.Event()
        original = getattr(patch_target, method_name)

        def paused(obj):
            result = original(obj)
            if threading.current_thread().name == "deleter":
                checked.set()
                other_done.wait(2)   # with the fix, the other request is blocked by the row lock, so this times out
            return result

        out = {}
        def run(name, fn, event=None):
            try:
                if event: event.wait(5)
                out[name] = fn()
            finally:
                if name == "other": other_done.set()
                connection.close()

        with mock.patch.object(patch_target, method_name, paused):
            t1 = threading.Thread(target=run, args=("delete", delete), name="deleter")
            t2 = threading.Thread(target=run, args=("other", other, checked))
            t1.start(); t2.start(); t1.join(); t2.join()
        return out

    def _client(self, user):
        from django.test import Client
        c = Client(); c.force_login(user); return c

    def test_slot_delete_racing_a_booking_keeps_data_consistent(self):
        emp = User.objects.create_user(username="r_emp", email="r_emp@e.com", password="pw", role="employer")
        cand = User.objects.create_user(username="r_cand", email="r_cand@e.com", password="pw", role="candidate")
        job = Job.objects.create(employer=emp, title="RJ", description="d", required_skills=[])
        app = Application.objects.create(candidate=cand, job=job, status="interviewing")
        start = timezone.now() + timedelta(days=2)
        slot = Slot.objects.create(employer=emp, start_time=start, end_time=start + timedelta(minutes=30))
        out = self._race(
            Slot, "is_booked",
            delete=lambda: self._client(emp).post(reverse("jobs:slot_delete", args=[slot.pk])).status_code,
            other=lambda: self._client(cand).post(reverse("jobs:book_slot", args=[slot.pk]), {"application_pk": str(app.pk)}).status_code,
        )
        booking_exists = Booking.objects.filter(application=app).exists()
        slot_exists = Slot.objects.filter(pk=slot.pk).exists()
        # Either the booking won (delete refused) or the delete won (booking refused); never both succeeding.
        self.assertFalse(out["delete"] == 302 and out["other"] == 302, out)
        self.assertEqual(booking_exists, out["other"] == 302, out)
        if booking_exists:
            self.assertTrue(slot_exists)

    def test_booking_racing_a_slot_delete_returns_404(self):
        # Issue #9 case A: the slot is deleted while the booking is in flight, so the booking must report 404.
        emp = User.objects.create_user(username="n_emp", email="n_emp@e.com", password="pw", role="employer")
        cand = User.objects.create_user(username="n_cand", email="n_cand@e.com", password="pw", role="candidate")
        job = Job.objects.create(employer=emp, title="NJ", description="d", required_skills=[])
        app = Application.objects.create(candidate=cand, job=job, status="interviewing")
        start = timezone.now() + timedelta(days=2)
        slot = Slot.objects.create(employer=emp, start_time=start, end_time=start + timedelta(minutes=30))

        out = self._race(
            Slot, "is_booked",
            delete=lambda: self._client(emp).post(reverse("jobs:slot_delete", args=[slot.pk])).status_code,
            other=lambda: self._client(cand).post(reverse("jobs:book_slot", args=[slot.pk]), {"application_pk": str(app.pk)}).status_code,
        )
        self.assertEqual(out["delete"], 302, out)
        self.assertEqual(out["other"], 404, out)
        self.assertFalse(Booking.objects.exists())

    def test_same_application_booking_two_slots_at_once_reports_application_conflict(self):
        # Issue #9 case B: one application books two open slots at the same moment.
        import threading
        from django.db import connection
        emp = User.objects.create_user(username="m_emp", email="m_emp@e.com", password="pw", role="employer")
        cand = User.objects.create_user(username="m_cand", email="m_cand@e.com", password="pw", role="candidate")
        job = Job.objects.create(employer=emp, title="MJ", description="d", required_skills=[])
        app = Application.objects.create(candidate=cand, job=job, status="interviewing")
        start = timezone.now() + timedelta(days=2)
        slots = [
            Slot.objects.create(employer=emp, start_time=start + timedelta(hours=h), end_time=start + timedelta(hours=h, minutes=30))
            for h in (0, 1)
        ]
        barrier, out = threading.Barrier(2), {}

        def book(slot):
            try:
                client = self._client(cand)
                barrier.wait(5)
                r = client.post(reverse("jobs:book_slot", args=[slot.pk]), {"application_pk": str(app.pk)})
                out[slot.pk] = (r.status_code, r.content.decode())
            finally:
                connection.close()

        threads = [threading.Thread(target=book, args=(s,)) for s in slots]
        for t in threads: t.start()
        for t in threads: t.join()
        results = sorted(out.values())
        self.assertEqual(results[0][0], 302, out)
        self.assertEqual(results[1], (409, "Application already has a booking."), out)
        self.assertEqual(Booking.objects.filter(application=app).count(), 1)


    def test_job_delete_racing_an_application_keeps_data_consistent(self):
        emp = User.objects.create_user(username="j_emp", email="j_emp@e.com", password="pw", role="employer")
        cand = User.objects.create_user(username="j_cand", email="j_cand@e.com", password="pw", role="candidate")
        job = Job.objects.create(employer=emp, title="JR", description="d", required_skills=[])

        out = self._race(
            Job, "has_dependents",
            delete=lambda: self._client(emp).post(reverse("jobs:job_delete", args=[job.pk])).status_code,
            other=lambda: self._client(cand).post(reverse("jobs:apply_to_job", args=[job.pk])).status_code,
        )
        job.refresh_from_db()
        applications = Application.objects.filter(job=job).count()
        # A deleted job must never end up with applications (FP-EMP-2).
        self.assertFalse(job.is_deleted and applications > 0, out)
        self.assertFalse(out["delete"] == 302 and out["other"] == 302, out)

    def test_job_edit_racing_a_delete_cannot_resurrect(self):
        # Issue #29: a queued edit that read is_deleted=False must not write
        # that stale flag over a committed delete.
        emp = User.objects.create_user(username="e_emp", email="e_emp@e.com", password="pw", role="employer")
        job = Job.objects.create(employer=emp, title="RaceDel", description="d", required_skills=[])
        out = self._race(
            Job, "has_dependents",
            delete=lambda: self._client(emp).post(reverse("jobs:job_delete", args=[job.pk])).status_code,
            other=lambda: self._client(emp).post(
                reverse("jobs:job_edit", args=[job.pk]),
                {"title": "RaceDelEdited", "description": "d", "required_skills": ""},
            ).status_code,
        )
        job.refresh_from_db()
        self.assertTrue(job.is_deleted, out)
        self.assertNotEqual(job.title, "RaceDelEdited", out)

class SlotOverlapConstraintTests(TransactionTestCase):
    """Issue #16: the DB exclusion constraint rejects overlapping slots per employer,
    regardless of the check-then-insert race in SlotForm."""

    def test_overlapping_slots_for_same_employer_rejected(self):
        emp = User.objects.create_user(
            username="ov_emp", email="ov_emp@e.com", password="pw", role="employer",
        )
        start = timezone.now() + timedelta(days=1)
        Slot.objects.create(
            employer=emp, start_time=start, end_time=start + timedelta(minutes=30),
        )
        with self.assertRaises((IntegrityError, OperationalError)):
            with transaction.atomic():
                Slot.objects.create(
                    employer=emp,
                    start_time=start + timedelta(minutes=15),
                    end_time=start + timedelta(minutes=45),
                )
        self.assertEqual(Slot.objects.filter(employer=emp).count(), 1)

    def test_overlapping_slots_for_different_employers_allowed(self):
        e1 = User.objects.create_user(
            username="ov_e1", email="ov_e1@e.com", password="pw", role="employer",
        )
        e2 = User.objects.create_user(
            username="ov_e2", email="ov_e2@e.com", password="pw", role="employer",
        )
        start = timezone.now() + timedelta(days=1)
        Slot.objects.create(employer=e1, start_time=start, end_time=start + timedelta(minutes=30))
        Slot.objects.create(employer=e2, start_time=start, end_time=start + timedelta(minutes=30))
        self.assertEqual(Slot.objects.count(), 2)