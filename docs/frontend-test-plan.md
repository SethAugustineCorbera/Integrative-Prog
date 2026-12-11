# Front-End and SQLite Smoke-Test Plan

This is a manual verification checklist for a presentation setup. The automated Python suite uses temporary SQLite databases and does not replace these browser and API checks. Record the date, browser, test account roles, actual outcome, and any issue for each executed case.

## Setup

1. Configure the local `.env`. For a new installation only, initialize the database with `python python.py init-db`; do not run this on the migrated database.
2. Start the Flask Hub with `.\.venv\Scripts\python.exe python.py serve`; it serves both the browser front end and API, using the project's SQLite database.
3. Confirm `http://127.0.0.1:8000/api/health` reports a connected database.
4. Provision one test student, staff account per office, and an admin account using the admin account-management workflow. No public student registration or demo accounts are available.
5. Open `http://127.0.0.1:8000/` in a browser and keep the Hub console available for errors.

## Manual cases

| ID | Scenario | Steps | Expected result | Actual result / evidence |
|---|---|---|---|---|
| FE-01 | API and database startup | Open `/api/health`. | HTTP 200 and database status `connected`; no database credentials appear in the response. | Passed 2026-11-14: HTTP 200, database connected. |
| FE-02 | Invalid login | Submit an unknown username or incorrect password. | Login remains on the page, shows an error, and does not create an authenticated session. | Pending |
| FE-03 | Student login and status | Sign in with a provisioned student account. | Student clearance page loads through the API and displays the linked student's office records and overall status. | Pending |
| FE-04 | Student office boundary | While signed in as a student, request the office queue route. | API rejects the request; changing browser UI state cannot grant staff access. | Pending |
| FE-05 | Staff office queue | Sign in with a provisioned Library account. | The Library queue lists every active student with the current Library status; other office queues remain inaccessible. | Pending |
| FE-06 | Staff sign-off | Sign off an eligible queued record with a reason. | The status changes to CLEARED and the audit record is written. | Pending |
| FE-07 | Staff HOLD | Place a HOLD with a reason; then try without a reason. | Valid HOLD is saved with an audit event; missing reason is rejected with a visible error. | Pending |
| FE-08 | Cross-office staff restriction | Attempt to access or change a different office's record. | API rejects the action; no record is changed. | Pending |
| FE-09 | Clearance QR availability and sign-off gate | Sign in as an active student with a HOLD, request and scan the QR, then try Registrar sign-off; repeat after all prerequisite offices clear. | QR remains available for lookup while held and reports the office status; Registrar cannot sign until all prerequisites clear. Cleared student can use the QR for final review; short code remains available for manual entry. | Pending |
| FE-10 | Slip verification | Verify a scanned signed token while an office is on HOLD, then after clearing prerequisites; also try a modified, revoked, or expired token. | An authentic token verifies for lookup and reports `clearance_ready: false` while held; it cannot authorize Registrar sign-off. Invalid, revoked, or expired slips are reported as unverified. | Pending |
| FE-11 | Admin access and import monitor | Sign in with a provisioned admin account; open the monitor. | Admin can see import status and available admin actions; staff and student accounts cannot use these routes. | Pending |
| FE-12 | Signed import | Upload a sample file with a valid matching manifest, then change the file and upload again. | Valid import reports row counts; changed content is rejected before data is applied. | Pending |
| FE-13 | Masked reports | Download JSON, CSV, and XML reports. | Each format is valid and student identifiers are masked in public report output. | Pending |
| FE-14 | Logout and session expiry | Log out, then use a previously obtained token and check another tab signed into the same account. | Logout invalidates the token and signs out the other tab; protected routes require authentication. | Pending |
| FE-15 | PWA app shell and API privacy | Open browser developer tools and reload the page; inspect Cache Storage and API response headers. | Static app-shell assets may be cached; no `/api/` responses or sensitive student data are cached, and API responses include `Cache-Control: no-store`. | Pending |
| FE-16 | Public student registration is disabled | Attempt public registration with a valid active roster record and a privileged role; inspect the login page. | API rejects both requests with 403 `registration_disabled`, creates no account, and the login page directs students to the Hub administrator. | Pending |
| FE-17 | Admin student provisioning | As admin, provision an active roster student; attempt to provision a missing or inactive student. | Active roster students can be provisioned by admin; missing/inactive roster records are rejected. The student can sign in with the issued credentials. | Pending |
| FE-18 | Admin user management | As admin, create an assigned staff account; change its role/office; reset its password; verify old sessions no longer work; then inspect the user audit log. | Only admins can manage accounts; role/office assignments are validated; account events appear in Audit log; passwords and sensitive values are not listed or audited. | Pending |
| FE-19 | Same-origin UI and API | Open the UI at `http://127.0.0.1:8000/`, sign in, and edit an account as admin. | The UI loads from the Python Hub and API requests succeed on the same origin without a separate web server. | Pending |
| FE-20 | Registrar final sign-off gate | With a Registrar staff account, attempt signing without a slip, with a different student's slip, and with one of the first three offices on HOLD; then scan a valid slip for an eligible student. | Every invalid attempt is rejected; only the valid same-student slip after all three office approvals can complete Registrar sign-off. | Pending |
| FE-21 | Calendar event management | As admin, use the month-grid calendar to add an event, edit its date/details, and delete it; view each state as a student on the Deadline calendar. | Admin and student views use the same calendar layout; changes persist and the student calendar shows the current event on its date. | Pending |
| FE-22 | Registrar follows prerequisite HOLD | With a Registrar record cleared, place one of the first three offices on HOLD, then resolve that office's requirement. | Registrar immediately shows HOLD, stays on HOLD after the prerequisite is resolved, and requires a separate QR-verified final sign-off. | Pending |
| FE-23 | Office list completeness | Open each office queue with active students who have and do not have obligations. | Accounting, Library, Registrar, and Student Affairs each show all active students with the office-specific status. | Pending |
| FE-24 | Student ID status lookup and signing | On an office's Verify Slip tab, enter one exact active-roster student ID. Verify an assigned office sees only its own status, while Registrar sees all office statuses; choose **Continue to clearance signing** and try an eligible sign-off. | ID lookup is clearly labeled as status only, not a signed-slip verification; only authorized staff can sign for their office. Unknown/malformed IDs explain that the exact Registrar ID is required. | Pending |
| FE-25 | Registrar masterlist details | Open **Masterlist** as Registrar, inspect active student rows, then search by year level and email. | Every row displays Student ID, name, program, year level, and email; search finds matching records and missing email displays a dash. | Pending |
| FE-26 | Same-browser account isolation | Sign in as account A in one tab, then sign in as account B in another tab using the same browser profile. Return to tab A and try a protected action. | Tab A is signed out and redirected; it cannot continue using account A while B is active. Logging out in one tab also signs out other tabs for that account. | Pending |
| FE-27 | RFID card registration | As admin, scan/type a new card ID, choose an active student from the list, register it, then scan it in Card Lookup. Try replacing that student's card. | Registration succeeds for the selected student; lookup returns that student and replacement invalidates the old card. | Pending |
| FE-28 | Camera QR scanning | Open Verify Slip over HTTPS or localhost, allow camera permission, and scan a student QR. Repeat in a browser without `BarcodeDetector`. | QR decodes to the signed token (not the printed ECH short code); camera scan fills the signed-token field and submits verification, with jsQR fallback when native detection is unavailable or returns no result. | Pending |

## Completion record

| Date | Tester | Browser/version | Passed | Failed | Notes/evidence location |
|---|---|---|---:|---:|---|
| Pending | — | — | — | — | Complete during the local Python/SQLite browser smoke test. |

Do not mark a case passed until it has been run against the intended local Python/SQLite setup. Capture only fictional demo data in screenshots. Do not include real student data, credentials, or tokens in evidence.
