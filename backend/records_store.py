import json
import os
import sqlite3
import uuid
from datetime import datetime, date, timedelta
from typing import Dict, Any, List, Optional
import qrcode
import io

DB_PATH = os.environ.get("DB_PATH") or os.path.join(os.path.dirname(__file__), "data", "medisync.db")

DEFAULT_HOSPITALS = [
    {
        "id": "hosp_1",
        "name": "MediSync Metro Health City",
        "address": "100 Healthcare Boulevard, Metro District",
        "phone": "+1 (800) 555-0100",
        "email": "records@metrohealthcity.org",
        "departments": [
            "Comprehensive Diagnostics & Laboratory",
            "Cardiovascular Institute",
            "Endocrine & Metabolic Clinic",
            "Pulmonary & Respiratory Care",
            "Internal Medicine & Acute Care"
        ],
        "doctor_ids": ["doc_1", "doc_2", "doc_3", "doc_4"],
        "rating": 4.9,
        "is_verified": True
    },
    {
        "id": "hosp_2",
        "name": "Apex University Medical Center",
        "address": "450 Academic Way, University Hills",
        "phone": "+1 (888) 555-0250",
        "email": "clinical@apexmed.edu",
        "departments": [
            "Advanced Clinical Pathology",
            "Cardiology Sciences",
            "Family & Preventive Medicine"
        ],
        "doctor_ids": ["doc_1", "doc_3"],
        "rating": 4.8,
        "is_verified": True
    }
]


DEFAULT_DOCTORS = [
    {
        "id": "doc_1",
        "name": "Dr. Sarah Jenkins",
        "specialty": "Cardiology",
        "subspecialty": "Interventional Cardiology",
        "doctor_type": "specialist",
        "qualification": "MD, FACC",
        "experience_years": 12,
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "available_time": "09:00 AM - 04:00 PM",
        "off_dates": [],
        "avatar": "👩‍⚕️",
        "email": "sjenkins@metrohealthcity.org",
        "consultation_fee_inr": 500,
        "is_verified": False
    },
    {
        "id": "doc_2",
        "name": "Dr. Rajiv Mehta",
        "specialty": "Endocrinology & Diabetology",
        "subspecialty": "Diabetes and Thyroid Disorders",
        "doctor_type": "specialist",
        "qualification": "MD, DM (Endo)",
        "experience_years": 10,
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Mon", "Wed", "Fri", "Sat"],
        "available_time": "10:00 AM - 05:00 PM",
        "off_dates": [],
        "avatar": "👨‍⚕️",
        "email": "rmehta@metrohealthcity.org",
        "consultation_fee_inr": 500,
        "is_verified": False
    },
    {
        "id": "doc_3",
        "name": "Dr. Elena Rostova",
        "specialty": "General Internal Medicine",
        "subspecialty": "Primary Care and Adult Medicine",
        "doctor_type": "general",
        "qualification": "MBBS, MD",
        "experience_years": 8,
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
        "available_time": "08:30 AM - 03:30 PM",
        "off_dates": [],
        "avatar": "👩‍⚕️",
        "email": "erostova@metrohealthcity.org",
        "consultation_fee_inr": 400,
        "is_verified": False
    },
    {
        "id": "doc_4",
        "name": "Dr. Marcus Chen",
        "specialty": "Pulmonology & Respiratory Care",
        "subspecialty": "Asthma and COPD",
        "doctor_type": "specialist",
        "qualification": "MD, FCCP",
        "experience_years": 11,
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Tue", "Thu", "Sat"],
        "available_time": "11:00 AM - 06:00 PM",
        "off_dates": [],
        "avatar": "👨‍⚕️",
        "email": "mchen@metrohealthcity.org",
        "consultation_fee_inr": 500,
        "is_verified": False
    }
]

DEFAULT_USERS = [
    {
        "uid": "usr_patient_1",
        "email": "patient@medisync.health",
        "password": "patient123",
        "name": "Sarah Connor",
        "role": "patient",
        "mrn": "MRN-78219",
        "phone": "+1 (555) 019-2834"
    },
    {
        "uid": "usr_doctor_1",
        "email": "doctor@medisync.health",
        "password": "doctor123",
        "name": "Dr. Sarah Jenkins",
        "role": "doctor",
        "doctor_id": "doc_1",
        "specialty": "Cardiology",
        "phone": "+1 (555) 014-8892"
    },
    {
        "uid": "usr_admin_1",
        "email": "admin@hospital.health",
        "password": "admin123",
        "name": "Metro Health Administrator",
        "role": "hospital_admin",
        "hospital_id": "hosp_1",
        "phone": "+1 (800) 555-0100"
    }
]


class RecordsStore:
    """SQLite-backed relational store for MediSync users, doctors, hospitals, reports, pairings, and appointments."""

    def __init__(self):
        self._ensure_db()

    def _connect(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_db(self):
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    uid TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password TEXT NOT NULL,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    phone TEXT DEFAULT '',
                    mrn TEXT,
                    doctor_id TEXT,
                    hospital_id TEXT,
                    specialty TEXT,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS hospitals (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    address TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    departments_json TEXT DEFAULT '[]',
                    doctor_ids_json TEXT DEFAULT '[]',
                    rating REAL DEFAULT 4.8,
                    is_verified INTEGER DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS doctors (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    specialty TEXT NOT NULL,
                    qualification TEXT DEFAULT '',
                    hospital TEXT DEFAULT '',
                    hospital_id TEXT DEFAULT '',
                    available_days_json TEXT DEFAULT '[]',
                    available_time TEXT DEFAULT '',
                    off_dates_json TEXT DEFAULT '[]',
                    avatar TEXT DEFAULT '',
                    email TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    token TEXT UNIQUE NOT NULL,
                    patient_name TEXT NOT NULL,
                    filename TEXT DEFAULT '',
                    file_path TEXT DEFAULT '',
                    report_type TEXT DEFAULT 'Laboratory Pathology',
                    source TEXT DEFAULT 'Uploaded by Patient',
                    report_notes TEXT,
                    extracted_raw_text TEXT DEFAULT '',
                    analysis_json TEXT DEFAULT '{}',
                    doctor_notes_json TEXT DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pairings (
                    id TEXT PRIMARY KEY,
                    patient_name TEXT NOT NULL,
                    patient_uid TEXT,
                    doctor_id TEXT NOT NULL,
                    doctor_name TEXT NOT NULL,
                    specialty TEXT DEFAULT '',
                    hospital TEXT DEFAULT '',
                    status TEXT DEFAULT 'Active',
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS hospital_pairings (
                    id TEXT PRIMARY KEY,
                    patient_name TEXT NOT NULL,
                    hospital_id TEXT NOT NULL,
                    hospital_name TEXT NOT NULL,
                    mrn TEXT NOT NULL,
                    status TEXT DEFAULT 'Active',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS appointments (
                    id TEXT PRIMARY KEY,
                    patient_name TEXT NOT NULL,
                    patient_phone TEXT DEFAULT '',
                    patient_uid TEXT,
                    doctor_id TEXT NOT NULL,
                    doctor_name TEXT DEFAULT '',
                    doctor_specialty TEXT DEFAULT '',
                    hospital TEXT DEFAULT '',
                    date TEXT NOT NULL,
                    time TEXT NOT NULL,
                    reason TEXT DEFAULT '',
                    report_token TEXT,
                    status TEXT DEFAULT 'Confirmed',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS doctor_blocked_slots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doctor_id TEXT NOT NULL,
                    date TEXT NOT NULL,
                    time TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(doctor_id, date, time),
                    FOREIGN KEY(doctor_id) REFERENCES doctors(id)
                );
                """
            )

            pairing_columns = {row[1] for row in conn.execute("PRAGMA table_info(pairings)").fetchall()}
            if "patient_uid" not in pairing_columns:
                conn.execute("ALTER TABLE pairings ADD COLUMN patient_uid TEXT")
            conn.execute("""UPDATE pairings SET patient_uid = (
                SELECT uid FROM users WHERE LOWER(users.name) = LOWER(pairings.patient_name) AND users.role = 'patient' LIMIT 1
            ) WHERE patient_uid IS NULL""")

            # Additive migration for linking existing and future appointments to patient accounts.
            appointment_columns = {row[1] for row in conn.execute("PRAGMA table_info(appointments)").fetchall()}
            if "patient_uid" not in appointment_columns:
                conn.execute("ALTER TABLE appointments ADD COLUMN patient_uid TEXT")
            conn.execute("""UPDATE appointments SET patient_uid = (
                SELECT uid FROM users WHERE LOWER(users.name) = LOWER(appointments.patient_name) AND users.role = 'patient' LIMIT 1
            ) WHERE patient_uid IS NULL""")

            # Prevent concurrent active bookings for the same doctor/date/time.
            # Existing duplicate records are preserved; index is created only when safe.
            duplicate_slots = conn.execute("""SELECT 1 FROM appointments
                WHERE LOWER(status) NOT IN ('cancelled', 'canceled', 'rejected')
                GROUP BY doctor_id, date, time HAVING COUNT(*) > 1 LIMIT 1""").fetchone()
            if not duplicate_slots:
                conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_active_doctor_appointment_slot
                    ON appointments(doctor_id, date, time)
                    WHERE LOWER(status) NOT IN ('cancelled', 'canceled', 'rejected')""")

            # Seed defaults only if tables are empty
            if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                for u in DEFAULT_USERS:
                    conn.execute(
                        """
                        INSERT INTO users (uid, email, password, name, role, phone, mrn, doctor_id, hospital_id, specialty, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            u["uid"], u["email"].lower(), u["password"], u["name"], u["role"],
                            u.get("phone", ""), u.get("mrn"), u.get("doctor_id"),
                            u.get("hospital_id"), u.get("specialty"), datetime.now().isoformat()
                        )
                    )

            if conn.execute("SELECT COUNT(*) FROM hospitals").fetchone()[0] == 0:
                for h in DEFAULT_HOSPITALS:
                    conn.execute(
                        """
                        INSERT INTO hospitals (id, name, address, phone, email, departments_json, doctor_ids_json, rating, is_verified)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            h["id"], h["name"], h["address"], h["phone"], h["email"],
                            json.dumps(h["departments"]), json.dumps(h["doctor_ids"]),
                            h["rating"], 1 if h.get("is_verified", True) else 0
                        )
                    )

            if conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 0:
                for d in DEFAULT_DOCTORS:
                    conn.execute(
                        """
                        INSERT INTO doctors (id, name, specialty, qualification, hospital, hospital_id, available_days_json, available_time, off_dates_json, avatar, email)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            d["id"], d["name"], d["specialty"], d["qualification"],
                            d["hospital"], d["hospital_id"], json.dumps(d["available_days"]),
                            d["available_time"], json.dumps(d.get("off_dates", [])),
                            d.get("avatar", ""), d.get("email", "")
                        )
                    )

            if conn.execute("SELECT COUNT(*) FROM pairings").fetchone()[0] == 0:
                conn.execute(
                    """
                    INSERT INTO pairings (id, patient_name, doctor_id, doctor_name, specialty, hospital, status, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "pair_init_1", "Sarah Connor", "doc_1", "Dr. Sarah Jenkins",
                        "Cardiology", "MediSync Metro Health City", "Active",
                        "Primary care pairing", datetime.now().isoformat()
                    )
                )

            if conn.execute("SELECT COUNT(*) FROM hospital_pairings").fetchone()[0] == 0:
                conn.execute(
                    """
                    INSERT INTO hospital_pairings (id, patient_name, hospital_id, hospital_name, mrn, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "hosp_pair_1", "Sarah Connor", "hosp_1",
                        "MediSync Metro Health City", "MRN-78219", "Active",
                        datetime.now().isoformat()
                    )
                )

    @staticmethod
    def _row_to_user(row: sqlite3.Row, include_password: bool = False) -> Dict[str, Any]:
        u = dict(row)
        if not include_password:
            u.pop("password", None)
        return u

    @staticmethod
    def _row_to_hospital(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "address": row["address"],
            "phone": row["phone"],
            "email": row["email"],
            "departments": json.loads(row["departments_json"] or "[]"),
            "doctor_ids": json.loads(row["doctor_ids_json"] or "[]"),
            "rating": row["rating"],
            "is_verified": bool(row["is_verified"]),
        }

    @staticmethod
    def _row_to_doctor(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "specialty": row["specialty"],
            "qualification": row["qualification"],
            "hospital": row["hospital"],
            "hospital_id": row["hospital_id"],
            "available_days": json.loads(row["available_days_json"] or "[]"),
            "available_time": row["available_time"],
            "off_dates": json.loads(row["off_dates_json"] or "[]"),
            "avatar": row["avatar"],
            "email": row["email"],
        }

    @staticmethod
    def _row_to_report(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "token": row["token"],
            "patient_name": row["patient_name"],
            "filename": row["filename"],
            "file_path": row["file_path"],
            "report_type": row["report_type"],
            "source": row["source"],
            "report_notes": row["report_notes"],
            "extracted_raw_text": row["extracted_raw_text"],
            "analysis": json.loads(row["analysis_json"] or "{}"),
            "doctor_notes": json.loads(row["doctor_notes_json"] or "[]"),
            "created_at": row["created_at"],
        }

    # ------------------ Auth & User Operations ------------------

    def get_user_by_uid(self, uid: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
            return self._row_to_user(row) if row else None

    def get_appointment_by_id(self, appt_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
            return dict(row) if row else None

    def authenticate_user(self, email: str, password: str, role: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            if role:
                row = conn.execute(
                    "SELECT * FROM users WHERE LOWER(email) = ? AND password = ? AND role = ?",
                    (email.strip().lower(), password.strip(), role)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM users WHERE LOWER(email) = ? AND password = ?",
                    (email.strip().lower(), password.strip())
                ).fetchone()
            return self._row_to_user(row) if row else None

    def register_user(self, user_data: Dict[str, Any]) -> Dict[str, Any]:
        email = user_data.get("email", "").strip().lower()
        if not email:
            raise ValueError("Email is required")

        with self._connect() as conn:
            existing = conn.execute("SELECT uid FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
            if existing:
                raise ValueError("User with this email already exists")

            uid = f"usr_{uuid.uuid4().hex[:8]}"
            created_at = datetime.now().isoformat()
            role = user_data.get("role", "patient")
            mrn = user_data.get("mrn")
            if role == "patient" and not mrn:
                mrn = f"MRN-{uuid.uuid4().hex[:5].upper()}"

            doctor_id = user_data.get("doctor_id")
            if role == "doctor" and not doctor_id:
                doctor_id = f"doc_{uuid.uuid4().hex[:6]}"
                conn.execute(
                    """
                    INSERT INTO doctors (id, name, specialty, qualification, hospital, hospital_id, available_days_json, available_time, off_dates_json, avatar, email)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doctor_id, user_data["name"], user_data.get("specialty") or "General Medicine",
                        "MD", "MediSync Metro Health City", "hosp_1",
                        json.dumps(["Mon", "Tue", "Wed", "Thu", "Fri"]), "09:00 AM - 04:00 PM",
                        json.dumps([]), "👨‍⚕️", email
                    )
                )

            conn.execute(
                """
                INSERT INTO users (uid, email, password, name, role, phone, mrn, doctor_id, hospital_id, specialty, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid, email, user_data.get("password", ""), user_data["name"], role,
                    user_data.get("phone", ""), mrn, doctor_id,
                    user_data.get("hospital_id"), user_data.get("specialty"), created_at
                )
            )
            row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
            return self._row_to_user(row)

    def update_user_profile(self, uid: str, name: Optional[str] = None, phone: Optional[str] = None, specialty: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
            if not row:
                return None
            new_name = name.strip() if name and name.strip() else row["name"]
            new_phone = phone.strip() if phone is not None else row["phone"]
            new_spec = specialty.strip() if specialty is not None else row["specialty"]
            conn.execute(
                "UPDATE users SET name = ?, phone = ?, specialty = ? WHERE uid = ?",
                (new_name, new_phone, new_spec, uid)
            )
            if row["role"] == "doctor" and row["doctor_id"]:
                conn.execute(
                    "UPDATE doctors SET name = ?, specialty = ?, email = ? WHERE id = ?",
                    (new_name, new_spec or "General Medicine", row["email"], row["doctor_id"])
                )
            updated = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
            return self._row_to_user(updated)

    def change_password(self, uid: str, current_password: str, new_password: str) -> bool:
        if not new_password or len(new_password.strip()) < 6:
            raise ValueError("New password must be at least 6 characters")
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
            if not row or row["password"] != current_password.strip():
                return False
            conn.execute("UPDATE users SET password = ? WHERE uid = ?", (new_password.strip(), uid))
            return True

    # ------------------ Hospital Operations ------------------

    def get_hospitals(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM hospitals").fetchall()
            return [self._row_to_hospital(r) for r in rows]

    def get_hospital_by_id(self, hosp_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM hospitals WHERE id = ?", (hosp_id,)).fetchone()
            return self._row_to_hospital(row) if row else None

    def pair_patient_with_hospital(self, patient_name: str, hospital_id: str) -> Dict[str, Any]:
        hosp = self.get_hospital_by_id(hospital_id)
        if not hosp:
            raise ValueError("Hospital not found")

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM hospital_pairings WHERE LOWER(patient_name) = ? AND hospital_id = ?",
                (patient_name.lower(), hospital_id)
            ).fetchone()
            if existing:
                if patient_uid and not existing["patient_uid"]:
                    conn.execute("UPDATE pairings SET patient_uid = ? WHERE id = ?", (patient_uid, existing["id"]))
                    existing = conn.execute("SELECT * FROM pairings WHERE id = ?", (existing["id"],)).fetchone()
                return dict(existing)

            pairing = {
                "id": f"hp_{uuid.uuid4().hex[:8]}",
                "patient_name": patient_name,
                "hospital_id": hospital_id,
                "hospital_name": hosp["name"],
                "mrn": f"MRN-{uuid.uuid4().hex[:5].upper()}",
                "status": "Active",
                "created_at": datetime.now().isoformat()
            }
            conn.execute(
                """
                INSERT INTO hospital_pairings (id, patient_name, hospital_id, hospital_name, mrn, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pairing["id"], pairing["patient_name"], pairing["hospital_id"],
                    pairing["hospital_name"], pairing["mrn"], pairing["status"], pairing["created_at"]
                )
            )
            return pairing

    def list_hospital_pairings(self, patient_name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if patient_name:
                rows = conn.execute(
                    "SELECT * FROM hospital_pairings WHERE LOWER(patient_name) LIKE ?",
                    (f"%{patient_name.lower()}%",)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM hospital_pairings").fetchall()
            return [dict(r) for r in rows]

    def get_hospital_analytics(self, hospital_id: str) -> Dict[str, Any]:
        hosp = self.get_hospital_by_id(hospital_id)
        hosp_name = hosp["name"] if hosp else ""
        with self._connect() as conn:
            appts = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM appointments WHERE hospital = ?", (hosp_name,)
                ).fetchall()
            ]
            paired_count = conn.execute(
                "SELECT COUNT(*) FROM hospital_pairings WHERE hospital_id = ?", (hospital_id,)
            ).fetchone()[0]

        dept_counts: Dict[str, int] = {}
        for a in appts:
            spec = a.get("doctor_specialty", "General")
            dept_counts[spec] = dept_counts.get(spec, 0) + 1

        return {
            "hospital_id": hospital_id,
            "hospital_name": hosp["name"] if hosp else "Hospital",
            "total_paired_patients": paired_count,
            "total_appointments": len(appts),
            "departmental_breakdown": dept_counts,
            "available_doctors": len(hosp.get("doctor_ids", [])) if hosp else 0,
            "active_telehealth_sessions": len([a for a in appts if a.get("status") == "In Consultation"])
        }

    # ------------------ Doctor Operations ------------------

    def get_doctors(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM doctors").fetchall()
            return [self._row_to_doctor(r) for r in rows]

    def add_directory_doctors(self, profiles: List[Dict[str, Any]]) -> int:
        """Add missing directory doctors to the operational doctors table.

        Existing doctor records are never overwritten.
        """
        inserted = 0

        with self._connect() as conn:
            for profile in profiles:
                doctor_id = str(profile.get("id") or "").strip()
                name = str(profile.get("name") or "").strip()
                specialty = str(profile.get("specialty") or "").strip()

                if not doctor_id or not name or not specialty:
                    continue

                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO doctors (
                        id,
                        name,
                        specialty,
                        qualification,
                        hospital,
                        hospital_id,
                        available_days_json,
                        available_time,
                        off_dates_json,
                        avatar,
                        email
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doctor_id,
                        name,
                        specialty,
                        profile.get("qualification", ""),
                        profile.get("hospital", ""),
                        profile.get("hospital_id", ""),
                        json.dumps(profile.get("available_days") or []),
                        profile.get("available_time", ""),
                        json.dumps(profile.get("off_dates") or []),
                        profile.get("avatar", ""),
                        profile.get("email", ""),
                    ),
                )

                inserted += max(cursor.rowcount, 0)

        return inserted

    def get_doctor_by_id(self, doc_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doc_id,)).fetchone()
            return self._row_to_doctor(row) if row else None

    def update_doctor_schedule(
        self,
        doc_id: str,
        available_days: List[str],
        available_time: Optional[str] = None,
        off_dates: Optional[List[str]] = None
    ) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doc_id,)).fetchone()
            if not row:
                return None
            new_time = available_time if available_time else row["available_time"]
            new_off = json.dumps(off_dates) if off_dates is not None else row["off_dates_json"]
            conn.execute(
                "UPDATE doctors SET available_days_json = ?, available_time = ?, off_dates_json = ? WHERE id = ?",
                (json.dumps(available_days), new_time, new_off, doc_id)
            )
            updated = conn.execute("SELECT * FROM doctors WHERE id = ?", (doc_id,)).fetchone()
            return self._row_to_doctor(updated)

    # ------------------ Pairing Operations (Layer 2) ------------------
    def create_pairing(
        self,
        patient_name: str,
        doctor_id: str,
        notes: Optional[str] = None,
        patient_uid: Optional[str] = None
    ) -> Dict[str, Any]:
        doc = self.get_doctor_by_id(doctor_id)
        if not doc:
            raise ValueError("Doctor not found")

        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM pairings
                WHERE (
                    patient_uid = ?
                    OR (patient_uid IS NULL AND LOWER(patient_name) = ?)
                )
                AND doctor_id = ?
                """,
                (patient_uid, patient_name.lower(), doctor_id)
            ).fetchone()

            if existing:
                pairing_id = existing["id"]

                # Attach the account ID to an older name-only pairing.
                if patient_uid and not existing["patient_uid"]:
                    conn.execute(
                        "UPDATE pairings SET patient_uid = ? WHERE id = ?",
                        (patient_uid, pairing_id)
                    )

                # Reactivate an existing pairing if the patient pairs again.
                conn.execute(
                    """
                    UPDATE pairings
                    SET status = 'Active'
                    WHERE id = ?
                    """,
                    (pairing_id,)
                )

                updated = conn.execute(
                    "SELECT * FROM pairings WHERE id = ?",
                    (pairing_id,)
                ).fetchone()

                return dict(updated)

            pairing = {
                "id": f"pair_{uuid.uuid4().hex[:8]}",
                "patient_name": patient_name,
                "patient_uid": patient_uid,
                "doctor_id": doctor_id,
                "doctor_name": doc["name"],
                "specialty": doc["specialty"],
                "hospital": doc.get("hospital", "MediSync Health"),
                "status": "Active",
                "notes": notes or "Patient initiated primary care pairing",
                "created_at": datetime.now().isoformat()
            }

            conn.execute(
                """
                INSERT INTO pairings (
                    id, patient_name, patient_uid, doctor_id,
                    doctor_name, specialty, hospital, status,
                    notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pairing["id"],
                    pairing["patient_name"],
                    pairing["patient_uid"],
                    pairing["doctor_id"],
                    pairing["doctor_name"],
                    pairing["specialty"],
                    pairing["hospital"],
                    pairing["status"],
                    pairing["notes"],
                    pairing["created_at"]
                )
            )

            return pairing

    def list_pairings(
        self,
        doctor_id: Optional[str] = None,
        patient_name: Optional[str] = None,
        patient_uid: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        query = "SELECT * FROM pairings WHERE 1=1"
        params: List[Any] = []

        if doctor_id:
            query += " AND doctor_id = ?"
            params.append(doctor_id)

        if patient_uid:
            query += " AND patient_uid = ?"
            params.append(patient_uid)
        elif patient_name:
            query += " AND LOWER(patient_name) LIKE ?"
            params.append(f"%{patient_name.lower()}%")

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def deactivate_pairing(self, pairing_id: str, patient_uid: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE pairings
                SET status = 'Inactive'
                WHERE id = ?
                  AND patient_uid = ?
                  AND LOWER(status) = 'active'
                """,
                (pairing_id, patient_uid)
            )

            return cursor.rowcount > 0

    # ------------------ Medical Reports Vault (Layer 1 & 3) ------------------

    def save_report(self, report_data: Dict[str, Any]) -> str:
        report_id = report_data.get("id") or f"rep_{uuid.uuid4().hex[:8]}"
        token = report_data.get("token") or f"TK-{uuid.uuid4().hex[:6].upper()}"
        created_at = report_data.get("created_at") or datetime.now().isoformat()
        report_type = report_data.get("report_type") or "Laboratory Pathology"
        source = report_data.get("source") or "Uploaded by Patient"

        report_data["id"] = report_id
        report_data["token"] = token
        report_data["created_at"] = created_at
        report_data["report_type"] = report_type
        report_data["source"] = source

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO reports
                (id, token, patient_name, filename, file_path, report_type, source, report_notes, extracted_raw_text, analysis_json, doctor_notes_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report_id, token, report_data.get("patient_name", "Anonymous Patient"),
                    report_data.get("filename", ""), report_data.get("file_path", ""),
                    report_type, source, report_data.get("report_notes"),
                    report_data.get("extracted_raw_text", ""),
                    json.dumps(report_data.get("analysis", {})),
                    json.dumps(report_data.get("doctor_notes", [])),
                    created_at
                )
            )
        return report_id

    def get_report(self, report_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            return self._row_to_report(row) if row else None

    def get_report_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        token_clean = token.strip()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reports WHERE UPPER(token) = ? OR id = ?",
                (token_clean.upper(), token_clean)
            ).fetchone()
            return self._row_to_report(row) if row else None

    def list_reports(self, patient_name: Optional[str] = None, report_type: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM reports WHERE 1=1"
        params: List[Any] = []
        if patient_name:
            query += " AND LOWER(patient_name) LIKE ?"
            params.append(f"%{patient_name.lower()}%")
        if report_type:
            query += " AND LOWER(report_type) LIKE ?"
            params.append(f"%{report_type.lower()}%")
        query += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_report(r) for r in rows]

    def delete_report(self, report_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            return cur.rowcount > 0

    def add_doctor_notes(self, report_id: str, doctor_name: str, notes: str, prescription: Optional[str] = None) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT doctor_notes_json FROM reports WHERE id = ?", (report_id,)).fetchone()
            if not row:
                return False
            entries = json.loads(row["doctor_notes_json"] or "[]")
            entries.append({
                "id": str(uuid.uuid4()),
                "doctor_name": doctor_name,
                "notes": notes,
                "prescription": prescription or "",
                "created_at": datetime.now().isoformat()
            })
            conn.execute(
                "UPDATE reports SET doctor_notes_json = ? WHERE id = ?",
                (json.dumps(entries), report_id)
            )
            return True

    # ------------------ Appointments ------------------

    @staticmethod
    def _weekday_short(value: date) -> str:
        return value.strftime("%a")

    @staticmethod
    def _parse_working_hours(value: str):
        import re
        parts = [part.strip() for part in (value or "").split("-")]
        if len(parts) != 2:
            return None
        def to_minutes(raw):
            match = re.fullmatch(r"(\d{1,2}):(\d{2})\s*(AM|PM)", raw.strip(), re.I)
            if not match:
                return None
            hour, minute, meridiem = int(match.group(1)), int(match.group(2)), match.group(3).upper()
            if hour < 1 or hour > 12 or minute > 59:
                return None
            hour = hour % 12 + (12 if meridiem == "PM" else 0)
            return hour * 60 + minute
        start, finish = map(to_minutes, parts)
        if start is None or finish is None or finish <= start:
            return None
        return start, finish

    def get_available_slots(self, doctor_id: str, appointment_date: str, slot_minutes: int = 30) -> List[str]:
        try:
            target = date.fromisoformat(appointment_date)
        except ValueError:
            raise ValueError("Date must use YYYY-MM-DD format")
        if target < date.today():
            return []
        doctor = self.get_doctor_by_id(doctor_id)
        if not doctor:
            raise ValueError("Doctor not found")
        if self._weekday_short(target) not in doctor.get("available_days", []):
            return []
        if appointment_date in doctor.get("off_dates", []):
            return []
        hours = self._parse_working_hours(doctor.get("available_time", ""))
        if not hours:
            return []
        start, finish = hours
        if target == date.today():
            now = datetime.now()
            current_minute = now.hour * 60 + now.minute
            start = max(start, ((current_minute // slot_minutes) + 1) * slot_minutes)
        with self._connect() as conn:
            booked = {r[0] for r in conn.execute(
                "SELECT time FROM appointments WHERE doctor_id = ? AND date = ? AND LOWER(status) NOT IN ('cancelled','canceled','rejected')",
                (doctor_id, appointment_date)
            ).fetchall()}
            blocked = {r[0] for r in conn.execute(
                "SELECT time FROM doctor_blocked_slots WHERE doctor_id = ? AND date = ?",
                (doctor_id, appointment_date)
            ).fetchall()}
        result = []
        for minute in range(start, finish, slot_minutes):
            if minute + slot_minutes > finish:
                break
            hour24, mins = divmod(minute, 60)
            suffix = "AM" if hour24 < 12 else "PM"
            hour12 = hour24 % 12 or 12
            label = f"{hour12:02d}:{mins:02d} {suffix}"
            if label not in booked and label not in blocked:
                result.append(label)
        return result

    def get_doctor_blocked_slots(self, doctor_id: str) -> List[Dict[str, str]]:
        """Return all individually blocked appointment slots for one doctor."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT date, time FROM doctor_blocked_slots WHERE doctor_id = ? ORDER BY date, time",
                (doctor_id,),
            ).fetchall()
        return [{"date": row[0], "time": row[1]} for row in rows]

    def set_doctor_slot_blocked(self, doctor_id: str, appointment_date: str, slot_time: str, blocked: bool) -> bool:
        if not self.get_doctor_by_id(doctor_id):
            raise ValueError("Doctor not found")
        if blocked:
            with self._connect() as conn:
                active = conn.execute("""SELECT 1 FROM appointments WHERE doctor_id=? AND date=? AND time=?
                    AND LOWER(status) NOT IN ('cancelled','canceled','rejected') LIMIT 1""",
                    (doctor_id, appointment_date, slot_time)).fetchone()
                if active:
                    raise ValueError("This slot already has an appointment")
                conn.execute("INSERT OR IGNORE INTO doctor_blocked_slots (doctor_id,date,time,created_at) VALUES (?,?,?,?)",
                    (doctor_id, appointment_date, slot_time, datetime.now().isoformat()))
        else:
            with self._connect() as conn:
                conn.execute("DELETE FROM doctor_blocked_slots WHERE doctor_id=? AND date=? AND time=?",
                    (doctor_id, appointment_date, slot_time))
        return True

    def book_appointment(self, appointment_data: Dict[str, Any]) -> Dict[str, Any]:
        appt_id = f"apt_{uuid.uuid4().hex[:8]}"
        created_at = datetime.now().isoformat()
        status = appointment_data.get("status", "Confirmed")
        doctor_id = appointment_data.get("doctor_id", "")
        appointment_date = appointment_data.get("date", "")
        slot_time = appointment_data.get("time", "")
        # Validate schedule before entering the write transaction for a useful error;
        # repeat occupancy checks under BEGIN IMMEDIATE to serialize concurrent bookings.
        available = self.get_available_slots(doctor_id, appointment_date)
        if slot_time not in available:
            raise ValueError("This appointment time is unavailable. Please choose another slot.")
        appointment_data["id"] = appt_id
        appointment_data["created_at"] = created_at
        appointment_data["status"] = status
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            doctor = conn.execute("SELECT * FROM doctors WHERE id=?", (doctor_id,)).fetchone()
            if not doctor:
                raise ValueError("Doctor not found")
            target = date.fromisoformat(appointment_date)
            days = json.loads(doctor["available_days_json"] or "[]")
            off_dates = json.loads(doctor["off_dates_json"] or "[]")
            hours = self._parse_working_hours(doctor["available_time"] or "")
            if target < date.today() or target.strftime("%a") not in days or appointment_date in off_dates or not hours:
                raise ValueError("Doctor is not available on this date")
            active = conn.execute("""SELECT 1 FROM appointments WHERE doctor_id=? AND date=? AND time=?
                AND LOWER(status) NOT IN ('cancelled','canceled','rejected') LIMIT 1""", (doctor_id, appointment_date, slot_time)).fetchone()
            blocked = conn.execute("SELECT 1 FROM doctor_blocked_slots WHERE doctor_id=? AND date=? AND time=? LIMIT 1",
                (doctor_id, appointment_date, slot_time)).fetchone()
            minutes = self._parse_working_hours(doctor["available_time"] or "")
            import re
            parsed = re.fullmatch(r"(\d{1,2}):(\d{2})\s*(AM|PM)", slot_time.strip(), re.I)
            if parsed:
                h, m, mer = int(parsed.group(1)), int(parsed.group(2)), parsed.group(3).upper()
                slot_minute = ((h % 12) + (12 if mer == "PM" else 0)) * 60 + m
            else:
                slot_minute = -1
            if active or blocked or not minutes or not (minutes[0] <= slot_minute < minutes[1]) or slot_minute + 30 > minutes[1]:
                raise ValueError("This appointment time has just been booked or blocked. Please choose another slot.")
            conn.execute("""INSERT INTO appointments
                (id, patient_name, patient_phone, patient_uid, doctor_id, doctor_name, doctor_specialty, hospital, date, time, reason, report_token, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (appt_id, appointment_data.get("patient_name", ""), appointment_data.get("patient_phone", ""), appointment_data.get("patient_uid"), doctor_id,
                 appointment_data.get("doctor_name", ""), appointment_data.get("doctor_specialty", ""), appointment_data.get("hospital", ""),
                 appointment_date, slot_time, appointment_data.get("reason", ""), appointment_data.get("report_token"), status, created_at))
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ValueError("This appointment time has just been booked. Please choose another slot.")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return appointment_data

    def list_appointments(self, doctor_id: Optional[str] = None, patient_name: Optional[str] = None, hospital_id: Optional[str] = None, patient_uid: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM appointments WHERE 1=1"
        params: List[Any] = []
        if doctor_id:
            query += " AND doctor_id = ?"
            params.append(doctor_id)
        if patient_uid:
            query += " AND patient_uid = ?"
            params.append(patient_uid)
        elif patient_name:
            query += " AND LOWER(patient_name) LIKE ?"
            params.append(f"%{patient_name.lower()}%")
        if hospital_id:
            hosp = self.get_hospital_by_id(hospital_id)
            if hosp:
                query += " AND hospital = ?"
                params.append(hosp["name"])
        query += " ORDER BY date ASC, time ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def update_appointment_status(self, appt_id: str, new_status: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE appointments SET status = ? WHERE id = ?", (new_status, appt_id))
            return cur.rowcount > 0

    def generate_qr_code(self, token: str, base_url: str = "http://127.0.0.1:8000") -> bytes:
        qr_url = f"{base_url}/?portal=doctor&token={token}"
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=3,
        )
        qr.add_data(qr_url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#0D9488", back_color="#FFFFFF")

        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)
        return buffer.getvalue()


records_store = RecordsStore()
