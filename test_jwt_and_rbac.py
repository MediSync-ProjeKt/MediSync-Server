import uuid
from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)


def _register_and_token(role: str, name: str):
    email = f"{role}_{uuid.uuid4().hex[:8]}@medisync.test"
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "name": name,
            "role": role,
            "phone": "555-0199",
            "specialty": "Cardiology" if role == "doctor" else None,
        },
        headers={"User-Agent": "MediSyncTest/1.0"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body.get("access_token")
    return body["user"], body["access_token"]


def test_unauthenticated_protected_endpoints_return_401():
    assert client.get("/api/appointments").status_code == 401
    assert client.get("/api/reports").status_code == 401
    assert client.post("/api/doctors/doc_1/schedule", json={"available_days": ["Mon"]}).status_code == 401


def test_patient_cannot_edit_doctor_schedule_or_confirm_appointment():
    patient, p_token = _register_and_token("patient", "Test Patient")
    headers = {"Authorization": f"Bearer {p_token}", "User-Agent": "MediSyncTest/1.0"}

    sched_res = client.post(
        "/api/doctors/doc_1/schedule",
        json={"available_days": ["Mon", "Tue"]},
        headers=headers,
    )
    assert sched_res.status_code == 403

    # Book an appointment for this patient on a far future Monday
    book_res = client.post(
        "/api/appointments",
        json={
            "patient_name": patient["name"],
            "patient_phone": "555-0199",
            "doctor_id": "doc_1",
            "date": "2027-03-01",
            "time": "10:00 AM",
            "reason": "Routine check",
        },
        headers=headers,
    )
    assert book_res.status_code == 200, book_res.text
    appt = book_res.json()["appointment"]
    assert appt["patient_uid"] == patient["uid"]

    # Patient cannot mark Confirmed (403)
    confirm_res = client.post(
        f"/api/appointments/{appt['id']}/status",
        json={"status": "Completed"},
        headers=headers,
    )
    assert confirm_res.status_code == 403

    # Patient CAN request cancellation
    cancel_req_res = client.post(
        f"/api/appointments/{appt['id']}/status",
        json={"status": "Cancellation Requested"},
        headers=headers,
    )
    assert cancel_req_res.status_code == 200


def test_same_name_patients_isolated_by_uid():
    shared_name = f"Jordan SameName {uuid.uuid4().hex[:4]}"
    p1, t1 = _register_and_token("patient", shared_name)
    p2, t2 = _register_and_token("patient", shared_name)

    h1 = {"Authorization": f"Bearer {t1}", "User-Agent": "MediSyncTest/1.0"}
    h2 = {"Authorization": f"Bearer {t2}", "User-Agent": "MediSyncTest/1.0"}

    # Patient 1 books doc_1 on 2027-03-08
    r1 = client.post(
        "/api/appointments",
        json={
            "patient_name": shared_name,
            "patient_phone": "555-0101",
            "doctor_id": "doc_1",
            "date": "2027-03-08",
            "time": "09:30 AM",
            "reason": "Checkup 1",
        },
        headers=h1,
    )
    assert r1.status_code == 200, r1.text

    # Patient 2 with the exact same name can still book doc_1 on the same day (different slot)
    r2 = client.post(
        "/api/appointments",
        json={
            "patient_name": shared_name,
            "patient_phone": "555-0102",
            "doctor_id": "doc_1",
            "date": "2027-03-08",
            "time": "10:00 AM",
            "reason": "Checkup 2",
        },
        headers=h2,
    )
    assert r2.status_code == 200, r2.text

    # Listing appointments for p1 only returns p1's appointment
    list1 = client.get("/api/appointments", headers=h1).json()
    assert all(a["patient_uid"] == p1["uid"] for a in list1)
    assert len(list1) == 1
