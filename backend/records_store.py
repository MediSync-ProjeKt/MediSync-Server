import json
import os
import sqlite3
import uuid
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple
import qrcode
import io

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

DB_PATH = os.environ.get("DB_PATH") or os.path.join(os.path.dirname(__file__), "data", "medisync.db")


def _get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


class _DBCursor:
    def __init__(self, cur, is_postgres: bool):
        self._cur = cur
        self._is_postgres = is_postgres

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self) -> Optional[Dict[str, Any]]:
        row = self._cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self) -> List[Dict[str, Any]]:
        rows = self._cur.fetchall()
        return [dict(r) for r in rows]


class _DBConn:
    def __init__(self, database_url: str):
        self._is_postgres = bool(database_url)
        if self._is_postgres:
            if psycopg is None:
                raise RuntimeError("psycopg is required when DATABASE_URL is set")
            # Ensure SSL for Supabase if not already specified
            conn_url = database_url
            if "supabase.co" in conn_url and "sslmode=" not in conn_url:
                sep = "&" if "?" in conn_url else "?"
                conn_url = f"{conn_url}{sep}sslmode=require"
            self._conn = psycopg.connect(conn_url, row_factory=dict_row)
        else:
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
            self._conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn.close()

    def execute(self, sql: str, params: Tuple[Any, ...] | List[Any] = ()) -> _DBCursor:
        if self._is_postgres:
            sql = sql.replace("?", "%s")
        cur = self._conn.execute(sql, tuple(params))
        return _DBCursor(cur, self._is_postgres)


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
        "qualification": "MD, FACC",
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "available_time": "09:00 AM - 04:00 PM",
        "off_dates": [],
        "avatar": "👩‍⚕️",
        "email": "sjenkins@metrohealthcity.org"
    },
    {
        "id": "doc_2",
        "name": "Dr. Rajiv Mehta",
        "specialty": "Endocrinology & Diabetology",
        "qualification": "MD, DM (Endo)",
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Mon", "Wed", "Fri", "Sat"],
        "available_time": "10:00 AM - 05:00 PM",
        "off_dates": [],
        "avatar": "👨‍⚕️",
        "email": "rmehta@metrohealthcity.org"
    },
    {
        "id": "doc_3",
        "name": "Dr. Elena Rostova",
        "specialty": "General Internal Medicine",
        "qualification": "MBBS, MD",
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
        "available_time": "08:30 AM - 03:30 PM",
        "off_dates": [],
        "avatar": "👩‍⚕️",
        "email": "erostova@metrohealthcity.org"
    },
    {
        "id": "doc_4",
        "name": "Dr. Marcus Chen",
        "specialty": "Pulmonology & Respiratory Care",
        "qualification": "MD, FCCP",
        "hospital": "MediSync Metro Health City",
        "hospital_id": "hosp_1",
        "available_days": ["Tue", "Thu", "Sat"],
        "available_time": "11:00 AM - 06:00 PM",
        "off_dates": [],
        "avatar": "👨‍⚕️",
        "email": "mchen@metrohealthcity.org"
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
    """
    Relational store for MediSync supporting Supabase PostgreSQL (via DATABASE_URL)
    with automatic local SQLite fallback when DATABASE_URL is not set.
    """

    def __init__(self):
        self._database_url = _get_database_url()
        self.backend_name = "supabase_postgres" if self._database_url else "sqlite"
        self._ensure_db()

    def _connect(self) -> _DBConn:
        return _DBConn(self._database_url)

    def _ensure_db(self):
        ddl_statements = [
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
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS hospitals (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                address TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                departments_json TEXT DEFAULT '[]',
                doctor_ids_json TEXT DEFAULT '[]',
                rating DOUBLE PRECISION DEFAULT 4.8,
                is_verified INTEGER DEFAULT 1
            )
            """,
            """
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
            )
            """,
            """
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
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS pairings (
                id TEXT PRIMARY KEY,
                patient_name TEXT NOT NULL,
                doctor_id TEXT NOT NULL,
                doctor_name TEXT NOT NULL,
                specialty TEXT DEFAULT '',
                hospital TEXT DEFAULT '',
                status TEXT DEFAULT 'Active',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS hospital_pairings (
                id TEXT PRIMARY KEY,
                patient_name TEXT NOT NULL,
                hospital_id TEXT NOT NULL,
                hospital_name TEXT NOT NULL,
                mrn TEXT NOT NULL,
                status TEXT DEFAULT 'Active',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS appointments (
                id TEXT PRIMARY KEY,
                patient_name TEXT NOT NULL,
                patient_phone TEXT DEFAULT '',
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
            )
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_appointment_slot
                ON appointments (doctor_id, date, time)
                WHERE status != 'Cancelled'
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_appointments_doctor_date
                ON appointments (doctor_id, date)
            """,
            """
            CREATE TABLE IF NOT EXISTS medical_profiles (
                uid TEXT PRIMARY KEY,
                patient_name TEXT NOT NULL,
                metrics_json TEXT DEFAULT '{}',
                classifications_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            )
            """,
        ]

        with self._connect() as conn:
            for stmt in ddl_statements:
                conn.execute(stmt)

            for tbl in ("reports", "pairings", "hospital_pairings", "appointments"):
                if self._database_url:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS patient_uid TEXT DEFAULT ''")
                else:
                    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
                    if "patient_uid" not in cols:
                        conn.execute(f"ALTER TABLE {tbl} ADD COLUMN patient_uid TEXT DEFAULT ''")

            if conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"] == 0:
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

            if conn.execute("SELECT COUNT(*) AS cnt FROM hospitals").fetchone()["cnt"] == 0:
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

            if conn.execute("SELECT COUNT(*) AS cnt FROM doctors").fetchone()["cnt"] == 0:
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

            if conn.execute("SELECT COUNT(*) AS cnt FROM pairings").fetchone()["cnt"] == 0:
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

            if conn.execute("SELECT COUNT(*) AS cnt FROM hospital_pairings").fetchone()["cnt"] == 0:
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
    def _row_to_user(row: Dict[str, Any], include_password: bool = False) -> Dict[str, Any]:
        u = dict(row)
        if not include_password:
            u.pop("password", None)
        return u

    @staticmethod
    def _row_to_hospital(row: Dict[str, Any]) -> Dict[str, Any]:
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
    def _row_to_doctor(row: Dict[str, Any]) -> Dict[str, Any]:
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
    def _row_to_report(row: Dict[str, Any]) -> Dict[str, Any]:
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

    def pair_patient_with_hospital(self, patient_name: str, hospital_id: str, patient_uid: Optional[str] = None) -> Dict[str, Any]:
        hosp = self.get_hospital_by_id(hospital_id)
        if not hosp:
            raise ValueError("Hospital not found")

        uid_val = (patient_uid or "").strip()
        with self._connect() as conn:
            if uid_val:
                existing = conn.execute(
                    "SELECT * FROM hospital_pairings WHERE patient_uid = ? AND hospital_id = ?",
                    (uid_val, hospital_id)
                ).fetchone()
            else:
                existing = conn.execute(
                    "SELECT * FROM hospital_pairings WHERE LOWER(patient_name) = ? AND hospital_id = ?",
                    (patient_name.lower(), hospital_id)
                ).fetchone()
            if existing:
                return existing

            pairing = {
                "id": f"hp_{uuid.uuid4().hex[:8]}",
                "patient_uid": uid_val,
                "patient_name": patient_name,
                "hospital_id": hospital_id,
                "hospital_name": hosp["name"],
                "mrn": f"MRN-{uuid.uuid4().hex[:5].upper()}",
                "status": "Active",
                "created_at": datetime.now().isoformat()
            }
            conn.execute(
                """
                INSERT INTO hospital_pairings (id, patient_uid, patient_name, hospital_id, hospital_name, mrn, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pairing["id"], pairing["patient_uid"], pairing["patient_name"], pairing["hospital_id"],
                    pairing["hospital_name"], pairing["mrn"], pairing["status"], pairing["created_at"]
                )
            )
            return pairing

    def list_hospital_pairings(self, patient_name: Optional[str] = None, patient_uid: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if patient_uid:
                return conn.execute(
                    "SELECT * FROM hospital_pairings WHERE patient_uid = ?",
                    (patient_uid,)
                ).fetchall()
            if patient_name:
                return conn.execute(
                    "SELECT * FROM hospital_pairings WHERE LOWER(patient_name) LIKE ?",
                    (f"%{patient_name.lower()}%",)
                ).fetchall()
            return conn.execute("SELECT * FROM hospital_pairings").fetchall()

    def get_hospital_analytics(self, hospital_id: str) -> Dict[str, Any]:
        hosp = self.get_hospital_by_id(hospital_id)
        hosp_name = hosp["name"] if hosp else ""
        with self._connect() as conn:
            appts = conn.execute(
                "SELECT * FROM appointments WHERE hospital = ?", (hosp_name,)
            ).fetchall()
            paired_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM hospital_pairings WHERE hospital_id = ?", (hospital_id,)
            ).fetchone()["cnt"]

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

    def get_doctor_slots(self, doc_id: str, date_str: str) -> Optional[Dict[str, Any]]:
        try:
            dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
            weekday = dt.strftime("%a")
        except ValueError:
            raise ValueError("Invalid date format. Expected YYYY-MM-DD")

        with self._connect() as conn:
            doc_row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doc_id,)).fetchone()
            if not doc_row:
                return None
            doc = self._row_to_doctor(doc_row)

            if date_str.strip() in (doc.get("off_dates") or []):
                return {
                    "doctor_id": doc_id,
                    "date": date_str,
                    "available": False,
                    "reason": "Doctor is marked OFF on this date",
                    "slots": []
                }

            if weekday not in (doc.get("available_days") or []):
                return {
                    "doctor_id": doc_id,
                    "date": date_str,
                    "available": False,
                    "reason": f"Doctor does not hold clinic on {weekday}",
                    "slots": []
                }

            base_slots = [
                "09:00 AM", "09:30 AM", "10:00 AM", "10:30 AM",
                "11:00 AM", "11:30 AM", "02:00 PM", "02:30 PM",
                "03:00 PM", "03:30 PM", "04:00 PM", "04:30 PM"
            ]
            avail_window = doc.get("available_time", "")
            if "-" in avail_window:
                try:
                    parts = [p.strip() for p in avail_window.split("-", 1)]
                    start_dt = datetime.strptime(parts[0], "%I:%M %p")
                    end_dt = datetime.strptime(parts[1], "%I:%M %p")
                    filtered = [
                        s for s in base_slots
                        if start_dt <= datetime.strptime(s, "%I:%M %p") < end_dt
                    ]
                    if filtered:
                        base_slots = filtered
                except Exception:
                    pass

            booked_rows = conn.execute(
                "SELECT time FROM appointments WHERE doctor_id = ? AND date = ? AND status != 'Cancelled'",
                (doc_id, date_str.strip())
            ).fetchall()
            booked_times = {r["time"] for r in booked_rows}

        slots = [
            {"time": s, "available": s not in booked_times, "booked": s in booked_times}
            for s in base_slots
        ]
        return {
            "doctor_id": doc_id,
            "date": date_str,
            "available": any(s["available"] for s in slots),
            "reason": None if any(s["available"] for s in slots) else "All slots booked for this date",
            "slots": slots
        }

    # ------------------ Pairing Operations (Layer 2) ------------------

    def create_pairing(self, patient_name: str, doctor_id: str, notes: Optional[str] = None, patient_uid: Optional[str] = None) -> Dict[str, Any]:
        doc = self.get_doctor_by_id(doctor_id)
        if not doc:
            raise ValueError("Doctor not found")

        uid_val = (patient_uid or "").strip()
        with self._connect() as conn:
            if uid_val:
                existing = conn.execute(
                    "SELECT * FROM pairings WHERE patient_uid = ? AND doctor_id = ?",
                    (uid_val, doctor_id)
                ).fetchone()
            else:
                existing = conn.execute(
                    "SELECT * FROM pairings WHERE LOWER(patient_name) = ? AND doctor_id = ?",
                    (patient_name.lower(), doctor_id)
                ).fetchone()
            if existing:
                return existing

            pairing = {
                "id": f"pair_{uuid.uuid4().hex[:8]}",
                "patient_uid": uid_val,
                "patient_name": patient_name,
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
                INSERT INTO pairings (id, patient_uid, patient_name, doctor_id, doctor_name, specialty, hospital, status, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pairing["id"], pairing["patient_uid"], pairing["patient_name"], pairing["doctor_id"],
                    pairing["doctor_name"], pairing["specialty"], pairing["hospital"],
                    pairing["status"], pairing["notes"], pairing["created_at"]
                )
            )
            return pairing

    def list_pairings(self, doctor_id: Optional[str] = None, patient_name: Optional[str] = None, patient_uid: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM pairings WHERE 1=1"
        params: List[Any] = []
        if doctor_id:
            query += " AND doctor_id = ?"
            params.append(doctor_id)
        if patient_uid and patient_name:
            query += " AND (patient_uid = ? OR ((patient_uid IS NULL OR patient_uid = '') AND LOWER(patient_name) = ?))"
            params.extend([patient_uid, patient_name.strip().lower()])
        elif patient_uid:
            query += " AND patient_uid = ?"
            params.append(patient_uid)
        elif patient_name:
            query += " AND LOWER(patient_name) LIKE ?"
            params.append(f"%{patient_name.lower()}%")
        with self._connect() as conn:
            return conn.execute(query, params).fetchall()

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
                INSERT INTO reports
                (id, token, patient_uid, patient_name, filename, file_path, report_type, source, report_notes, extracted_raw_text, analysis_json, doctor_notes_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    token = EXCLUDED.token,
                    patient_uid = EXCLUDED.patient_uid,
                    patient_name = EXCLUDED.patient_name,
                    filename = EXCLUDED.filename,
                    file_path = EXCLUDED.file_path,
                    report_type = EXCLUDED.report_type,
                    source = EXCLUDED.source,
                    report_notes = EXCLUDED.report_notes,
                    extracted_raw_text = EXCLUDED.extracted_raw_text,
                    analysis_json = EXCLUDED.analysis_json,
                    doctor_notes_json = EXCLUDED.doctor_notes_json,
                    created_at = EXCLUDED.created_at
                """,
                (
                    report_id, token, report_data.get("patient_uid", ""),
                    report_data.get("patient_name", "Anonymous Patient"),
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

    def list_reports(self, patient_name: Optional[str] = None, report_type: Optional[str] = None, patient_uid: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM reports WHERE 1=1"
        params: List[Any] = []
        if patient_uid and patient_name:
            query += " AND (patient_uid = ? OR ((patient_uid IS NULL OR patient_uid = '') AND LOWER(patient_name) = ?))"
            params.extend([patient_uid, patient_name.strip().lower()])
        elif patient_uid:
            query += " AND patient_uid = ?"
            params.append(patient_uid)
        elif patient_name:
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

    def add_doctor_notes(
        self,
        report_id: str,
        doctor_name: str,
        notes: str,
        prescription: Optional[str] = None,
        appointment_id: Optional[str] = None,
    ) -> bool:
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
                "appointment_id": appointment_id or "",
                "created_at": datetime.now().isoformat()
            })
            conn.execute(
                "UPDATE reports SET doctor_notes_json = ? WHERE id = ?",
                (json.dumps(entries), report_id)
            )
            return True

    # ------------------ Appointments & Queues ------------------

    def book_appointment(self, appointment_data: Dict[str, Any]) -> Dict[str, Any]:
        doc_id = appointment_data.get("doctor_id", "")
        date_str = appointment_data.get("date", "").strip()
        time_str = appointment_data.get("time", "").strip()

        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            weekday = dt.strftime("%a")
        except ValueError:
            raise ValueError("Invalid date format. Expected YYYY-MM-DD")

        appt_id = f"apt_{uuid.uuid4().hex[:8]}"
        created_at = datetime.now().isoformat()
        status = appointment_data.get("status", "Confirmed")
        appointment_data["id"] = appt_id
        appointment_data["created_at"] = created_at
        appointment_data["status"] = status

        with self._connect() as conn:
            doc_row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doc_id,)).fetchone()
            if doc_row:
                doc = self._row_to_doctor(doc_row)
                if date_str in (doc.get("off_dates") or []):
                    raise ValueError("Doctor is marked OFF on this date")
                if weekday not in (doc.get("available_days") or []):
                    raise ValueError(f"Doctor does not hold clinic on {weekday}")

            patient_uid_val = (appointment_data.get("patient_uid") or "").strip()
            if patient_uid_val:
                same_day_existing = conn.execute(
                    "SELECT id FROM appointments WHERE patient_uid = ? AND doctor_id = ? AND date = ? AND status != 'Cancelled'",
                    (patient_uid_val, doc_id, date_str)
                ).fetchone()
            else:
                same_day_existing = conn.execute(
                    "SELECT id FROM appointments WHERE LOWER(patient_name) = ? AND doctor_id = ? AND date = ? AND status != 'Cancelled'",
                    (appointment_data.get("patient_name", "").strip().lower(), doc_id, date_str)
                ).fetchone()
            if same_day_existing:
                raise ValueError(f"You already have an active appointment with this doctor on {date_str}")

            conflict = conn.execute(
                "SELECT id FROM appointments WHERE doctor_id = ? AND date = ? AND time = ? AND status != 'Cancelled'",
                (doc_id, date_str, time_str)
            ).fetchone()
            if conflict:
                raise ValueError(f"Time slot {time_str} on {date_str} is already booked")

            try:
                conn.execute(
                    """
                    INSERT INTO appointments
                    (id, patient_uid, patient_name, patient_phone, doctor_id, doctor_name, doctor_specialty, hospital, date, time, reason, report_token, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        appt_id,
                        patient_uid_val,
                        appointment_data.get("patient_name", ""),
                        appointment_data.get("patient_phone", ""),
                        doc_id,
                        appointment_data.get("doctor_name", ""),
                        appointment_data.get("doctor_specialty", ""),
                        appointment_data.get("hospital", ""),
                        date_str,
                        time_str,
                        appointment_data.get("reason", ""),
                        appointment_data.get("report_token"),
                        status,
                        created_at
                    )
                )
            except Exception as e:
                if "unique" in str(e).lower() or "idx_unique_active_appointment_slot" in str(e).lower():
                    raise ValueError(f"Time slot {time_str} on {date_str} is already booked")
                raise
        return appointment_data

    def list_appointments(self, doctor_id: Optional[str] = None, patient_name: Optional[str] = None, hospital_id: Optional[str] = None, patient_uid: Optional[str] = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM appointments WHERE 1=1"
        params: List[Any] = []
        if doctor_id:
            query += " AND doctor_id = ?"
            params.append(doctor_id)
        if patient_uid and patient_name:
            query += " AND (patient_uid = ? OR ((patient_uid IS NULL OR patient_uid = '') AND LOWER(patient_name) = ?))"
            params.extend([patient_uid, patient_name.strip().lower()])
        elif patient_uid:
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
            return conn.execute(query, params).fetchall()

    def get_appointment_by_id(self, appt_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()

    def update_appointment_status(self, appt_id: str, new_status: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE appointments SET status = ? WHERE id = ?", (new_status, appt_id))
            return cur.rowcount > 0

    # ------------------ Interpreted Patient Medical Profile ------------------

    def get_medical_profile(self, uid: str) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM medical_profiles WHERE uid = ?", (uid,)).fetchone()
            if not row:
                return {
                    "uid": uid,
                    "patient_name": "",
                    "metrics": {},
                    "classifications": {},
                    "updated_at": None
                }
            return {
                "uid": row["uid"],
                "patient_name": row["patient_name"],
                "metrics": json.loads(row["metrics_json"] or "{}"),
                "classifications": json.loads(row["classifications_json"] or "{}"),
                "updated_at": row["updated_at"]
            }

    def upsert_medical_profile(
        self,
        uid: str,
        patient_name: str,
        report_type: str,
        parameters: List[Dict[str, Any]],
        recorded_at: Optional[str] = None
    ) -> Dict[str, Any]:
        existing = self.get_medical_profile(uid)
        metrics: Dict[str, Any] = existing.get("metrics", {})
        classifications: Dict[str, int] = existing.get("classifications", {})

        if report_type:
            classifications[report_type] = classifications.get(report_type, 0) + 1

        now_iso = recorded_at or datetime.now().isoformat()
        date_short = now_iso.split("T")[0]

        for p in parameters:
            name = (p.get("name") or "").strip()
            if not name:
                continue
            prev = metrics.get(name, {})
            history = list(prev.get("history", []))
            history.append({
                "value": p.get("value", ""),
                "status": p.get("status", "Normal"),
                "date": date_short,
            })
            history = history[-20:]
            metrics[name] = {
                "name": name,
                "value": p.get("value", ""),
                "reference_range": p.get("reference_range", "N/A"),
                "status": p.get("status", "Normal"),
                "explanation": p.get("explanation", ""),
                "category": report_type,
                "updated_at": now_iso,
                "history": history,
            }

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO medical_profiles (uid, patient_name, metrics_json, classifications_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (uid) DO UPDATE SET
                    patient_name = EXCLUDED.patient_name,
                    metrics_json = EXCLUDED.metrics_json,
                    classifications_json = EXCLUDED.classifications_json,
                    updated_at = EXCLUDED.updated_at
                """,
                (uid, patient_name, json.dumps(metrics), json.dumps(classifications), datetime.now().isoformat())
            )
        return self.get_medical_profile(uid)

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
