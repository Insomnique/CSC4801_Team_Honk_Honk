# Specification — CSC4801 Team Honk Honk Recruiting Platform

This document describes the architecture, data model, authorization design, routes, matching contract, booking transaction, and security controls of the submitted system.

## 1. Architecture

Two roles, one Django project, one PostgreSQL database, both running inside a single container.

```
browser
  │
  ▼
team-honk container (from Dockerfile: python:3.12.8-slim + PostgreSQL)
  ├── Django (runserver, 0.0.0.0:8000)
  │   ├── accounts app   — User, CandidateProfile, EmployerProfile
  │   ├── jobs app       — Job, Application, Slot, Booking, matching
  │   ├── templates      — server-rendered HTML
  │   └── Django ORM  ───► PostgreSQL 15 (localhost:5432, same container)
  └── docker-entrypoint.sh starts PostgreSQL, then Django
```

- **UI**: Django templates (`templates/`), auto-escaping enabled globally.
- **Backend**: Django function views, decorators for auth, explicit role + ownership checks.
- **Database**: PostgreSQL 15 via `psycopg[binary]` — all queries via the Django ORM (parameterized).
- **Container**: a single image built from the `Dockerfile` (`python:3.12.8-slim` with PostgreSQL installed). `docker-entrypoint.sh` starts PostgreSQL on `localhost` inside the container, creates the database user and database on first start, then starts Django.

## 2. Data model

### Accounts

- **User** — extends `AbstractUser`; fields `username` (unique), `email` (unique enforced at the form layer), `password` (hashed), `role` (enum: `candidate` | `employer`).
- **CandidateProfile** — `OneToOneField(User)`, `display_name`, `skills` (JSON list of strings), `resume_text`.
- **EmployerProfile** — `OneToOneField(User)`, `company_name`, `description`.

### Jobs

- **Job** — `ForeignKey(User, role=employer)`, `title`, `description`, `required_skills` (JSON list), `is_deleted` (soft-delete flag), `created_at`. The `title` is single-line: `JobForm.clean_title` rejects line breaks so a later edit (whose popup `<input>` silently strips them) cannot rewrite the stored title.
- **Application** — `ForeignKey(User, role=candidate)`, `ForeignKey(Job)`, `status` (enum: `pending` | `interviewing` | `rejected` | `accepted`, default `pending`), `created_at`; **UNIQUE(candidate, job)** — one application per candidate per job, enforced by the database.
- **Slot** — `ForeignKey(User, role=employer)`, `start_time`, `end_time`; validated as future, exactly 30 minutes. The database enforces the duration with two `CHECK` constraints: `slot_exactly_30_minutes` (`end_time = start_time + 30 min`) and `slot_end_after_start` (`end_time > start_time`). Slots belong to an employer, not a job; a job's interviews are reached through its applications.
**Timezone.** All slot times are stored and displayed in **UTC** (`TIME_ZONE = "UTC"`, `USE_TZ = True`). The slot form's "Start time (UTC)" field is read as UTC, and every page that shows a slot or booking time labels it "UTC". For example, 10:00 in Perth (UTC+8) is entered as 02:00.
- **Booking** — `OneToOneField(Application)`, `OneToOneField(Slot)` — two `UNIQUE` constraints, one per side, enforced by the database.

### Relationship diagram (text)

```
User (candidate) ─1:1─ CandidateProfile
User (employer)  ─1:1─ EmployerProfile
User (employer)  ─1:N─ Job
User (candidate) ─1:N─ Application ─N:1─ Job
User (employer)  ─1:N─ Slot
Application     ─1:1─ Booking ─1:1─ Slot
```

## 3. Authentication and authorization

- **Registration** — `accounts/forms.py::RegisterForm` extends `UserCreationForm`; adds `email` (required, unique, case-insensitive) and `role` (Candidate / Employer).
- **Login / logout** — Django `LoginView` / `LogoutView`; logout is POST-only (Django 5 default).
- **Password storage** — Django `AbstractUser` uses PBKDF2-SHA256 by default. Plaintext, reversible encryption, and fast unsalted hashes are not used.
- **Authorization** — every protected view:
  - `@login_required` on the view;
  - explicit role check (e.g. `if request.user.role != "candidate": return 403`);
  - object ownership check after fetching the object with `get_object_or_404`.
- **Malformed session cookie** — a `sessionid` cookie whose value contains a NUL byte is dropped by `accounts/middleware.py::DropMalformedSessionCookieMiddleware` (ordered before `SessionMiddleware`), so it is treated as no session rather than reaching the PostgreSQL session lookup, where a NUL in a text parameter would raise `DataError` and return an unauthenticated 500.
- **Static path traversal** — the image serves static files via `runserver --insecure`, whose `StaticFilesHandler` runs before middleware and only converts `Http404`. A `/static/` path that decodes to a `..` segment names no file the app serves; `accounts/staticfiles_handler.py::SafeStaticFilesHandler` (installed by an `accounts` `runserver` override) returns 404 for it rather than letting `SuspiciousFileOperation` escape as an unauthenticated 500.
- **Response contract**:
  - unauthenticated → 302 redirect to `/accounts/login/`
  - authenticated but wrong role or wrong owner → 403
  - missing object the caller would otherwise be allowed to see → 404
  - unauthenticated request: 302 redirect to `/accounts/login/?next=…` from `@login_required`; a request rejected by
  `CsrfViewMiddleware` before the view runs returns 403. Both branches pinned by `AnonymousPostContractTests` (issue #19).

## 4. Routes

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/` | any | Redirect to `/accounts/home/` |
| GET | `/accounts/home/` | any | Landing page |
| GET/POST | `/accounts/register/` | anon | Register (choose role) |
| GET/POST | `/accounts/login/` | anon | Log in |
| POST | `/accounts/logout/` | auth | Log out |
| GET | `/accounts/dashboard/` | auth | Role-specific dashboard |
| GET/POST | `/accounts/profile/` | candidate | Edit own candidate profile (skills, resume) |
| GET/POST | `/accounts/company/` | employer | Edit own company profile |
| GET | `/jobs/` | employer | List own job postings |
| GET/POST | `/jobs/new/` | employer | Create job |
| GET/POST | `/jobs/<id>/edit/` | employer (owner) | Edit job |
| GET/POST | `/jobs/<id>/delete/` | employer (owner) | Soft-delete job; 409 if applications exist (slots belong to the employer, not the job) |
| GET | `/jobs/<id>/` | auth | Job detail (candidate sees match score) |
| GET | `/jobs/dashboard/` | candidate | Jobs ranked by match score |
| POST | `/jobs/<id>/apply/` | candidate | Apply once; 409 on duplicate |
| GET | `/jobs/my-applications/` | candidate | Own applications + status + booking |
| GET | `/jobs/<id>/applicants/` | employer (owner) | Applicant list sorted by score, with interview booking; AJAX request returns the table only |
| POST | `/jobs/applications/<id>/status/` | employer (owner) | Update status to one of 4 values |
| GET | `/jobs/slots/` | employer | Own availability slots |
| POST | `/jobs/slots/new/` | employer | Create 30-minute future slot; rejects overlaps (form check and DB exclusion constraint `slot_no_overlap_per_employer`) |
| GET/POST | `/jobs/slots/<id>/delete/` | employer (owner) | Delete; 409 if booked |
| GET | `/jobs/applications/<id>/slots/` | candidate (owner) | Bookable slots for own interviewing application |
| POST | `/jobs/slots/<id>/book/` | candidate | Book slot (row-locked transaction; 409 "Slot already booked"; non-integer `application_pk` → 404) |

## 5. Matching contract

The score is a pure function in `jobs/matching.py::match_score`:

```python
def normalize_skills(skills):
    return {str(s).strip().lower() for s in (skills or []) if str(s).strip()}

def match_score(candidate_skills, required_skills) -> int:
    C, R = normalize_skills(candidate_skills), normalize_skills(required_skills)
    if len(R) == 0:
        return 100
    return (100 * len(C & R)) // len(R)
```

Both the candidate dashboard (`candidate_dashboard`) and the employer applicant list (`job_applicants`) call **this same function** — the score displayed to either side is identical.

**Tie-breaking**:
- Candidate dashboard: sort key `(-score, job.title.lower(), job.id)` — `candidate_job_sort_key`.
- Employer applicant list: sort key `(-score, (display_name or username).lower(), user.id)` — `employer_applicant_sort_key`.

**Required examples verified in tests** (`MatchScoreRequiredExamplesTests`):

| Candidate skills | Required skills | Expected |
|---|---|---|
| Python, SQL | Python, SQL | 100 |
| Python | Python, SQL | 50 |
| Rust | Python, SQL | 0 |
| any | (empty) | 100 |

## 6. Booking transaction (atomicity)

The race condition: two candidates concurrently attempt to book the same slot. The requirement is that exactly one succeeds and the other fails with 409 and message "Slot already booked", with exactly one booking row in the database.

**Mechanism**: two layers.
1. **Row locks.** `book_slot` runs inside `transaction.atomic()` and loads the application (scoped to the caller), then the slot (scoped to the application's employer), with `select_for_update()`. Any other request for the same application or slot waits until the first one commits, then sees the latest data. `slot_delete` locks the slot the same way, so a booking and a delete of the same slot also take turns.
2. **Database constraints.** `Booking.slot` and `Booking.application` are `OneToOneField`s, i.e. `UNIQUE` constraints in PostgreSQL, so a second booking for the same slot or application can never be stored. If one is ever attempted, the `IntegrityError` is caught and returns 409 "Slot already booked".

**View logic** (`jobs/views.py::book_slot`), all inside one transaction:
1. Load the application `select_for_update()`, scoped to the caller (`pk` **and** `candidate_id`). A missing application and another candidate's application are indistinguishable — both return 403 — so the handler never discloses whether an application id exists (FP-AUTH-3 non-disclosure).
2. Load the slot `select_for_update()`, scoped to the application's employer. A nonexistent slot, a slot deleted by a concurrent request, and a slot belonging to another employer are indistinguishable — all return 404. This also preserves the delete-race requirement: a slot deleted mid-booking is reported as 404.
3. Check the remaining eligibility rules under the lock: status is Interviewing (409), slot is in the future (409) and not already booked (409 "Slot already booked"), application has no booking yet (409 "Application already has a booking.").
4. Create the booking.

Locks are always taken in the same order (application, then slot), so two bookings cannot deadlock each other.

**Tested**: `AtomicityTests.test_concurrent_double_booking_one_wins` (the UNIQUE constraint rejects a second booking for the same slot); `BookingEligibilityTests.test_slot_already_booked_by_other_409` (409 "Slot already booked" end to end); `BookingEligibilityTests.test_slot_from_other_employer_404` and `test_issue_44_no_slot_existence_oracle` (an other-employer slot and a missing slot are both 404, so the handler is not an existence oracle — issue #44); `DeleteRaceTests.test_booking_racing_a_slot_delete_returns_404` and `test_same_application_booking_two_slots_at_once_reports_application_conflict` (two concurrent requests, synchronized with a barrier).

## 7. Security controls

| Control | Implementation |
|---|---|
| **Object access (FP-SEC-1)** | Every view: `@login_required` → role check → `get_object_or_404` → ownership check. Every 403/404 boundary tested. |
| **SQL injection (FP-SEC-2)** | All DB access via Django ORM (parameterized). Test: `SecurityTests.test_sql_injection_is_bound_not_executed` inserts `'; DROP TABLE jobs_job; --` as a job title and asserts the table survives and the string is stored verbatim. |
| **XSS (FP-SEC-3)** | Django templates auto-escape all variables. No `|safe` on user input anywhere. `description` uses `|linebreaks`, which escapes. Test: `SecurityTests.test_xss_payload_is_escaped` saves `<script>alert(1)</script>` as a job title, renders the detail page, asserts `&lt;script&gt;` present and raw `<script>alert(1)</script>` absent. |
| **Secrets (FP-SEC-4)** | `SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or get_random_secret_key()`; `DEBUG = os.environ.get("DJANGO_DEBUG") == "1"`. `.env.example` contains placeholders only. `.env` is in `.gitignore`. |
| **Password storage (FP-AUTH-2)** | Django's default PBKDF2-SHA256 hashing; tested in `PasswordStorageTests.test_password_is_hashed`. |
| **Malformed session cookie (FP-AUTH-3)** | `accounts/middleware.py::DropMalformedSessionCookieMiddleware` (before `SessionMiddleware`) drops a `sessionid` cookie containing a NUL byte, so a malformed cookie is treated as no session instead of 500ing every page at the session lookup. Tested in `MalformedSessionCookieTests`. |
| **Static path traversal (FP-SEC-1)** | `runserver --insecure` serves static files through `accounts/staticfiles_handler.py::SafeStaticFilesHandler`, which maps `SuspiciousFileOperation` (a `/static/` path containing a `..` segment) to 404 instead of an unhandled 500; nothing outside the static root is served either way. Tested in `StaticPathTraversalTests`. |
| **Test isolation (FP-SEC-4)** | Every test uses Django's isolated `test_honk` database, created and destroyed by `manage.py test`. No real third-party services called. |

## 8. UI screens

| Screen | Route | Role |
|---|---|---|
| Home | `/accounts/home/` | any |
| Register | `/accounts/register/` | anon |
| Log in | `/accounts/login/` | anon |
| Candidate dashboard | `/accounts/dashboard/` | candidate |
| Employer dashboard | `/accounts/dashboard/` | employer |
| Candidate profile | `/accounts/profile/` | candidate |
| Company profile | `/accounts/company/` | employer |
| Job recommendations | `/jobs/dashboard/` | candidate |
| Job detail + Apply | `/jobs/<id>/` | candidate |
| My applications | `/jobs/my-applications/` | candidate |
| Book interview | `/jobs/applications/<id>/slots/` | candidate |
| Employer job list | `/jobs/` | employer |
| Create/edit job | `/jobs/new/`, `/jobs/<id>/edit/` | employer |
| Applicant management | `/jobs/<id>/applicants/` | employer |
| Availability slots | `/jobs/slots/` | employer |

## 9. Deterministic seed data

`jobs/management/commands/seed.py` wipes and repopulates:

- 5 users total: 2 employers + 3 candidates
- 3 jobs: Backend Engineer (Python, SQL), Rust Systems Engineer (Rust), Graduate Generalist (no required skills)
- The four FP-MATCH-1 examples: Alice (Python, SQL) → Backend = 100; Bob (Python) → Backend = 50; Carol (Rust) → Backend = 0; any candidate → Graduate Generalist = 100
- 5 applications covering all four statuses (2 interviewing, 1 pending, 1 rejected, 1 accepted)
- 3 slots at fixed UTC times: the shared racing slot on 2027-06-01 02:00 UTC, a second future slot on 2027-06-02 02:00 UTC, and a past slot on 2025-01-01 (must not appear as bookable)
 
ID sequences are reset on every run, so repeated runs produce the same rows with the same IDs.

## 10. Known limitations (unchanged from README)