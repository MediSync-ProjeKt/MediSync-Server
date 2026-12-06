import json
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional

try:  # Supports both `backend.doctor_directory_store` and backend-local imports.
    from .doctor_directory_data import get_additional_doctor_profiles
except ImportError:  # pragma: no cover - exercised by direct backend imports.
    from doctor_directory_data import get_additional_doctor_profiles


DB_PATH = os.environ.get("DB_PATH") or os.path.join(
    os.path.dirname(__file__), "data", "medisync.db"
)


class DoctorDirectoryStore:
    """Store and search additional doctor-directory profiles in SQLite."""

    def __init__(self, db_path: Optional[str] = None, seed: bool = True):
        self.db_path = db_path or DB_PATH
        self._ensure_table()
        if seed:
            self.seed_additional_profiles()
            self.sync_operational_doctors()

    def _connect(self) -> sqlite3.Connection:
        directory = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(directory, exist_ok=True)
        connection = sqlite3.connect(self.db_path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_table(self) -> None:
        """Create a directory-only table without altering existing app tables."""
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS doctor_directory_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    specialty TEXT NOT NULL,
                    subspecialty TEXT DEFAULT '',
                    doctor_type TEXT NOT NULL DEFAULT 'specialist',
                    qualification TEXT DEFAULT '',
                    experience_years INTEGER NOT NULL DEFAULT 0,
                    hospital TEXT DEFAULT '',
                    hospital_id TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    avatar TEXT DEFAULT '',
                    available_days_json TEXT NOT NULL DEFAULT '[]',
                    available_time TEXT DEFAULT '',
                    off_dates_json TEXT NOT NULL DEFAULT '[]',
                    consultation_fee_inr INTEGER NOT NULL DEFAULT 0,
                    is_verified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_directory_specialty "
                "ON doctor_directory_profiles(specialty)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_directory_hospital "
                "ON doctor_directory_profiles(hospital_id)"
            )

    @staticmethod
    def _email_for_profile(profile: Dict[str, Any]) -> str:
        """Build a reserved, non-deliverable demo email for profiles missing one."""
        existing_email = str(profile.get("email") or "").strip().lower()
        if existing_email:
            return existing_email

        name = re.sub(r"^dr\.?\s*", "", str(profile.get("name") or ""), flags=re.I)
        parts = re.findall(r"[a-z0-9]+", name.lower())
        local_part = ".".join(parts) or str(profile.get("id", "doctor"))
        domain = (
            "apexmedical.test"
            if profile.get("hospital_id") == "hosp_2"
            else "metrohealthcity.test"
        )
        return f"{local_part}@{domain}"

    @staticmethod
    def _normalize_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
        """Keep only the agreed directory fields; omit languages and duration."""
        return {
            "id": str(profile.get("id", "")).strip(),
            "name": str(profile.get("name", "")).strip(),
            "specialty": str(profile.get("specialty", "")).strip(),
            "subspecialty": str(profile.get("subspecialty") or "").strip(),
            "doctor_type": str(profile.get("doctor_type") or "specialist").strip(),
            "qualification": str(profile.get("qualification") or "").strip(),
            "experience_years": max(0, int(profile.get("experience_years") or 0)),
            "hospital": str(profile.get("hospital") or "").strip(),
            "hospital_id": str(profile.get("hospital_id") or "").strip(),
            "email": DoctorDirectoryStore._email_for_profile(profile),
            # Empty avatar is intentional: the Flutter UI should display its
            # generic medical-avatar fallback until an actual image is supplied.
            "avatar": str(profile.get("avatar") or "").strip(),
            "available_days": list(profile.get("available_days") or []),
            "available_time": str(profile.get("available_time") or "").strip(),
            "off_dates": list(profile.get("off_dates") or []),
            "consultation_fee_inr": max(
                0, int(profile.get("consultation_fee_inr") or 0)
            ),
            "is_verified": bool(profile.get("is_verified", False)),
        }

    def seed_additional_profiles(self) -> int:
        """Insert missing demo profiles; existing rows are never overwritten."""
        profiles = [
            self._normalize_profile(profile)
            for profile in get_additional_doctor_profiles()
        ]
        inserted = 0
        with self._connect() as connection:
            for profile in profiles:
                if not profile["id"] or not profile["name"] or not profile["specialty"]:
                    continue
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO doctor_directory_profiles (
                        id, name, specialty, subspecialty, doctor_type,
                        qualification, experience_years, hospital, hospital_id,
                        email, avatar, available_days_json, available_time,
                        off_dates_json, consultation_fee_inr, is_verified
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile["id"], profile["name"], profile["specialty"],
                        profile["subspecialty"], profile["doctor_type"],
                        profile["qualification"], profile["experience_years"],
                        profile["hospital"], profile["hospital_id"],
                        profile["email"], profile["avatar"],
                        json.dumps(profile["available_days"]),
                        profile["available_time"],
                        json.dumps(profile["off_dates"]),
                        profile["consultation_fee_inr"],
                        1 if profile["is_verified"] else 0,
                    ),
                )
                inserted += max(cursor.rowcount, 0)
        return inserted

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "specialty": row["specialty"],
            "subspecialty": row["subspecialty"],
            "doctor_type": row["doctor_type"],
            "qualification": row["qualification"],
            "experience_years": row["experience_years"],
            "hospital": row["hospital"],
            "hospital_id": row["hospital_id"],
            "email": row["email"],
            "avatar": row["avatar"],
            "available_days": json.loads(row["available_days_json"] or "[]"),
            "available_time": row["available_time"],
            "off_dates": json.loads(row["off_dates_json"] or "[]"),
            "consultation_fee_inr": row["consultation_fee_inr"],
            "is_verified": bool(row["is_verified"]),
        }

    def sync_operational_doctors(self) -> int:
        """Add catalogue doctors to operational records without overwriting existing doctors."""
        profiles = self.get_additional_profiles()
        inserted = 0

        with self._connect() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS doctors (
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
                )"""
            )

            connection.execute(
                """CREATE TABLE IF NOT EXISTS hospitals (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    address TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    departments_json TEXT DEFAULT '[]',
                    doctor_ids_json TEXT DEFAULT '[]',
                    rating REAL DEFAULT 4.8,
                    is_verified INTEGER DEFAULT 1
                )"""
            )

            for profile in profiles:
                cursor = connection.execute(
                    """INSERT OR IGNORE INTO doctors (
                        id, name, specialty, qualification, hospital, hospital_id,
                        available_days_json, available_time, off_dates_json, avatar, email
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        profile["id"],
                        profile["name"],
                        profile["specialty"],
                        profile["qualification"],
                        profile["hospital"],
                        profile["hospital_id"],
                        json.dumps(profile["available_days"]),
                        profile["available_time"],
                        json.dumps(profile["off_dates"]),
                        profile["avatar"],
                        profile["email"],
                    ),
                )

                inserted += max(cursor.rowcount, 0)

                hospital_id = profile["hospital_id"]
                if hospital_id:
                    hospital = connection.execute(
                        "SELECT doctor_ids_json FROM hospitals WHERE id = ?",
                        (hospital_id,),
                    ).fetchone()

                    if hospital:
                        try:
                            doctor_ids = json.loads(
                                hospital["doctor_ids_json"] or "[]"
                            )
                        except (TypeError, json.JSONDecodeError):
                            doctor_ids = []

                        if profile["id"] not in doctor_ids:
                            doctor_ids.append(profile["id"])
                            connection.execute(
                                "UPDATE hospitals SET doctor_ids_json = ? WHERE id = ?",
                                (json.dumps(doctor_ids), hospital_id),
                            )

            return inserted

    def get_additional_profiles(self) -> List[Dict[str, Any]]:
        """Return all additional directory profiles, ordered by display name."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM doctor_directory_profiles ORDER BY name COLLATE NOCASE"
            ).fetchall()
        return [self._row_to_profile(row) for row in rows]

    def get_profile(self, doctor_id: str) -> Optional[Dict[str, Any]]:
        """Return one additional profile by its directory ID."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM doctor_directory_profiles WHERE id = ?",
                (doctor_id,),
            ).fetchone()
        return self._row_to_profile(row) if row else None

    def search_profiles(
        self, query: str = "", specialty: Optional[str] = None,
        hospital_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search by doctor details, specialty, or hospital without loading all rows in UI."""
        clauses = []
        parameters: List[Any] = []
        normalized_query = (query or "").strip()
        if normalized_query:
            pattern = f"%{normalized_query}%"
            clauses.append(
                "(name LIKE ? COLLATE NOCASE OR specialty LIKE ? COLLATE NOCASE "
                "OR subspecialty LIKE ? COLLATE NOCASE "
                "OR qualification LIKE ? COLLATE NOCASE "
                "OR hospital LIKE ? COLLATE NOCASE OR doctor_type LIKE ? COLLATE NOCASE)"
            )
            parameters.extend([pattern] * 6)
        if specialty and specialty.strip():
            clauses.append("(specialty = ? COLLATE NOCASE OR subspecialty = ? COLLATE NOCASE)")
            parameters.extend([specialty.strip(), specialty.strip()])
        if hospital_id and hospital_id.strip():
            clauses.append("hospital_id = ?")
            parameters.append(hospital_id.strip())

        sql = "SELECT * FROM doctor_directory_profiles"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY name COLLATE NOCASE"
        with self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._row_to_profile(row) for row in rows]

    def get_specialties(self) -> List[str]:
        """Return the distinct specialties available in the additional catalogue."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT specialty FROM doctor_directory_profiles "
                "WHERE specialty <> '' ORDER BY specialty COLLATE NOCASE"
            ).fetchall()
        return [row["specialty"] for row in rows]
