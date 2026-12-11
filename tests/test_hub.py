from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

import hub
import python as hub_cli
from importer import (
    _map_record,
    _xml_records,
    create_manifest,
    process_bytes,
    process_path,
    verify_manifest,
    write_hold_summary,
)
from integration_clients import IntegrationError, fetch_public_holidays, fetch_registrar_students


PASSWORD = "LocalTestPassword123!"
TEST_HMAC = "test-hmac-secret-that-is-long-enough-123456"
TEST_SLIP = "test-slip-secret-that-is-long-enough-123456"
TEST_PASSWORD_HASH = hub.hash_password(PASSWORD)


SQLITE_SCHEMA = """
CREATE TABLE offices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    required_for_clearance INTEGER NOT NULL
);
CREATE TABLE students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_number TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    program TEXT NOT NULL,
    year_level INTEGER NOT NULL,
    email TEXT,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    student_id INTEGER UNIQUE,
    office_id INTEGER,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE clearance_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    office_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    updated_by INTEGER,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(student_id, office_id)
);
CREATE TABLE audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER,
    action TEXT NOT NULL,
    student_id INTEGER,
    office_id INTEGER,
    reason TEXT,
    details_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    source TEXT NOT NULL,
    file_sha256 TEXT,
    nonce TEXT UNIQUE,
    manifest_verified INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    imported_count INTEGER NOT NULL DEFAULT 0,
    rejected_count INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE import_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    row_reference TEXT NOT NULL,
    reason TEXT NOT NULL,
    record_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE clearance_slips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_code TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    signature TEXT NOT NULL,
    student_id INTEGER NOT NULL,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE student_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id TEXT NOT NULL UNIQUE,
    student_id INTEGER NOT NULL UNIQUE,
    registered_by INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE calendar_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    event_date TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE holidays (
    holiday_date TEXT NOT NULL,
    local_name TEXT NOT NULL,
    english_name TEXT NOT NULL,
    country_code TEXT NOT NULL,
    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (holiday_date, country_code)
);
"""


class HubTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "hub-test.sqlite3"
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SQLITE_SCHEMA)
        self.connection.executemany(
            "INSERT INTO offices (code, name, required_for_clearance) VALUES (?, ?, 1)",
            [
                ("registrar", "Registrar"),
                ("library", "Library"),
                ("accounting", "Accounting / Cashier"),
                ("student-affairs", "Student Affairs"),
            ],
        )
        hub.app.config.update(
            TESTING=True,
            DB_MODE="sqlite",
            DB_PATH=str(self.db_path),
            HMAC_SECRET=TEST_HMAC,
            SLIP_SIGNING_KEY=TEST_SLIP,
            SECRET_KEY="test-flask-secret-123456789012345678901234",
            CLEARANCE_WORKING_DAYS=2,
            HOLIDAYS_COUNTRY="PH",
            FRONTEND_ORIGINS=[
                "http://localhost",
                "http://localhost:8000",
                "http://127.0.0.1:8000",
            ],
            REGISTRAR_API_URL="",
            REGISTRAR_API_KEY="",
            DROP_FOLDER=str(Path(self.temp_dir.name) / "drop"),
            ARCHIVE_FOLDER=str(Path(self.temp_dir.name) / "archive"),
            REPORT_FOLDER=str(Path(self.temp_dir.name) / "reports"),
        )
        self.db_patcher = patch.object(hub, "get_db", return_value=self.connection)
        self.db_patcher.start()
        self.client = hub.app.test_client()
        with hub.app.app_context():
            hub.upsert_student(
                {
                    "student_number": "2023-0001-14",
                    "full_name": "Alex Rivera",
                    "program": "BSIT",
                    "year_level": 3,
                    "email": "alex@example.invalid",
                    "active": 1,
                }
            )
            hub.upsert_student(
                {
                    "student_number": "2023-0002-14",
                    "full_name": "Jamie Santos",
                    "program": "BSIT",
                    "year_level": 2,
                    "email": "jamie@example.invalid",
                    "active": 1,
                }
            )
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s", ("2023-0001-14",)
            )
            held_student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s", ("2023-0002-14",)
            )
            offices = hub.query_all(
                """SELECT id, code FROM offices
                   ORDER BY CASE WHEN code = 'registrar' THEN 1 ELSE 0 END, id"""
            )
            for office in offices:
                hub.upsert_clearance(
                    student["id"], office["id"], "CLEARED", "Verified.", "test", None
                )
                status = (
                    "HOLD"
                    if office["code"] in {"library", "registrar"}
                    else "CLEARED"
                )
                hub.upsert_clearance(
                    held_student["id"], office["id"], status, "Test record.", "test", None
                )
            hub.commit()

    def tearDown(self) -> None:
        self.db_patcher.stop()
        self.connection.close()
        self.temp_dir.cleanup()

    def login(self, username: str = "test.student") -> str:
        response = self.client.post(
            "/api/auth/login",
            json={"username": username, "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        return response.get_json()["token"]


class PasswordTests(HubTestCase):
    def test_hash_verifies_correct_password(self) -> None:
        stored = hub.hash_password(PASSWORD)
        self.assertTrue(hub.verify_password(PASSWORD, stored))

    def test_password_hashes_use_independent_salts(self) -> None:
        self.assertNotEqual(hub.hash_password(PASSWORD), hub.hash_password(PASSWORD))

    def test_wrong_password_is_rejected(self) -> None:
        self.assertFalse(hub.verify_password("not-the-password", hub.hash_password(PASSWORD)))

    def test_malformed_password_hash_is_rejected(self) -> None:
        self.assertFalse(hub.verify_password(PASSWORD, "bad$hash"))


class ScheduleTests(unittest.TestCase):
    def test_schedule_installer_registers_daily_jobs_in_order(self) -> None:
        args = SimpleNamespace(
            registrar_time="01:00",
            import_time="02:00",
            summary_time="02:15",
        )
        with patch(
            "python.subprocess.run",
            return_value=SimpleNamespace(stdout="SUCCESS"),
        ) as run:
            hub_cli._install_schedule(args)
        self.assertEqual(run.call_count, 3)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual([command[5] for command in commands], ["01:00", "02:00", "02:15"])
        self.assertTrue(all(command[1:4] == ["/Create", "/SC", "DAILY"] for command in commands))
        self.assertIn("sync-registrar", commands[0][-2])
        self.assertIn("run-imports", commands[1][-2])
        self.assertIn("hold-summary", commands[2][-2])

    def test_schedule_installer_rejects_invalid_time_before_creating_tasks(self) -> None:
        args = SimpleNamespace(
            registrar_time="25:00",
            import_time="02:00",
            summary_time="02:15",
        )
        with patch("python.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "HH:MM"):
                hub_cli._install_schedule(args)
        run.assert_not_called()


class ManifestTests(HubTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.file_bytes = b"<library><borrower/></library>"
        self.manifest = create_manifest(
            "library.xml", "library", self.file_bytes, TEST_HMAC
        )

    def test_valid_signed_manifest_passes(self) -> None:
        self.assertIsNone(
            verify_manifest(self.manifest, "library.xml", self.file_bytes, TEST_HMAC)
        )

    def test_changed_source_file_fails_digest_check(self) -> None:
        error = verify_manifest(
            self.manifest, "library.xml", self.file_bytes + b"x", TEST_HMAC
        )
        self.assertEqual(error, "File digest does not match the signed manifest.")

    def test_changed_manifest_field_fails_signature_check(self) -> None:
        changed = dict(self.manifest, source="accounting")
        self.assertIn("Source does not match", verify_manifest(
            changed, "library.xml", self.file_bytes, TEST_HMAC
        ))

    def test_missing_manifest_field_is_rejected(self) -> None:
        changed = dict(self.manifest)
        changed.pop("nonce")
        self.assertEqual(
            verify_manifest(changed, "library.xml", self.file_bytes, TEST_HMAC),
            "Manifest is missing a required field.",
        )

    def test_invalid_source_type_is_rejected(self) -> None:
        changed = dict(self.manifest, source=["library"])
        self.assertIn("source must be", verify_manifest(
            changed, "library.xml", self.file_bytes, TEST_HMAC
        ))

    def test_wrong_extension_is_rejected(self) -> None:
        changed = create_manifest("library.csv", "library", self.file_bytes, TEST_HMAC)
        self.assertEqual(
            verify_manifest(changed, "library.csv", self.file_bytes, TEST_HMAC),
            "Source does not match the file format.",
        )

    def test_stale_manifest_is_rejected(self) -> None:
        from datetime import datetime, timedelta, timezone

        changed = dict(self.manifest)
        changed["generated_at"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        self.assertIn("24-hour", verify_manifest(
            changed, "library.xml", self.file_bytes, TEST_HMAC
        ))


class MappingTests(HubTestCase):
    def test_import_operational_error_leaves_source_and_manifest_in_drop_folder(self) -> None:
        drop = Path(self.temp_dir.name) / "drop"
        drop.mkdir()
        source = drop / "library.xml"
        manifest = drop / "library.xml.manifest.json"
        source.write_bytes(b"<library/>")
        manifest.write_bytes(b"{}")
        original_secret = hub.app.config["HMAC_SECRET"]
        hub.app.config["HMAC_SECRET"] = ""
        try:
            with hub.app.app_context():
                with self.assertRaisesRegex(RuntimeError, "HUB_HMAC_SECRET"):
                    process_path(source)
        finally:
            hub.app.config["HMAC_SECRET"] = original_secret
        self.assertTrue(source.exists())
        self.assertTrue(manifest.exists())

    def test_library_xml_records_are_extracted(self) -> None:
        records = _xml_records(
            b"<export><borrower><student_id>2023-0001-14</student_id>"
            b"<unreturned_books>2</unreturned_books><fine>0</fine></borrower></export>"
        )
        self.assertEqual(records[0]["student_number"], "2023-0001-14")
        self.assertEqual(records[0]["book_count"], "2")

    def test_malformed_library_xml_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "malformed"):
            _xml_records(b"<library>")

    def test_library_issues_map_to_hold(self) -> None:
        record = _map_record(
            "library",
            {"student_number": "2023-0001-14", "book_count": "2", "fine": "12.50"},
            1,
        )
        self.assertEqual(record["status"], "HOLD")
        self.assertIn("unreturned book", record["reason"])

    def test_library_unpaid_fines_field_maps_to_hold(self) -> None:
        rows = _xml_records(
            b"<borrowers><borrower><studentNo>2023-0001-14</studentNo>"
            b"<unreturnedBooks>0</unreturnedBooks><unpaidFines>40.50</unpaidFines>"
            b"<lastBorrowed>09/09/2026</lastBorrowed></borrower></borrowers>"
        )
        record = _map_record("library", rows[0], 1)
        self.assertEqual(rows[0]["fine"], "40.50")
        self.assertEqual(record["status"], "HOLD")
        self.assertIn("40.50", record["reason"])

    def test_library_malformed_borrow_date_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "last-borrowed date"):
            _map_record(
                "library",
                {
                    "student_number": "2023-0001-14",
                    "book_count": "1",
                    "fine": "0",
                    "last_borrowed": "31/09/2026",
                },
                1,
            )

    def test_accounting_missing_balance_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "accounting balance is missing"):
            _map_record(
                "accounting",
                {"student_number": "2023-0001-14", "paid": "100.00"},
                2,
            )

    def test_accounting_malformed_payment_metadata_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "accounting paid"):
            _map_record(
                "accounting",
                {
                    "student_number": "2023-0001-14",
                    "balance": "0",
                    "paid": "abc",
                },
                2,
            )

    def test_zero_library_issues_map_to_cleared(self) -> None:
        record = _map_record(
            "library",
            {"student_number": "2023-0001-14", "book_count": "0", "fine": "0"},
            1,
        )
        self.assertEqual(record["status"], "CLEARED")

    def test_accounting_thousands_separator_is_parsed(self) -> None:
        record = _map_record(
            "accounting",
            {"student_number": "2023-0001-14", "balance": "PHP 1,250.00"},
            2,
        )
        self.assertEqual(record["status"], "HOLD")
        self.assertIn("1,250.00", record["reason"])

    def test_negative_accounting_balance_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-negative"):
            _map_record(
                "accounting",
                {"student_number": "2023-0001-14", "balance": "-1"},
                2,
            )

    def test_import_applies_valid_rows_and_records_unknown_student(self) -> None:
        payload = (
            b"student_id,balance\n"
            b"2023-0001-14,0\n"
            b"2023-9999-99,25.00\n"
        )
        manifest = create_manifest("balances.csv", "accounting", payload, TEST_HMAC)
        with hub.app.app_context():
            result = process_bytes(
                "balances.csv", payload, json.dumps(manifest).encode("utf-8")
            )
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual((result["imported"], result["rejected"]), (1, 1))

    def test_library_imported_fine_updates_student_and_registrar_status(self) -> None:
        payload = (
            b"<borrowers><borrower><studentNo>2023-0001-14</studentNo>"
            b"<unreturnedBooks>0</unreturnedBooks><unpaidFines>40.50</unpaidFines>"
            b"<lastBorrowed>09/09/2026</lastBorrowed></borrower></borrowers>"
        )
        manifest = create_manifest("library.xml", "library", payload, TEST_HMAC)
        with hub.app.app_context():
            result = process_bytes(
                "library.xml", payload, json.dumps(manifest).encode("utf-8")
            )
            student = hub._find_student("2023-0001-14")
            status = hub.clearance_for_student(student)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["imported"], 1)
        offices = {row["office_code"]: row for row in status["offices"]}
        self.assertEqual(offices["library"]["status"], "HOLD")
        self.assertIn("40.50", offices["library"]["reason"])
        self.assertEqual(offices["registrar"]["status"], "HOLD")

    def test_import_replay_nonce_is_rejected(self) -> None:
        payload = b"student_id,balance\n2023-0001-14,0\n"
        manifest = create_manifest("balances.csv", "accounting", payload, TEST_HMAC)
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        with hub.app.app_context():
            first = process_bytes("balances.csv", payload, manifest_bytes)
            replay = process_bytes("balances.csv", payload, manifest_bytes)
        self.assertEqual(first["status"], "COMPLETED")
        self.assertEqual(replay["status"], "REJECTED")
        self.assertIn("already been processed", replay["message"])

    def test_tampered_import_file_is_rejected_before_mapping(self) -> None:
        payload = b"student_id,balance\n2023-0001-14,0\n"
        manifest = create_manifest("balances.csv", "accounting", payload, TEST_HMAC)
        with hub.app.app_context():
            result = process_bytes(
                "balances.csv", payload + b"2023-0002-14,0\n",
                json.dumps(manifest).encode("utf-8"),
            )
        self.assertEqual(result["status"], "REJECTED")
        self.assertFalse(result["manifest_verified"])


class IntegrationClientTests(HubTestCase):
    @patch("integration_clients._get_json")
    def test_registrar_json_maps_student_aliases(self, get_json: Any) -> None:
        get_json.return_value = {
            "students": [
                {"id": "2023-0001-14", "name": "Alex Rivera", "program": "BSIT", "year": 3}
            ]
        }
        students = fetch_registrar_students("http://mock.test", "demo-key")
        self.assertEqual(students[0]["student_number"], "2023-0001-14")
        self.assertEqual(students[0]["year_level"], 3)

    @patch("integration_clients._get_json")
    def test_registrar_bad_json_shape_is_reported(self, get_json: Any) -> None:
        get_json.return_value = {"results": []}
        with self.assertRaisesRegex(IntegrationError, "students array"):
            fetch_registrar_students("http://mock.test", "demo-key")

    @patch("integration_clients._get_json")
    def test_registrar_bad_student_field_is_reported(self, get_json: Any) -> None:
        get_json.return_value = {"students": [{"name": "No ID"}]}
        with self.assertRaisesRegex(IntegrationError, "invalid required fields"):
            fetch_registrar_students("http://mock.test", "demo-key")

    @patch("integration_clients._get_json")
    def test_starter_kit_registrar_fields_are_mapped(self, get_json: Any) -> None:
        get_json.return_value = {
            "page": 1,
            "size": 20,
            "total": 1,
            "has_next": False,
            "data": [
                {
                    "student_id": "2024-12345",
                    "first_name": "Ari",
                    "middle_initial": "M",
                    "last_name": "Santos",
                    "program_code": "BSIT",
                    "program_name": "Bachelor of Science in Information Technology",
                    "year_level": 2,
                    "email": "ari@example.invalid",
                    "status": "ENROLLED",
                }
            ],
        }
        students = fetch_registrar_students("http://mock.test/api/v1", "demo-key")
        self.assertEqual(len(students), 1)
        self.assertEqual(students[0]["student_number"], "2024-12345")
        self.assertEqual(students[0]["full_name"], "Ari M. Santos")
        self.assertEqual(students[0]["program"], "BSIT")
        self.assertEqual(students[0]["active"], 1)
        self.assertIn("size=20", get_json.call_args.args[0])

    @patch("integration_clients._get_json")
    def test_starter_kit_has_next_metadata_is_followed(self, get_json: Any) -> None:
        first_page = {
            "data": [
                {
                    "student_id": "2024-12345",
                    "first_name": "Ari",
                    "last_name": "Santos",
                    "program_code": "BSIT",
                    "year_level": 2,
                    "status": "ENROLLED",
                }
            ],
            "has_next": True,
        }
        second_page = {
            "data": [
                {
                    "student_id": "2025-54321",
                    "first_name": "Bo",
                    "last_name": "Cruz",
                    "program_code": "BSCS",
                    "year_level": 1,
                    "status": "LOA",
                }
            ],
            "has_next": False,
        }
        get_json.side_effect = [first_page, second_page]
        students = fetch_registrar_students("http://mock.test/api/v1", "demo-key")
        self.assertEqual(
            [student["student_number"] for student in students],
            ["2024-12345", "2025-54321"],
        )
        self.assertEqual(students[1]["active"], 0)
        self.assertIn("page=2", get_json.call_args_list[1].args[0])

    @patch("integration_clients._get_json")
    def test_registrar_next_page_metadata_is_followed(self, get_json: Any) -> None:
        get_json.side_effect = [
            {
                "students": [
                    {
                        "student_number": "2023-0001-14",
                        "full_name": "Alex Rivera",
                        "program": "BSIT",
                        "year_level": 3,
                    }
                ],
                "next_page": 3,
            },
            {
                "students": [
                    {
                        "student_number": "2023-0002-14",
                        "full_name": "Sam Lee",
                        "program": "BSIT",
                        "year_level": 2,
                    }
                ],
                "has_more": False,
            },
        ]
        students = fetch_registrar_students("http://mock.test", "demo-key")
        self.assertEqual(
            [student["student_number"] for student in students],
            ["2023-0001-14", "2023-0002-14"],
        )
        self.assertIn("page=3", get_json.call_args_list[1].args[0])

    def test_holiday_query_rejects_invalid_country(self) -> None:
        with self.assertRaises(IntegrationError):
            fetch_public_holidays(2026, "P1")


class ApiTests(HubTestCase):
    def setUp(self) -> None:
        super().setUp()
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s", ("2023-0001-14",)
            )
            held_student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s", ("2023-0002-14",)
            )
            library = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("library",)
            )
            hub.execute(
                "INSERT INTO users (username, password_hash, role, student_id) VALUES (%s, %s, %s, %s)",
                ("test.student", TEST_PASSWORD_HASH, "student", student["id"]),
            )
            hub.execute(
                "INSERT INTO users (username, password_hash, role, student_id) VALUES (%s, %s, %s, %s)",
                ("held.student", TEST_PASSWORD_HASH, "student", held_student["id"]),
            )
            hub.execute(
                "INSERT INTO users (username, password_hash, role, office_id) VALUES (%s, %s, %s, %s)",
                ("test.library", TEST_PASSWORD_HASH, "staff", library["id"]),
            )
            registrar = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("registrar",)
            )
            if registrar is not None:
                hub.execute(
                    "INSERT INTO users (username, password_hash, role, office_id) VALUES (%s, %s, %s, %s)",
                    ("test.registrar", TEST_PASSWORD_HASH, "staff", registrar["id"]),
                )
            hub.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)",
                ("test.admin", TEST_PASSWORD_HASH, "admin"),
            )
            hub.commit()

    def test_health_endpoint_checks_database(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["database"], "connected")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(response.headers["Pragma"], "no-cache")

    def test_calendar_events_can_be_created_edited_listed_and_deleted(self) -> None:
        admin_headers = {"Authorization": "Bearer " + self.login("test.admin")}
        created = self.client.post(
            "/api/admin/events",
            json={
                "title": "Enrollment day",
                "event_date": "2026-08-10",
                "description": "First-year students",
            },
            headers=admin_headers,
        )
        self.assertEqual(created.status_code, 201)
        event_id = created.get_json()["event"]["id"]

        student_headers = {"Authorization": "Bearer " + self.login()}
        visible = self.client.get("/api/events", headers=student_headers)
        self.assertEqual(visible.status_code, 200)
        self.assertEqual(visible.get_json()["events"][0]["title"], "Enrollment day")

        edited = self.client.put(
            "/api/admin/events/{}".format(event_id),
            json={
                "title": "Updated enrollment day",
                "event_date": "2026-08-11",
                "description": "",
            },
            headers=admin_headers,
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.get_json()["event"]["event_date"], "2026-08-11")

        removed = self.client.delete(
            "/api/admin/events/{}".format(event_id), headers=admin_headers
        )
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(
            self.client.get("/api/events", headers=student_headers).get_json()["events"],
            [],
        )

    def test_calendar_events_reject_invalid_dates_and_non_admin_writes(self) -> None:
        staff_headers = {"Authorization": "Bearer " + self.login("test.library")}
        forbidden = self.client.post(
            "/api/admin/events",
            json={"title": "Event", "event_date": "2026-01-01"},
            headers=staff_headers,
        )
        self.assertEqual(forbidden.status_code, 403)

        admin_headers = {"Authorization": "Bearer " + self.login("test.admin")}
        invalid = self.client.post(
            "/api/admin/events",
            json={"title": "Event", "event_date": "2026-02-30"},
            headers=admin_headers,
        )
        self.assertEqual(invalid.status_code, 400)

    def test_active_registrar_sync_keeps_final_signoff_pending(self) -> None:
        with hub.app.app_context():
            hub.upsert_student(
                {
                    "student_number": "2023-0003-14",
                    "full_name": "Pending Registrar",
                    "program": "BSIT",
                    "year_level": 1,
                    "active": 1,
                }
            )
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0003-14",),
            )
            registrar = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("registrar",)
            )
            hub._sync_registrar_clearance(student["id"], registrar["id"], True, None)
            hub.commit()
            status = hub.query_one(
                """SELECT status, reason FROM clearance_records
                   WHERE student_id = %s AND office_id = %s""",
                (student["id"], registrar["id"]),
            )
        self.assertEqual(status["status"], "HOLD")
        self.assertIn("Awaiting final sign-off", status["reason"])

    def test_hub_serves_login_page_and_public_assets_without_exposing_private_files(
        self,
    ) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("DNSC e-Clearance Hub", home.get_data(as_text=True))
        home.close()

        api_client = self.client.get("/assets/js/api.js")
        self.assertEqual(api_client.status_code, 200)
        self.assertIn(
            'window.location.port === "8000"', api_client.get_data(as_text=True)
        )
        api_client.close()

        for page, required_form in [
            ("/modules/admin/admin.html", 'id="card-register-form"'),
            ("/modules/registrar/registrar.html", 'id="card-lookup-form"'),
            ("/modules/library/library.html", 'id="card-lookup-form"'),
            ("/modules/accounting/accounting.html", 'id="card-lookup-form"'),
            ("/modules/student-affairs/student-affairs.html", 'id="card-lookup-form"'),
        ]:
            response = self.client.get(page)
            self.assertEqual(response.status_code, 200)
            self.assertIn(required_form, response.get_data(as_text=True))
            self.assertIn('id="scan-open"', response.get_data(as_text=True))
            response.close()

        admin_page = self.client.get("/modules/admin/admin.html")
        admin_html = admin_page.get_data(as_text=True)
        self.assertIn('id="calendar-event-form"', admin_html)
        self.assertIn('class="deadline-layout"', admin_html)
        self.assertIn('id="admin-cal-grid"', admin_html)
        admin_page.close()
        registrar_page = self.client.get("/modules/registrar/registrar.html")
        self.assertIn('id="verify-continue"', registrar_page.get_data(as_text=True))
        self.assertIn('id="sign-token"', registrar_page.get_data(as_text=True))
        registrar_page.close()

        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertEqual(self.client.get("/hub.py").status_code, 404)

    def test_protected_route_rejects_missing_token(self) -> None:
        self.assertEqual(self.client.get("/api/students/me/clearance").status_code, 401)

    def test_login_rejects_unknown_credentials(self) -> None:
        response = self.client.post(
            "/api/auth/login", json={"username": "missing", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 401)

    def test_login_rejects_sql_injection_username(self) -> None:
        response = self.client.post(
            "/api/auth/login",
            json={"username": "' OR 1=1 --", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("token", response.get_json())

    def test_login_rejects_unknown_fields(self) -> None:
        response = self.client.post(
            "/api/auth/login",
            json={"username": "test.student", "password": PASSWORD, "role": "admin"},
        )
        self.assertEqual(response.status_code, 400)

    def test_public_student_registration_is_disabled(self) -> None:
        registration = self.client.post(
            "/api/auth/register",
            json={
                "username": "self.registered",
                "password": "NewStudentPassword123!",
                "student_number": "2023-0001-14",
                "full_name": "Alex Rivera",
            },
        )
        self.assertEqual(registration.status_code, 403)
        self.assertEqual(registration.get_json()["code"], "registration_disabled")
        self.assertIn("administrator", registration.get_json()["error"])
        with hub.app.app_context():
            account = hub.query_one(
                "SELECT id FROM users WHERE username = %s",
                ("self.registered",),
            )
        self.assertIsNone(account)

    def test_public_registration_cannot_create_privileged_accounts(self) -> None:
        response = self.client.post(
            "/api/auth/register",
            json={
                "username": "self.admin",
                "password": "NewAdminPassword123!",
                "student_number": "2023-0001-14",
                "full_name": "Alex Rivera",
                "role": "admin",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["code"], "registration_disabled")

    def test_student_gets_only_linked_clearance(self) -> None:
        token = self.login()
        response = self.client.get(
            "/api/students/me/clearance",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["overall"], "CLEARED")

    def test_student_cannot_read_office_queue(self) -> None:
        token = self.login()
        response = self.client.get(
            "/api/offices/library/students",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 403)

    def test_staff_reads_assigned_office_queue(self) -> None:
        token = self.login("test.library")
        response = self.client.get(
            "/api/offices/library/students",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["office"]["code"], "library")
        self.assertIn("active", response.get_json()["students"][0])

    def test_each_office_queue_includes_all_active_students_and_status(self) -> None:
        with hub.app.app_context():
            hub.create_user(
                "test.accounting", PASSWORD, "staff", office_name="accounting"
            )
            hub.create_user(
                "test.affairs", PASSWORD, "staff", office_name="student-affairs"
            )
        for office in ("library", "accounting", "student-affairs", "registrar"):
            token = self.login("test." + ("affairs" if office == "student-affairs" else office))
            response = self.client.get(
                "/api/offices/{}/students".format(office),
                headers={"Authorization": "Bearer " + token},
            )
            self.assertEqual(response.status_code, 200)
            students = response.get_json()["students"]
            self.assertEqual(len(students), 2)
            self.assertTrue(all("status" in item and "active" in item for item in students))
            if office == "registrar":
                self.assertEqual(students[0]["year_level"], 3)
                self.assertEqual(students[0]["email"], "alex@example.invalid")
            else:
                self.assertTrue(all("email" not in item for item in students))

    def test_registrar_masterlist_displays_year_level_and_email_columns(self) -> None:
        page = (
            Path(__file__).resolve().parent.parent
            / "modules"
            / "registrar"
            / "registrar.html"
        ).read_text(encoding="utf-8")
        self.assertIn("<th>Year Level</th>", page)
        self.assertIn("<th>Email</th>", page)

    def test_admin_registers_replaces_and_verifies_a_student_card(self) -> None:
        admin_token = self.login("test.admin")
        admin_headers = {"Authorization": "Bearer " + admin_token}
        registered = self.client.post(
            "/api/cards/register",
            json={"card_id": "04-A1-B2", "student_number": "2023-0001-14"},
            headers=admin_headers,
        )
        self.assertEqual(registered.status_code, 201)
        self.assertFalse(registered.get_json()["replaced"])

        library_token = self.login("test.library")
        verified = self.client.post(
            "/api/cards/verify",
            json={"card_id": "04-a1-b2"},
            headers={"Authorization": "Bearer " + library_token},
        )
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(verified.get_json()["matched"])
        self.assertEqual(
            verified.get_json()["student"]["student_number"], "2023-0001-14"
        )
        self.assertEqual(
            [item["office_code"] for item in verified.get_json()["offices"]],
            ["library"],
        )

        replacement = self.client.post(
            "/api/cards/register",
            json={"card_id": "04-C3-D4", "student_number": "2023-0001-14"},
            headers=admin_headers,
        )
        self.assertEqual(replacement.status_code, 200)
        self.assertTrue(replacement.get_json()["replaced"])
        old_card = self.client.post(
            "/api/cards/verify",
            json={"card_id": "04-A1-B2"},
            headers={"Authorization": "Bearer " + library_token},
        )
        self.assertEqual(old_card.status_code, 404)

    def test_admin_card_registration_form_selects_active_students(self) -> None:
        root = Path(__file__).resolve().parent.parent
        page = (root / "modules" / "admin" / "admin.html").read_text(
            encoding="utf-8"
        )
        script = (root / "assets" / "js" / "admin.js").read_text(
            encoding="utf-8"
        )
        self.assertIn('id="card-register-id"', page)
        self.assertIn('<select id="card-register-student"', page)
        self.assertNotIn('id="card-regiaster-id"', page)
        self.assertIn("await loadCardRegistrationStudents()", script)

    def test_card_cannot_be_assigned_to_two_students(self) -> None:
        token = self.login("test.admin")
        headers = {"Authorization": "Bearer " + token}
        first = self.client.post(
            "/api/cards/register",
            json={"card_id": "CARD-ONE", "student_number": "2023-0001-14"},
            headers=headers,
        )
        second = self.client.post(
            "/api/cards/register",
            json={"card_id": "CARD-ONE", "student_number": "2023-0002-14"},
            headers=headers,
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 409)

    def test_card_routes_enforce_roles_and_active_student_requirement(self) -> None:
        staff_token = self.login("test.library")
        staff_headers = {"Authorization": "Bearer " + staff_token}
        forbidden = self.client.post(
            "/api/cards/register",
            json={"card_id": "CARD-ROLE", "student_number": "2023-0001-14"},
            headers=staff_headers,
        )
        self.assertEqual(forbidden.status_code, 403)

        student_token = self.login()
        student_headers = {"Authorization": "Bearer " + student_token}
        forbidden = self.client.post(
            "/api/cards/verify",
            json={"card_id": "CARD-ROLE"},
            headers=student_headers,
        )
        self.assertEqual(forbidden.status_code, 403)

        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            hub.execute("UPDATE students SET active = 0 WHERE id = %s", (student["id"],))
            hub.commit()
        admin_token = self.login("test.admin")
        inactive = self.client.post(
            "/api/cards/register",
            json={"card_id": "CARD-INACTIVE", "student_number": "2023-0001-14"},
            headers={"Authorization": "Bearer " + admin_token},
        )
        self.assertEqual(inactive.status_code, 409)

    def test_card_lookup_returns_only_assigned_office_to_staff(self) -> None:
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0002-14",),
            )
            hub.execute(
                "INSERT INTO student_cards (card_id, student_id) VALUES (%s, %s)",
                ("HELD-CARD", student["id"]),
            )
            hub.commit()
        token = self.login("test.library")
        response = self.client.post(
            "/api/cards/verify",
            json={"card_id": "HELD-CARD"},
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["overall"], "HOLD")
        self.assertEqual(len(response.get_json()["offices"]), 1)
        self.assertEqual(
            response.get_json()["offices"][0]["office_code"], "library"
        )
        registrar_token = self.login("test.registrar")
        registrar_response = self.client.post(
            "/api/cards/verify",
            json={"card_id": "HELD-CARD"},
            headers={"Authorization": "Bearer " + registrar_token},
        )
        self.assertEqual(registrar_response.status_code, 200)
        self.assertEqual(len(registrar_response.get_json()["offices"]), 4)

    def test_staff_cannot_read_another_office(self) -> None:
        token = self.login("test.library")
        response = self.client.get(
            "/api/offices/accounting/students",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 403)

    def test_invalid_office_status_query_is_rejected(self) -> None:
        token = self.login("test.library")
        response = self.client.get(
            "/api/offices/library/students?status=WAITING",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 400)

    def test_staff_signoff_updates_record_and_audit(self) -> None:
        token = self.login("test.library")
        response = self.client.post(
            "/api/clearance/2023-0002-14/library/signoff",
            json={"reason": "Returned all library books"},
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "CLEARED")
        admin_token = self.login("test.admin")
        audit = self.client.get(
            "/api/audit", headers={"Authorization": "Bearer " + admin_token}
        ).get_json()["entries"]
        self.assertTrue(any(item["action"] == "SIGN_OFF" for item in audit))

    def test_staff_signoff_requires_a_reason(self) -> None:
        token = self.login("test.library")
        response = self.client.post(
            "/api/clearance/2023-0002-14/library/signoff",
            json={},
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 400)

    def test_expired_bearer_session_is_rejected(self) -> None:
        token = self.login()
        with hub.app.app_context():
            user = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.student",)
            )
            hub.execute(
                "UPDATE auth_sessions SET expires_at = %s WHERE user_id = %s",
                ("2000-01-01 00:00:00", user["id"]),
            )
            hub.commit()
        response = self.client.get(
            "/api/auth/me", headers={"Authorization": "Bearer " + token}
        )
        self.assertEqual(response.status_code, 401)

    def test_student_affairs_staff_can_record_office_hold(self) -> None:
        with hub.app.app_context():
            hub.create_user(
                "test.affairs", PASSWORD, "staff", office_name="student-affairs"
            )
        token = self.login("test.affairs")
        response = self.client.post(
            "/api/clearance/2023-0001-14/student-affairs/hold",
            json={"reason": "Unreturned equipment."},
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "HOLD")

    def test_hold_summaries_include_pending_office_reviews(self) -> None:
        with hub.app.app_context():
            hub.upsert_student(
                {
                    "student_number": "2023-0003-14",
                    "full_name": "Pending Example",
                    "program": "BSIT",
                    "year_level": 1,
                    "active": 1,
                }
            )
            hub.commit()
            report_path = write_hold_summary()
        with report_path.open("r", encoding="utf-8-sig", newline="") as stream:
            report_rows = [
                row for row in csv.DictReader(stream)
                if row["student_name"] == "Pending Example"
            ]
        self.assertEqual(len(report_rows), 4)
        self.assertTrue(
            all(row["reason"] == "Awaiting office review." for row in report_rows)
        )

        token = self.login("test.admin")
        response = self.client.get(
            "/api/admin/hold-summary",
            headers={"Authorization": "Bearer " + token},
        )
        pending_rows = [
            row for row in response.get_json()["holds"]
            if row["full_name"] == "Pending Example"
        ]
        self.assertEqual(len(pending_rows), 4)
        self.assertTrue(
            all(row["reason"] == "Awaiting office review." for row in pending_rows)
        )

    def test_hold_requires_a_reason(self) -> None:
        token = self.login("test.library")
        response = self.client.post(
            "/api/clearance/2023-0001-14/library/hold",
            json={},
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 400)

    def test_staff_can_place_hold_with_reason(self) -> None:
        token = self.login("test.library")
        response = self.client.post(
            "/api/clearance/2023-0001-14/library/hold",
            json={"reason": "Book is still overdue."},
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "HOLD")

    def test_student_on_hold_can_request_qr_for_lookup(self) -> None:
        token = self.login("held.student")
        response = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + token}
        )
        self.assertEqual(response.status_code, 200)
        slip = response.get_json()
        self.assertEqual(slip["status"], "HOLD")
        self.assertFalse(slip["clearance_ready"])
        self.assertIn("<svg", slip["qr_svg"])

        registrar_token = self.login("test.registrar")
        verified = self.client.post(
            "/api/slips/verify",
            json={"token": slip["signed_token"]},
            headers={"Authorization": "Bearer " + registrar_token},
        )
        self.assertEqual(verified.status_code, 200)
        result = verified.get_json()
        self.assertTrue(result["verified"])
        self.assertFalse(result["clearance_ready"])
        self.assertEqual(result["overall"], "HOLD")
        self.assertIn("HOLD", [office["status"] for office in result["offices"]])

        signoff = self.client.post(
            "/api/clearance/2023-0002-14/registrar/signoff",
            json={
                "reason": "Attempt final sign-off.",
                "token": slip["signed_token"],
            },
            headers={"Authorization": "Bearer " + registrar_token},
        )
        self.assertEqual(signoff.status_code, 409)
        self.assertEqual(signoff.get_json()["code"], "offices_not_cleared")

    def test_cleared_student_can_issue_and_verify_short_code(self) -> None:
        token = self.login()
        slip = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + token}
        ).get_json()
        staff_token = self.login("test.library")
        verified = self.client.post(
            "/api/slips/verify",
            json={"code": slip["public_code"]},
            headers={"Authorization": "Bearer " + staff_token},
        )
        self.assertEqual(verified.status_code, 200)
        result = verified.get_json()
        self.assertTrue(result["verified"])
        self.assertEqual(result["student"]["student_number"], "2023-0001-14")
        self.assertEqual(len(result["offices"]), 1)
        self.assertEqual(result["offices"][0]["office_code"], "library")
        self.assertEqual(result["offices"][0]["reason"], "Verified.")
        self.assertNotIn("progress", result)

        registrar_token = self.login("test.registrar")
        registrar_result = self.client.post(
            "/api/slips/verify",
            json={"token": slip["signed_token"]},
            headers={"Authorization": "Bearer " + registrar_token},
        ).get_json()
        self.assertEqual(len(registrar_result["offices"]), 4)
        self.assertEqual(registrar_result["progress"]["cleared"], 4)

    def test_prerequisite_hold_revokes_existing_slip(self) -> None:
        student_token = self.login()
        slip = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + student_token}
        ).get_json()
        staff_token = self.login("test.library")
        held = self.client.post(
            "/api/clearance/2023-0001-14/library/hold",
            json={"reason": "Book is still overdue."},
            headers={"Authorization": "Bearer " + staff_token},
        )
        self.assertEqual(held.status_code, 200)
        with hub.app.app_context():
            stored_slip = hub.query_one(
                "SELECT revoked_at FROM clearance_slips WHERE public_code = %s",
                (slip["public_code"],),
            )
        self.assertIsNotNone(stored_slip["revoked_at"])
        verified = self.client.post(
            "/api/slips/verify",
            json={"code": slip["public_code"]},
            headers={"Authorization": "Bearer " + staff_token},
        )
        self.assertEqual(verified.status_code, 200)
        self.assertFalse(verified.get_json()["verified"])

    def test_slip_verification_reports_current_holds_without_invalidating_qr(self) -> None:
        student_token = self.login()
        slip = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + student_token}
        ).get_json()
        with hub.app.app_context():
            library = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("library",)
            )
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            hub.execute(
                """UPDATE clearance_records SET status = %s, reason = %s
                   WHERE student_id = %s AND office_id = %s""",
                (
                    "HOLD",
                    "Changed outside the normal sign-off route.",
                    student["id"],
                    library["id"],
                ),
            )
            hub.commit()
        staff_token = self.login("test.library")
        verified = self.client.post(
            "/api/slips/verify",
            json={"code": slip["public_code"]},
            headers={"Authorization": "Bearer " + staff_token},
        )
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(verified.get_json()["verified"])
        self.assertFalse(verified.get_json()["clearance_ready"])
        self.assertEqual(verified.get_json()["overall"], "HOLD")
        with hub.app.app_context():
            stored_slip = hub.query_one(
                "SELECT revoked_at FROM clearance_slips WHERE public_code = %s",
                (slip["public_code"],),
            )
        self.assertIsNone(stored_slip["revoked_at"])

    def test_slip_response_generates_qr_from_signed_token(self) -> None:
        token = self.login()
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>'
        with patch("hub._slip_qr_svg", return_value=svg) as make_qr:
            response = self.client.get(
                "/api/slips/me", headers={"Authorization": "Bearer " + token}
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["qr_svg"], svg)
        make_qr.assert_called_once_with(body["signed_token"])

    def test_student_reuses_the_unexpired_signed_slip(self) -> None:
        token = self.login()
        first = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + token}
        ).get_json()
        second = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + token}
        ).get_json()
        self.assertEqual(second["public_code"], first["public_code"])
        self.assertEqual(second["signed_token"], first["signed_token"])
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            count = hub.query_one(
                "SELECT COUNT(*) AS count FROM clearance_slips WHERE student_id = %s",
                (student["id"],),
            )
        self.assertEqual(count["count"], 1)

    def test_registrar_final_signoff_requires_valid_qr_after_other_offices_clear(self) -> None:
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            registrar = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("registrar",)
            )
            hub.upsert_clearance(
                student["id"],
                registrar["id"],
                "HOLD",
                "Awaiting final sign-off.",
                "test",
                None,
            )
            hub.commit()

        registrar_headers = {
            "Authorization": "Bearer " + self.login("test.registrar")
        }
        missing = self.client.post(
            "/api/clearance/2023-0001-14/registrar/signoff",
            json={"reason": "Final review completed."},
            headers=registrar_headers,
        )
        self.assertEqual(missing.status_code, 409)
        self.assertEqual(missing.get_json()["code"], "registrar_slip_required")

        student_slip = self.client.get(
            "/api/slips/me",
            headers={"Authorization": "Bearer " + self.login()},
        ).get_json()
        signed = self.client.post(
            "/api/clearance/2023-0001-14/registrar/signoff",
            json={
                "reason": "Final review completed.",
                "code": student_slip["public_code"],
            },
            headers=registrar_headers,
        )
        self.assertEqual(signed.status_code, 200)
        self.assertEqual(signed.get_json()["status"], "CLEARED")

    def test_prerequisite_hold_also_holds_registrar_until_manual_signoff(self) -> None:
        library_headers = {
            "Authorization": "Bearer " + self.login("test.library")
        }
        registrar_headers = {
            "Authorization": "Bearer " + self.login("test.registrar")
        }
        held = self.client.post(
            "/api/clearance/2023-0001-14/library/hold",
            json={"reason": "Book not returned."},
            headers=library_headers,
        )
        self.assertEqual(held.status_code, 200)

        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            registrar = hub.query_one(
                "SELECT id, status FROM clearance_records "
                "WHERE student_id = %s AND office_id = "
                "(SELECT id FROM offices WHERE code = %s)",
                (student["id"], "registrar"),
            )
        self.assertEqual(registrar["status"], "HOLD")

        status = self.client.get(
            "/api/students/me/clearance",
            headers={"Authorization": "Bearer " + self.login()},
        )
        self.assertEqual(status.status_code, 200)
        registrar_status = next(
            office for office in status.get_json()["offices"]
            if office["office_code"] == "registrar"
        )
        self.assertEqual(registrar_status["status"], "HOLD")

        resolved = self.client.post(
            "/api/clearance/2023-0001-14/library/signoff",
            json={"reason": "Book returned."},
            headers=library_headers,
        )
        self.assertEqual(resolved.status_code, 200)
        with hub.app.app_context():
            registrar = hub.query_one(
                "SELECT status FROM clearance_records "
                "WHERE student_id = %s AND office_id = "
                "(SELECT id FROM offices WHERE code = %s)",
                (student["id"], "registrar"),
            )
        self.assertEqual(registrar["status"], "HOLD")

        queue = self.client.get(
            "/api/offices/registrar/students?status=HOLD",
            headers=registrar_headers,
        )
        self.assertEqual(queue.status_code, 200)
        self.assertEqual(
            [row["student_number"] for row in queue.get_json()["students"]],
            ["2023-0001-14", "2023-0002-14"],
        )

    def test_registrar_queue_shows_hold_when_a_prerequisite_record_is_missing(self) -> None:
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            library = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("library",)
            )
            hub.execute(
                "DELETE FROM clearance_records WHERE student_id = %s AND office_id = %s",
                (student["id"], library["id"]),
            )
            hub.commit()

        queue = self.client.get(
            "/api/offices/registrar/students?status=HOLD",
            headers={"Authorization": "Bearer " + self.login("test.registrar")},
        )
        self.assertEqual(queue.status_code, 200)
        first_student = next(
            row for row in queue.get_json()["students"]
            if row["student_number"] == "2023-0001-14"
        )
        self.assertEqual(first_student["status"], "HOLD")

    def test_registrar_rechecks_all_three_offices_at_signoff(self) -> None:
        student_slip = self.client.get(
            "/api/slips/me",
            headers={"Authorization": "Bearer " + self.login()},
        ).get_json()
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            library = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("library",)
            )
            hub.upsert_clearance(
                student["id"], library["id"], "HOLD", "Book not returned.", "test", None
            )
            hub.commit()
        response = self.client.post(
            "/api/clearance/2023-0001-14/registrar/signoff",
            json={
                "reason": "Final review completed.",
                "code": student_slip["public_code"],
            },
            headers={"Authorization": "Bearer " + self.login("test.registrar")},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["code"], "offices_not_cleared")

    def test_slip_qr_renderer_returns_valid_svg(self) -> None:
        svg = hub._slip_qr_svg("signed-clearance-token")
        root = ElementTree.fromstring(svg)
        self.assertEqual(root.tag.rsplit("}", 1)[-1], "svg")
        self.assertTrue(any(
            element.tag.rsplit("}", 1)[-1] == "path" for element in root.iter()
        ))

    def test_slip_qr_renderer_encodes_the_signed_token(self) -> None:
        import qrcode

        signed_token = "eyJzdHVkZW50X2lkIjoxfQ.signature"
        encoded_values = []
        original_add_data = qrcode.QRCode.add_data

        def capture_data(instance, data, *args, **kwargs):
            encoded_values.append(data)
            return original_add_data(instance, data, *args, **kwargs)

        with patch.object(qrcode.QRCode, "add_data", capture_data):
            hub._slip_qr_svg(signed_token)

        self.assertEqual(encoded_values, [signed_token])

    def test_changed_slip_token_fails_signature(self) -> None:
        student_token = self.login()
        slip = self.client.get(
            "/api/slips/me",
            headers={"Authorization": "Bearer " + student_token},
        ).get_json()
        staff_token = self.login("test.library")
        tampered = slip["signed_token"][:-1] + ("0" if slip["signed_token"][-1] != "0" else "1")
        response = self.client.post(
            "/api/slips/verify",
            json={"token": tampered},
            headers={"Authorization": "Bearer " + staff_token},
        )
        self.assertFalse(response.get_json()["verified"])

    def test_expired_slip_is_not_verified(self) -> None:
        student_token = self.login()
        slip = self.client.get(
            "/api/slips/me", headers={"Authorization": "Bearer " + student_token}
        ).get_json()
        with hub.app.app_context():
            hub.execute(
                "UPDATE clearance_slips SET expires_at = %s WHERE public_code = %s",
                ("2000-01-01 00:00:00", slip["public_code"]),
            )
            hub.commit()
        staff_token = self.login("test.library")
        response = self.client.post(
            "/api/slips/verify",
            json={"code": slip["public_code"]},
            headers={"Authorization": "Bearer " + staff_token},
        )
        self.assertFalse(response.get_json()["verified"])

    def test_public_json_report_masks_student_numbers(self) -> None:
        token = self.login("test.admin")
        response = self.client.get(
            "/api/reports/clearance?format=json",
            headers={"Authorization": "Bearer " + token},
        )
        report = response.get_json()["students"]
        self.assertEqual(response.status_code, 200)
        self.assertIn("****", report[0]["student_id"])
        self.assertNotIn("2023-0001-14", json.dumps(report))

    def test_report_supports_csv_and_xml(self) -> None:
        token = self.login("test.admin")
        headers = {"Authorization": "Bearer " + token}
        csv_response = self.client.get("/api/reports/clearance?format=csv", headers=headers)
        xml_response = self.client.get("/api/reports/clearance?format=xml", headers=headers)
        self.assertTrue(csv_response.mimetype == "text/csv")
        self.assertTrue(xml_response.mimetype == "application/xml")

    def test_registrar_staff_can_download_report(self) -> None:
        token = self.login("test.registrar")
        response = self.client.get(
            "/api/reports/clearance?format=csv",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)

    def test_other_office_staff_cannot_download_report(self) -> None:
        token = self.login("test.library")
        response = self.client.get(
            "/api/reports/clearance?format=json",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 403)

    def test_hold_summary_is_limited_to_own_office_for_staff(self) -> None:
        staff = self.client.get(
            "/api/admin/hold-summary",
            headers={"Authorization": "Bearer " + self.login("test.library")},
        )
        admin = self.client.get(
            "/api/admin/hold-summary",
            headers={"Authorization": "Bearer " + self.login("test.admin")},
        )
        self.assertEqual(staff.status_code, 200)
        self.assertTrue(all(row["office_code"] == "library" for row in staff.get_json()["holds"]))
        self.assertEqual(admin.status_code, 200)

    def test_automation_status_is_admin_only_and_reports_files(self) -> None:
        denied = self.client.get(
            "/api/admin/automation",
            headers={"Authorization": "Bearer " + self.login("test.library")},
        )
        self.assertEqual(denied.status_code, 403)
        allowed = self.client.get(
            "/api/admin/automation",
            headers={"Authorization": "Bearer " + self.login("test.admin")},
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertIn("hold_summary", allowed.get_json())

    def test_student_cannot_read_hold_summary(self) -> None:
        response = self.client.get(
            "/api/admin/hold-summary",
            headers={"Authorization": "Bearer " + self.login("test.student")},
        )
        self.assertEqual(response.status_code, 403)

    def test_report_rejects_unsupported_format(self) -> None:
        token = self.login("test.admin")
        response = self.client.get(
            "/api/reports/clearance?format=pdf",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 400)

    def test_admin_only_audit_route_rejects_staff(self) -> None:
        token = self.login("test.library")
        response = self.client.get(
            "/api/audit", headers={"Authorization": "Bearer " + token}
        )
        self.assertEqual(response.status_code, 403)

    def test_staff_history_shows_own_office_transactions(self) -> None:
        library_token = self.login("test.library")
        self.client.post(
            "/api/clearance/2023-0002-14/library/signoff",
            json={"reason": "Returned all library books"},
            headers={"Authorization": "Bearer " + library_token},
        )
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s", ("2023-0002-14",)
            )
            accounting = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("accounting",)
            )
            hub.execute(
                """INSERT INTO audit_logs (action, student_id, office_id, reason)
                   VALUES (%s, %s, %s, %s)""",
                ("HOLD", student["id"], accounting["id"], "Unpaid tuition"),
            )
            hub.commit()
        history = self.client.get(
            "/api/history", headers={"Authorization": "Bearer " + library_token}
        )
        self.assertEqual(history.status_code, 200)
        entries = history.get_json()["entries"]
        self.assertTrue(any(item["action"] == "SIGN_OFF" for item in entries))
        self.assertFalse(
            any(
                item["action"] == "HOLD" and "tuition" in (item.get("reason") or "").lower()
                for item in entries
            )
        )

    def test_student_history_shows_own_clearance_events(self) -> None:
        library_token = self.login("test.library")
        self.client.post(
            "/api/clearance/2023-0001-14/library/hold",
            json={"reason": "Unreturned book"},
            headers={"Authorization": "Bearer " + library_token},
        )
        student_token = self.login("test.student")
        history = self.client.get(
            "/api/history", headers={"Authorization": "Bearer " + student_token}
        )
        self.assertEqual(history.status_code, 200)
        entries = history.get_json()["entries"]
        self.assertTrue(any(item["action"] == "HOLD" for item in entries))
        self.assertTrue(all(item.get("student_number") for item in entries if item["action"] in {"SIGN_OFF", "HOLD", "SLIP_ISSUED", "SLIP_VERIFIED"}))

    def test_history_rejects_admin(self) -> None:
        token = self.login("test.admin")
        response = self.client.get(
            "/api/history", headers={"Authorization": "Bearer " + token}
        )
        self.assertEqual(response.status_code, 403)

    def test_audit_details_exclude_sensitive_fields(self) -> None:
        token = self.login("test.admin")
        with hub.app.app_context():
            hub.execute(
                "INSERT INTO audit_logs (action, details_json) VALUES (%s, %s)",
                (
                    "IMPORT",
                    json.dumps(
                        {
                            "source": "test",
                            "password": "do-not-return",
                            "slip_code": "ECH-SECRET",
                            "token_hash": "do-not-return",
                        }
                    ),
                ),
            )
            hub.commit()
        response = self.client.get(
            "/api/audit", headers={"Authorization": "Bearer " + token}
        )
        entry = next(
            item for item in response.get_json()["entries"]
            if item["action"] == "IMPORT"
        )
        self.assertEqual(entry["details"], {"source": "test"})

    def test_admin_can_list_users_without_password_hashes(self) -> None:
        token = self.login("test.admin")
        response = self.client.get(
            "/api/admin/users", headers={"Authorization": "Bearer " + token}
        )
        self.assertEqual(response.status_code, 200)
        users = response.get_json()["users"]
        student = next(item for item in users if item["username"] == "test.student")
        self.assertEqual(student["full_name"], "Alex Rivera")
        self.assertNotIn("password_hash", student)
        self.assertTrue(response.get_json()["offices"])
        self.assertEqual(len(response.get_json()["students"]), 2)

    def test_cors_preflight_allows_admin_user_updates(self) -> None:
        response = self.client.options(
            "/api/admin/users/2",
            headers={
                "Origin": "http://localhost",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["Access-Control-Allow-Origin"], "http://localhost"
        )
        self.assertIn("PUT", response.headers["Access-Control-Allow-Methods"])

    def test_cors_preflight_allows_local_hub_origins_with_port(self) -> None:
        for origin in ("http://localhost:8000", "http://127.0.0.1:8000"):
            with self.subTest(origin=origin):
                response = self.client.options(
                    "/api/auth/login",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "content-type",
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.headers["Access-Control-Allow-Origin"], origin
                )

    def test_staff_cannot_list_or_update_users(self) -> None:
        token = self.login("test.library")
        headers = {"Authorization": "Bearer " + token}
        listing = self.client.get("/api/admin/users", headers=headers)
        update = self.client.put(
            "/api/admin/users/1",
            json={"username": "test.user", "active": True},
            headers=headers,
        )
        create = self.client.post(
            "/api/admin/users",
            json={
                "username": "new.staff@example.test",
                "password": "NewStaffPassword123!",
                "role": "staff",
                "office_code": "library",
            },
            headers=headers,
        )
        password_reset = self.client.post(
            "/api/admin/users/1/password",
            json={"password": "NewAdminPassword123!"},
            headers=headers,
        )
        self.assertEqual(listing.status_code, 403)
        self.assertEqual(update.status_code, 403)
        self.assertEqual(create.status_code, 403)
        self.assertEqual(password_reset.status_code, 403)

    def test_admin_can_create_staff_with_email_login_and_assignment(self) -> None:
        token = self.login("test.admin")
        response = self.client.post(
            "/api/admin/users",
            json={
                "username": "new.library@example.test",
                "password": "NewLibraryPassword123!",
                "role": "staff",
                "office_code": "library",
            },
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 201)
        login = self.client.post(
            "/api/auth/login",
            json={
                "username": "new.library@example.test",
                "password": "NewLibraryPassword123!",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.get_json()["user"]["office_code"], "library")
        audit_token = self.login("test.admin")
        audit = self.client.get(
            "/api/audit", headers={"Authorization": "Bearer " + audit_token}
        ).get_json()["entries"]
        created = next(item for item in audit if item["action"] == "USER_CREATED")
        self.assertEqual(created["details"]["username"], "new.library@example.test")
        self.assertNotIn("password", created["details"])
        with hub.app.app_context():
            action = hub.query_one(
                "SELECT action FROM audit_logs WHERE action = %s",
                ("USER_CREATED",),
            )
        self.assertEqual(action["action"], "USER_CREATED")

    def test_admin_can_create_admin_account(self) -> None:
        token = self.login("test.admin")
        response = self.client.post(
            "/api/admin/users",
            json={
                "username": "second.admin@example.test",
                "password": "NewAdminPassword123!",
                "role": "admin",
            },
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 201)
        login = self.client.post(
            "/api/auth/login",
            json={
                "username": "second.admin@example.test",
                "password": "NewAdminPassword123!",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.get_json()["user"]["role"], "admin")

    def test_admin_can_create_student_only_for_existing_active_record(self) -> None:
        token = self.login("test.admin")
        with hub.app.app_context():
            hub.upsert_student(
                {
                    "student_number": "2023-0003-14",
                    "full_name": "Taylor Cruz",
                    "program": "BSIT",
                    "year_level": 1,
                    "active": 1,
                }
            )
            hub.commit()
        response = self.client.post(
            "/api/admin/users",
            json={
                "username": "taylor.student@example.test",
                "password": "NewStudentPassword123!",
                "role": "student",
                "student_number": "2023-0003-14",
            },
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 201)
        login = self.client.post(
            "/api/auth/login",
            json={
                "username": "taylor.student@example.test",
                "password": "NewStudentPassword123!",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.get_json()["user"]["role"], "student")

    def test_admin_create_rejects_missing_office_and_short_password(self) -> None:
        token = self.login("test.admin")
        headers = {"Authorization": "Bearer " + token}
        missing_office = self.client.post(
            "/api/admin/users",
            json={
                "username": "unassigned.staff",
                "password": "NewStaffPassword123!",
                "role": "staff",
            },
            headers=headers,
        )
        short_password = self.client.post(
            "/api/admin/users",
            json={
                "username": "short.password",
                "password": "short",
                "role": "admin",
            },
            headers=headers,
        )
        self.assertEqual(missing_office.status_code, 400)
        self.assertEqual(short_password.status_code, 400)

    def test_admin_can_reset_password_and_revoke_existing_sessions(self) -> None:
        admin_token = self.login("test.admin")
        target_token = self.login("test.library")
        with hub.app.app_context():
            target = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.library",)
            )
        response = self.client.post(
            "/api/admin/users/{}/password".format(target["id"]),
            json={"password": "ResetStaffPassword123!"},
            headers={"Authorization": "Bearer " + admin_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get(
                "/api/auth/me",
                headers={"Authorization": "Bearer " + target_token},
            ).status_code,
            401,
        )
        old_login = self.client.post(
            "/api/auth/login",
            json={"username": "test.library", "password": PASSWORD},
        )
        new_login = self.client.post(
            "/api/auth/login",
            json={
                "username": "test.library",
                "password": "ResetStaffPassword123!",
            },
        )
        self.assertEqual(old_login.status_code, 401)
        self.assertEqual(new_login.status_code, 200)
        with hub.app.app_context():
            audit = hub.query_one(
                "SELECT details_json FROM audit_logs WHERE action = %s",
                ("PASSWORD_RESET",),
            )
        self.assertNotIn("ResetStaffPassword123!", audit["details_json"])

    def test_admin_can_change_role_assignment_and_revoke_old_session(self) -> None:
        admin_token = self.login("test.admin")
        student_token = self.login("test.student")
        with hub.app.app_context():
            account = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.student",)
            )
        response = self.client.put(
            "/api/admin/users/{}".format(account["id"]),
            json={
                "username": "alex.staff@example.test",
                "role": "staff",
                "office_code": "accounting",
                "active": True,
            },
            headers={"Authorization": "Bearer " + admin_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get(
                "/api/auth/me",
                headers={"Authorization": "Bearer " + student_token},
            ).status_code,
            401,
        )
        login = self.client.post(
            "/api/auth/login",
            json={"username": "alex.staff@example.test", "password": PASSWORD},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.get_json()["user"]["role"], "staff")
        self.assertEqual(login.get_json()["user"]["office_code"], "accounting")

    def test_admin_can_repair_account_with_unassigned_legacy_role(self) -> None:
        admin_token = self.login("test.admin")
        with hub.app.app_context():
            library = hub.query_one(
                "SELECT id FROM offices WHERE code = %s", ("library",)
            )
            hub.execute(
                """INSERT INTO users (username, password_hash, role, office_id)
                   VALUES (%s, %s, %s, %s)""",
                (
                    "legacy.staff",
                    TEST_PASSWORD_HASH,
                    "",
                    library["id"],
                ),
            )
            hub.commit()
            account = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("legacy.staff",)
            )
        response = self.client.put(
            "/api/admin/users/{}".format(account["id"]),
            json={
                "username": "legacy.staff@example.test",
                "role": "staff",
                "office_code": "library",
                "active": True,
            },
            headers={"Authorization": "Bearer " + admin_token},
        )
        self.assertEqual(response.status_code, 200)
        login = self.client.post(
            "/api/auth/login",
            json={
                "username": "legacy.staff@example.test",
                "password": PASSWORD,
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.get_json()["user"]["office_code"], "library")

    def test_admin_cannot_demote_own_account(self) -> None:
        token = self.login("test.admin")
        with hub.app.app_context():
            admin = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.admin",)
            )
        response = self.client.put(
            "/api/admin/users/{}".format(admin["id"]),
            json={
                "username": "test.admin",
                "role": "staff",
                "office_code": "library",
                "active": True,
            },
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 400)

    def test_admin_can_update_student_profile_and_account(self) -> None:
        token = self.login("test.admin")
        headers = {"Authorization": "Bearer " + token}
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM students WHERE student_number = %s",
                ("2023-0001-14",),
            )
            account = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.student",)
            )
        response = self.client.put(
            "/api/admin/users/" + str(account["id"]),
            json={
                "username": "alex.rivera",
                "active": False,
                "full_name": "Alex Rivera Updated",
                "email": "alex.updated@example.invalid",
            },
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        with hub.app.app_context():
            saved_user = hub.query_one(
                "SELECT username, active FROM users WHERE id = %s",
                (account["id"],),
            )
            saved_student = hub.query_one(
                "SELECT full_name, email FROM students WHERE id = %s",
                (student["id"],),
            )
        self.assertEqual(saved_user, {"username": "alex.rivera", "active": 0})
        self.assertEqual(
            saved_student,
            {
                "full_name": "Alex Rivera Updated",
                "email": "alex.updated@example.invalid",
            },
        )

    def test_admin_can_change_staff_office(self) -> None:
        token = self.login("test.admin")
        with hub.app.app_context():
            account = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.library",)
            )
        response = self.client.put(
            "/api/admin/users/" + str(account["id"]),
            json={
                "username": "test.library",
                "active": True,
                "office_code": "accounting",
            },
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        with hub.app.app_context():
            saved = hub.query_one(
                """SELECT o.code AS office_code FROM users AS u
                   JOIN offices AS o ON o.id = u.office_id WHERE u.id = %s""",
                (account["id"],),
            )
        self.assertEqual(saved["office_code"], "accounting")

    def test_admin_user_update_rejects_duplicate_username_and_self_deactivation(self) -> None:
        token = self.login("test.admin")
        headers = {"Authorization": "Bearer " + token}
        with hub.app.app_context():
            student = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.student",)
            )
            admin = hub.query_one(
                "SELECT id FROM users WHERE username = %s", ("test.admin",)
            )
        duplicate = self.client.put(
            "/api/admin/users/" + str(student["id"]),
            json={
                "username": "test.admin",
                "active": True,
                "full_name": "Alex Rivera",
                "email": "alex@example.invalid",
            },
            headers=headers,
        )
        self_deactivation = self.client.put(
            "/api/admin/users/" + str(admin["id"]),
            json={"username": "test.admin", "active": False},
            headers=headers,
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self_deactivation.status_code, 400)

    def test_logout_invalidates_token(self) -> None:
        token = self.login()
        headers = {"Authorization": "Bearer " + token}
        self.assertEqual(self.client.post("/api/auth/logout", json={}, headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)


if __name__ == "__main__":
    unittest.main()
