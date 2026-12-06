from typing import Any, Dict, Optional, Set

from fastapi import APIRouter, Depends, HTTPException, Query, Request

try:
    from .records_store import records_store
    from .security import verify_session_token
    from .doctor_directory_store import DoctorDirectoryStore
except ImportError:  # pragma: no cover - supports running from backend directory
    from records_store import records_store
    from security import verify_session_token
    from doctor_directory_store import DoctorDirectoryStore


router = APIRouter(prefix="/api/doctor-directory", tags=["Doctor Directory"])
directory_store = DoctorDirectoryStore()
# Ensure all additional directory doctors exist in operational records.
# This is safe to run repeatedly: existing doctor IDs are never overwritten.
records_store.add_directory_doctors(
    directory_store.get_additional_profiles()
)

# Metadata enriches, but never changes, the four original doctor records.
# All values here are fictional demo metadata, not independently verified facts.
_EXISTING_DOCTOR_METADATA: Dict[str, Dict[str, Any]] = {
    "doc_1": {
        "subspecialty": "Interventional Cardiology",
        "doctor_type": "specialist",
        "experience_years": 12,
        "consultation_fee_inr": 500,
    },
    "doc_2": {
        "subspecialty": "Diabetes and Thyroid Disorders",
        "doctor_type": "specialist",
        "experience_years": 10,
        "consultation_fee_inr": 500,
    },
    "doc_3": {
        "subspecialty": "Primary Care and Adult Medicine",
        "doctor_type": "general",
        "experience_years": 8,
        "consultation_fee_inr": 400,
    },
    "doc_4": {
        "subspecialty": "Asthma and COPD",
        "doctor_type": "specialist",
        "experience_years": 11,
        "consultation_fee_inr": 500,
    },
}


def _current_patient(request: Request) -> Dict[str, Any]:
    """Require a valid patient session for all directory endpoints."""
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sign in is required")

    uid = verify_session_token(authorization[7:].strip())
    user = records_store.get_user_by_uid(uid) if uid else None
    if not user:
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    if user.get("role") != "patient":
        raise HTTPException(
            status_code=403,
            detail="Only patient accounts can access the doctor directory",
        )
    return user


def _public_profile(profile: Dict[str, Any], *, operational: bool) -> Dict[str, Any]:
    """Return directory fields without exposing private doctor email addresses."""
    return {
        "id": profile.get("id", ""),
        "name": profile.get("name", ""),
        "specialty": profile.get("specialty", ""),
        "subspecialty": profile.get("subspecialty", ""),
        "doctor_type": profile.get("doctor_type", "specialist"),
        "qualification": profile.get("qualification", ""),
        "experience_years": int(profile.get("experience_years") or 0),
        "hospital": profile.get("hospital", ""),
        "hospital_id": profile.get("hospital_id", ""),
        "avatar": profile.get("avatar", ""),
        "available_days": list(profile.get("available_days") or []),
        "available_time": profile.get("available_time", ""),
        "off_dates": list(profile.get("off_dates") or []),
        "consultation_fee_inr": int(profile.get("consultation_fee_inr") or 0),
        "is_verified": bool(profile.get("is_verified", False)),
        # Catalogue-only profiles are not yet connected to operational records.
        "can_pair": operational,
        "can_book": operational,
    }


def _existing_profiles() -> list[Dict[str, Any]]:
    profiles = []
    for doctor in records_store.get_doctors():
        metadata = _EXISTING_DOCTOR_METADATA.get(doctor.get("id"), {})
        enriched = {
            **doctor,
            "subspecialty": metadata.get("subspecialty", ""),
            "doctor_type": metadata.get("doctor_type", "specialist"),
            "experience_years": metadata.get("experience_years", 0),
            "consultation_fee_inr": metadata.get("consultation_fee_inr", 500),
            # Existing demo accounts are not independently verified either.
            "is_verified": False,
        }
        profiles.append(_public_profile(enriched, operational=True))
    return profiles


def _matches(profile: Dict[str, Any], query: str) -> bool:
    needle = query.casefold()
    searchable = (
        profile.get("name", ""),
        profile.get("specialty", ""),
        profile.get("subspecialty", ""),
        profile.get("qualification", ""),
        profile.get("hospital", ""),
        profile.get("doctor_type", ""),
    )
    return any(needle in str(value).casefold() for value in searchable)


@router.get("/search")
def search_doctor_directory(
    request: Request,
    q: str = Query(default="", max_length=100),
    specialty: Optional[str] = Query(default=None, max_length=100),
    hospital_id: Optional[str] = Query(default=None, max_length=100),
    _patient: Dict[str, Any] = Depends(_current_patient),
):
    """Search all directory doctors using name, specialty, and hospital filters."""
    query = (q or "").strip()
    specialty_filter = (specialty or "").strip()
    hospital_filter = (hospital_id or "").strip()

    # Do not return the entire directory when no search criteria are supplied.
    if not query and not specialty_filter and not hospital_filter:
        return {"success": True, "query": "", "results": []}

    results = []

    # Search the four existing operational doctors.
    for profile in _existing_profiles():
        if query and not _matches(profile, query):
            continue

        if specialty_filter:
            wanted = specialty_filter.casefold()
            if (
                wanted not in profile["specialty"].casefold()
                and wanted not in profile["subspecialty"].casefold()
            ):
                continue

        if hospital_filter and profile["hospital_id"] != hospital_filter:
            continue

        results.append(profile)

    # Search additional catalogue doctors without duplicating operational doctors.
    existing_ids = {profile["id"] for profile in results}

    additional_profiles = directory_store.search_profiles(
        query=query,
        specialty=specialty_filter or None,
        hospital_id=hospital_filter or None,
    )

    for profile in additional_profiles:
        if profile["id"] in existing_ids:
            continue

        results.append(_public_profile(profile, operational=True))
        existing_ids.add(profile["id"])

    results.sort(key=lambda item: item["name"].casefold())

    return {
        "success": True,
        "query": query,
        "results": results,
    }


@router.get("/specialties")
def get_directory_specialties(
    request: Request,
    _patient: Dict[str, Any] = Depends(_current_patient),
):
    """Return the specialty choices without returning a doctor list."""
    specialties: Set[str] = set(directory_store.get_specialties())
    specialties.update(
        doctor.get("specialty", "") for doctor in records_store.get_doctors()
        if doctor.get("specialty")
    )
    return {"success": True, "specialties": sorted(specialties, key=str.casefold)}


@router.get("/{doctor_id}")
def get_directory_doctor(
    doctor_id: str,
    request: Request,
    _patient: Dict[str, Any] = Depends(_current_patient),
):
    """Fetch one doctor profile by its stable directory ID."""
    existing = records_store.get_doctor_by_id(doctor_id)
    if existing:
        metadata = _EXISTING_DOCTOR_METADATA.get(doctor_id, {})
        enriched = {
            **existing,
            "subspecialty": metadata.get("subspecialty", ""),
            "doctor_type": metadata.get("doctor_type", "specialist"),
            "experience_years": metadata.get("experience_years", 0),
            "consultation_fee_inr": metadata.get("consultation_fee_inr", 500),
            "is_verified": False,
        }
        return {"success": True, "doctor": _public_profile(enriched, operational=True)}

    additional = directory_store.get_profile(doctor_id)
    if additional:
        return {
            "success": True,
            "doctor": _public_profile(additional, operational=False),
        }
    raise HTTPException(status_code=404, detail="Doctor profile was not found")
