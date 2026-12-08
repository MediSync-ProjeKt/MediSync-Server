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


def _find_open_monday_slots(doctor_id: str = "doc_1", start_year: int = 2027):
    from datetime import date, timedelta
    d = date(start_year, 4, 5)
    while d.weekday() != 0:
        d += timedelta(days=1)
    for _ in range(52):
        date_str = d.isoformat()
        res = client.get(f"/api/doctors/{doctor_id}/slots?date={date_str}")
        if res.status_code == 200:
            slots = [s["time"] for s in res.json().get("slots", []) if s.get("available")]
            if len(slots) >= 2:
                return date_str, slots
        d += timedelta(days=7)
    raise AssertionError("No open Monday slots found")


def test_patient_cannot_edit_doctor_schedule_or_confirm_appointment():
    patient, p_token = _register_and_token("patient", "Test Patient")
    headers = {"Authorization": f"Bearer {p_token}", "User-Agent": "MediSyncTest/1.0"}

    sched_res = client.post(
        "/api/doctors/doc_1/schedule",
        json={"available_days": ["Mon", "Tue"]},
        headers=headers,
    )
    assert sched_res.status_code == 403

    open_date, open_slots = _find_open_monday_slots("doc_1")
    # Book an appointment for this patient on an open future Monday
    book_res = client.post(
        "/api/appointments",
        json={
            "patient_name": patient["name"],
            "patient_phone": "555-0199",
            "doctor_id": "doc_1",
            "date": open_date,
            "time": open_slots[0],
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

    open_date, open_slots = _find_open_monday_slots("doc_1", start_year=2027)
    # Patient 1 books doc_1
    r1 = client.post(
        "/api/appointments",
        json={
            "patient_name": shared_name,
            "patient_phone": "555-0101",
            "doctor_id": "doc_1",
            "date": open_date,
            "time": open_slots[0],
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
            "date": open_date,
            "time": open_slots[1],
            "reason": "Checkup 2",
        },
        headers=h2,
    )
    assert r2.status_code == 200, r2.text

    # Listing appointments for p1 only returns p1's appointment
    list1 = client.get("/api/appointments", headers=h1).json()
    assert all(a["patient_uid"] == p1["uid"] for a in list1)
    assert len(list1) == 1


def test_appointment_share_jwt_restricted_to_designated_doctor_and_single_report_jwt():
    from backend.security import create_access_token, rate_limiter
    rate_limiter.post_requests.clear()
    rate_limiter.requests.clear()

    patient, p_token = _register_and_token("patient", "Share Test Patient")
    p_headers = {"Authorization": f"Bearer {p_token}", "User-Agent": "MediSyncTest/1.0"}

    d1_token = create_access_token({
        "uid": "usr_doc_1",
        "role": "doctor",
        "email": "doc1@medisync.test",
        "name": "Dr. Sarah Jenkins",
        "doctor_id": "doc_1",
    })
    d2_token = create_access_token({
        "uid": "usr_doc_2",
        "role": "doctor",
        "email": "doc2@medisync.test",
        "name": "Dr. Rajiv Mehta",
        "doctor_id": "doc_2",
    })
    d1_headers = {"Authorization": f"Bearer {d1_token}", "User-Agent": "MediSyncTest/1.0"}
    d2_headers = {"Authorization": f"Bearer {d2_token}", "User-Agent": "MediSyncTest/1.0"}

    # Upload 2 reports for this patient
    rep1 = client.post(
        "/api/analyze-report",
        data={"patient_name": patient["name"], "patient_uid": patient["uid"]},
        files={"file": ("cbc1.txt", b"Hemoglobin: 13.5 g/dL\nWBC: 6.2 K/uL", "text/plain")},
        headers={"User-Agent": "MediSyncTest/1.0"},
    )
    assert rep1.status_code == 200, rep1.text
    rep1_id = rep1.json()["report_id"]

    # Book appointment with doc_1
    open_date, open_slots = _find_open_monday_slots("doc_1", start_year=2028)
    appt_res = client.post(
        "/api/appointments",
        json={
            "patient_name": patient["name"],
            "patient_phone": "555-0199",
            "doctor_id": "doc_1",
            "date": open_date,
            "time": open_slots[0],
            "reason": "Share test",
        },
        headers=p_headers,
    )
    assert appt_res.status_code == 200, appt_res.text
    appt_id = appt_res.json()["appointment"]["id"]

    # Generate 15-min appointment share JWT
    share_res = client.post(f"/api/appointments/{appt_id}/share-token", headers=p_headers)
    assert share_res.status_code == 200, share_res.text
    appt_jwt = share_res.json()["share_token"]
    assert share_res.json()["expires_in_seconds"] == 900

    # Wrong doctor (doc_2) is rejected (403)
    wrong_doc = client.post("/api/share/redeem", json={"token": f"medisync://share?jwt={appt_jwt}"}, headers=d2_headers)
    assert wrong_doc.status_code == 403

    # Designated doctor (doc_1) succeeds and gets medical_profile + reports
    right_doc = client.post("/api/share/redeem", json={"token": f"medisync://share?jwt={appt_jwt}"}, headers=d1_headers)
    assert right_doc.status_code == 200, right_doc.text
    body = right_doc.json()
    assert body["scope"] == "appointment_share"
    assert body["patient_name"] == patient["name"]
    assert isinstance(body["reports"], list) and len(body["reports"]) >= 1

    # Generate single-report share JWT
    rep_share = client.post(f"/api/reports/{rep1_id}/share-token", headers=p_headers)
    assert rep_share.status_code == 200, rep_share.text
    rep_jwt = rep_share.json()["share_token"]

    # Any doctor (including doc_2) can redeem single-report JWT and gets ONLY patient_name + that report
    rep_redeem = client.post("/api/share/redeem", json={"token": rep_jwt}, headers=d2_headers)
    assert rep_redeem.status_code == 200, rep_redeem.text
    rep_body = rep_redeem.json()
    assert rep_body["scope"] == "single_report"
    assert rep_body["patient_name"] == patient["name"]
    assert rep_body["report"]["id"] == rep1_id
    assert "reports" not in rep_body
    assert "medical_profile" not in rep_body

