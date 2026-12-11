# User Guide

## Before using the Hub

The operator starts the Python Hub, which serves both the browser pages and API, then signs in with an account created for the correct role. XAMPP is not required. The Hub stores data in SQLite; the browser never connects directly to the database file.

## Provisioning a student account

The Hub does **not** have a Registrar data-entry page. The Registrar system is the
official masterlist and is read through the Registrar API. The Hub's
**Sync Registrar masterlist** button only copies records from that API; it
cannot add students to the Registrar system. The **Users** page creates Hub
accounts for students already present in the synced roster; it does not create
Registrar records.

Student self-registration is disabled. A Hub administrator must create an
account for a student with an active, synchronized Registrar record. The
bundled starter-kit records are fictional and for local testing only.

### Step-by-step: make a student able to log in

1. **Choose the roster source.** The repository now includes
   `IT312_Final_Project_Starter_Kit`, whose read-only mock serves 40 synthetic
   students from `registrar_students.json`. For real school data, obtain the
   official Registrar service URL and API key from the LMS or instructor. Do
   not put a real API key in this repository, screenshots, messages, or source
   code.
2. **Add or confirm the student in the Registrar source.** Use the Registrar
   service's own admin page, fixture/data file, or instructions to add the
   official student record (student number, full name, program, year, email,
   and active status). That screen belongs to the Registrar service, not to
   the Hub. The bundled mock is read-only and has no add-student page or POST
   endpoint. To add a demo-only student, edit
   `IT312_Final_Project_Starter_Kit/registrar_students.json` using the existing
   record format and restart the mock server. For example, add one new object
   to its `students` array, using a unique student ID:

   ```json
   {
     "student_id": "2026-12345",
     "last_name": "Example",
     "first_name": "Demo",
     "middle_initial": "A",
     "program_code": "BSIT",
     "program_name": "Bachelor of Science in Information Technology",
     "year_level": 1,
     "email": "demo.example@example.invalid",
     "status": "ENROLLED"
   }
   ```

   This entry is fictional and for testing only. Restart the mock after
   editing, then sync again. For official data, use the
   school's approved Registrar process; do not insert a made-up record into
   the Hub SQLite database.
3. **Configure the Hub connection locally.** In the project folder, make a
   local `.env` file by copying `.env.example` only if one does not already
   exist:

   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   notepad .env
   ```

   For the bundled demo, set `REGISTRAR_API_URL` to
   `http://127.0.0.1:8001/api/v1` and `REGISTRAR_API_KEY` to a private local
   development key. For an official service, use its assigned URL/key instead.
   Keep existing
   secrets unchanged; set `DB_PATH` only if you need a non-default SQLite
   location. Save `.env`; do not commit it or share the key. If `.env` already
   exists, edit it instead of overwriting it.
4. **Start the mock API for the bundled demo.** In one PowerShell window, load
   the key from `.env` and run the mock:

   ```powershell
   $line = Get-Content .env | Where-Object { $_.StartsWith('REGISTRAR_API_KEY=') } | Select-Object -First 1
   $env:REGISTRAR_API_KEY = $line.Substring('REGISTRAR_API_KEY='.Length)
   .\.venv\Scripts\python.exe .\IT312_Final_Project_Starter_Kit\registrar_mock_api.py
   ```

   Leave this window running. Its health endpoint is
   `http://127.0.0.1:8001/api/v1/health`. One active synthetic
   example from the bundled data is student number `2026-29417`, name
   `Mark D. Navarro`. No Hub account has been created for it yet.
5. **Restart the Python API.** In the PowerShell window running the Hub API,
   press
   `Ctrl+C`, then start it again from the project directory:

   ```powershell
   .\.venv\Scripts\python.exe python.py serve
   ```

   Leave this window running. Check `http://localhost:8000/api/health` and
   confirm the database reports `"connected"`.
6. **Sync the roster.** Sign in to the Hub as an administrator, open
   **Import monitor**, and click **Sync Registrar masterlist**. A success
   message reports how many records were synchronized. Alternatively, run this
   in another PowerShell window from the project directory:

   ```powershell
   .\.venv\Scripts\python.exe python.py sync-registrar
   ```

   A `503` or `502` means the API URL/key is missing or rejected, or the
   Registrar service is unavailable. Check the URL, key, and that the
   Registrar service is running. The bundled mock intentionally returns HTTP
   503 once per ten requests; the Hub client retries temporary server errors.
   If sync reports zero records, check that the source roster actually contains
   active records.
7. **Create the Hub account.** Sign in as an admin, open **Users**, choose
   **Student** in **Create account**, select the active student record, enter
   a unique username and initial password (at least 12 characters), confirm
   the password, and click **Create account**. Give the initial password to
   the student through an approved private channel. The Hub does not email it.
8. **Verify login.** Return to the login page, enter the Hub username and
   password, and select **Log in**. A successful student login opens the
   student page. The login is a Hub account; the student does not log
   into the Registrar service with these credentials.

### What common messages mean

- **“No active Registrar records are loaded”**: the Registrar API key is
  missing/placeholder, sync has not run, or the returned roster has no active
  students. Complete steps 1–6 before creating the account.
- **Student account cannot be created**: confirm the selected record exists
  and is active in the synchronized Registrar masterlist. Public
  self-registration is disabled; contact a Hub administrator.
- **Account already exists**: that student already has a Hub account, or the
  chosen username is already used. Try the existing login. If the student
  cannot access the account, an admin can set a new password from **Users**.
- **Cannot reach the Hub API**: start/restart `python.py serve` and make sure
  the page is opened at `http://127.0.0.1:8000/`, not by opening an `.html`
  file directly.
- **Login rejected**: use the Hub username and password created in step 7.
  Registrar API credentials are not student login credentials.

## Student

### Get an account and sign in

1. Ask the Hub administrator to confirm your active Registrar record and create your student account.
2. Receive your username and initial password through an approved private channel.
3. Enter those credentials on the login page and select **Log in**. Contact the administrator if you need a password reset; public self-registration is disabled.

After signing in:

1. Review the overall result and each required office's CLEARED/HOLD status and reason.
2. Resolve holds with the named office. The student view is read-only.
3. After Library, Accounting, and Student Affairs have all signed you off, open **Clearance slip**. Show its QR code or short code to the Registrar for the final review. The QR encodes the signed token; the `ECH-...` short code printed below it is available for manual entry. Both are reused until the slip expires after 30 days.
4. Open **Deadline** for the configured number of working days and the Philippine holidays/weekends skipped.
5. Use **Log out** to invalidate the API session.

## Office staff

1. Sign in with an account assigned to your office.
2. Use **Office queue** to review every active student and that office's current status. A staff account cannot access another office's queue.
   Registrar staff can also open **Masterlist** to review student ID, name, program, year level, and email. Search supports all of these fields; an unavailable email is shown as —.
3. Check the authoritative office record and settle outstanding obligations. The Library, Accounting, and Student Affairs workflows may clear an eligible student once their checks pass; add a HOLD with a clear reason when an outstanding item exists. A HOLD or unreviewed requirement in any of those three offices also places Registrar on HOLD. Clearing the office requirement does not clear Registrar; final sign-off still requires Registrar staff to verify the student's signed QR/code.
4. Use **HOLD summary** for the office's current unresolved records.
5. Use **Verify Slip** to scan the student's QR (it encodes the long signed token), paste that token, or enter the separate printed `ECH-...` short code. An authentic QR can verify for lookup while an office is on HOLD; the result shows the office statuses and reasons visible to your role and indicates that clearance is not ready. A registered RFID card scan identifies the student and shows current clearance only; it is not proof of a signed slip. Non-Registrar staff see only their own office's details; Registrar staff can see all offices.
6. After a successful card lookup, select **Review and continue to signing** and check the obligations. A staff account can sign only for its assigned office. Registrar staff must first verify the student's signed QR/code, confirm an active masterlist record and all three office sign-offs, then complete the final sign-off. A HOLD or unreviewed requirement in Library, Accounting, or Student Affairs keeps Registrar on HOLD and blocks the final-sign-off action. Resolving it does not automatically clear Registrar. A card scan or slip verification alone never signs a student off. Students can view their own status and request a QR for lookup while on HOLD, but cannot sign themselves off.
7. Every sign-off and hold action is recorded in the admin audit log.

### Phone as a wireless scanner (Option 2)

Use a phone QR/barcode scanner app with a PC/Windows receiver that sends each scan as keyboard input (keyboard-wedge mode). This is the simplest local-network setup: the phone sends text to the PC receiver, and the Hub browser processes it; the phone does not connect directly to the Python API.

The following steps cover pairing, testing, and troubleshooting without exposing the Hub API to the network.

1. Connect the PC and phone to the same trusted Wi-Fi. Install the scanner app and its PC receiver, then pair them as directed by the app. If Windows Firewall prompts, allow the receiver on **Private networks only**.
2. On the PC, sign in and open **Verify Slip**. Admin can register and look up cards; use the office account assigned to the student's office for sign-off.
3. For an RFID card, focus the card-ID field in the PC browser. For a QR slip scanned with a phone app, focus the **Signed token from the QR** field instead. The printed `ECH-...` code is a separate manual fallback. Enable sending scanned text to the paired PC and set an Enter/Return suffix if available. A USB RFID reader that types the card ID and Enter works the same way.
4. An Admin can register a student's card by scanning its card ID in the Admin **Verify Slip** tab, then choosing the student from the active Registrar list. To identify a student later, focus the card field on the appropriate office's **Verify Slip** page and scan the registered card. Card IDs identify students and show current status; they are not signed slips.
5. For a staff sign-off, select **Review and continue to signing**, check the office obligations, then explicitly click **Sign off now**. A scan or a successful lookup never signs a student off by itself.

If the scan does not appear, refocus the PC scan field and verify both devices are still paired. The Student ID, short-code, and signed-token inputs remain available for manual entry. Alternatively, use **Scan QR with camera** in Verify Slip; the browser needs camera permission and a secure HTTPS or localhost page. Do not expose the Flask API to the public internet.

## Admin

1. Sign in with an admin account.
2. On **Import monitor**, upload a Library XML or Accounting CSV together with its signed manifest. For the starter kit's synthetic files, first sync the Registrar roster, copy only the raw XML/CSV into `drop_folder\` (not the kit's demo-key manifest), then run `python python.py sign-manifest "<file path>" --source library` or `--source accounting` before importing. The helper uses this Hub's local HMAC secret; do not use it to replace real source-office signatures.
3. Select **Sync Registrar masterlist** to call the configured Registrar API. Syncing updates enrollment data but does not automatically sign students off; assigned Registrar staff must manually review pending records. Existing staff-entered decisions are preserved.
4. Open **Calendar Events** to view the same month-grid style as the student Deadline calendar. Select a date to add, edit, or delete the events students will see.
5. Open **Users** to view/search accounts; filter by role or active status; create a student, staff, or admin account; edit the login ID, role, activation, linked student, profile, or staff office; or set a new password. Student accounts must link to an existing active Registrar record, and staff accounts require an office assignment.
6. Account creation requires the administrator to choose an initial password. Password reset requires a new password and signs out all existing sessions. Share initial/reset passwords through an approved private channel; this system does not send email or password-reset links.
7. The last active administrator cannot be deactivated or demoted, and an administrator cannot deactivate or demote their own account.
8. Review **Reports** and download CSV, JSON, or XML. Student numbers are masked in each report.
9. Review **Audit log**, **HOLD summary**, and **Import monitor** for operational events, including account changes.
10. Admin queue pages and the Admin **Verify Slip** tool are read-only for clearance changes. The Admin **Verify Slip** tab can register or replace one card for an active student; card scans then look up that student's current status. Office sign-off and HOLD changes require an assigned staff account.

## Import outcomes

- **COMPLETED**: manifest and all rows validated.
- **PARTIAL**: manifest passed; valid rows were applied and invalid rows logged with row numbers and reasons.
- **REJECTED**: manifest/file verification failed or the import was not parseable. No source rows were applied.

On the admin screen, the rejection table uses batch ID and row reference rather than copying student data. For incident follow-up, use the original source file only if permitted by the institution's data policy.

## Privacy and consent

Only fictional local demo data is supplied by the code. Do not use real student records in a public demo. Rater names, signatures, and photos are personal data: collect them only through the official project evaluation process and with the required consent.
