"""Local integration checks for MediSync doctor availability and appointments.

Run with DB_PATH pointing to a disposable SQLite file:
  DB_PATH=./test-data/appointments.db python verify_appointments.py
"""
from datetime import date, timedelta
from fastapi.testclient import TestClient
from backend.main import app


def run():
    client = TestClient(app)
    patient_login = client.post('/api/auth/login', json={
        'email': 'patient@medisync.health', 'password': 'patient123'
    })
    doctor_login = client.post('/api/auth/login', json={
        'email': 'doctor@medisync.health', 'password': 'doctor123'
    })
    assert patient_login.status_code == doctor_login.status_code == 200
    patient_headers = {'Authorization': f"Bearer {patient_login.json()['token']}"}
    doctor_headers = {'Authorization': f"Bearer {doctor_login.json()['token']}"}

    assert client.get('/api/appointments').status_code == 401
    pair = client.post('/api/pairings', headers=patient_headers, json={
        'patient_name': patient_login.json()['user']['name'], 'doctor_id': 'doc_1'
    })
    assert pair.status_code == 200, pair.text
    assert client.get('/api/pairings', headers=patient_headers).status_code == 200
    assert client.get('/api/pairings', headers=doctor_headers, params={'doctor_id': 'doc_1'}).status_code == 200
    assert client.get('/api/pairings', headers=doctor_headers, params={'doctor_id': 'doc_2'}).status_code == 403

    doctor = client.get('/api/doctors/doc_1').json()
    target = next(date.today() + timedelta(days=i) for i in range(1, 15)
                  if (date.today() + timedelta(days=i)).strftime('%a') in doctor['available_days'])
    day = target.isoformat()
    slots_response = client.get('/api/doctors/doc_1/availability', params={'date': day})
    assert slots_response.status_code == 200, slots_response.text
    slots = slots_response.json()['slots']
    assert len(slots) >= 2

    payload = {
        'patient_name': patient_login.json()['user']['name'], 'patient_phone': 'test',
        'doctor_id': 'doc_1', 'date': day, 'time': slots[0], 'reason': 'Automated test'
    }
    booked = client.post('/api/appointments', headers=patient_headers, json=payload)
    assert booked.status_code == 200, booked.text
    appointment = booked.json()['appointment']
    assert appointment['patient_uid'] == patient_login.json()['user']['uid']
    assert client.post('/api/appointments', headers=patient_headers, json=payload).status_code == 409
    assert len(client.get('/api/appointments', headers=patient_headers).json()) == 1
    assert len(client.get('/api/appointments', headers=doctor_headers).json()) == 1
    assert client.post(f"/api/appointments/{appointment['id']}/status", headers=patient_headers,
                       json={'status': 'Completed'}).status_code == 403
    assert client.post(f"/api/appointments/{appointment['id']}/status", headers=patient_headers,
                       json={'status': 'Cancelled'}).status_code == 200

    block = client.post('/api/doctors/doc_1/slots/block', headers=doctor_headers,
                        json={'date': day, 'time': slots[1], 'blocked': True})
    assert block.status_code == 200, block.text
    refreshed = client.get('/api/doctors/doc_1/availability', params={'date': day}).json()['slots']
    assert slots[1] not in refreshed
    assert client.post('/api/doctors/doc_1/schedule', headers=patient_headers,
                       json={'available_days': ['Mon']}).status_code == 403
    assert client.post('/api/doctors/doc_1/schedule', headers=doctor_headers,
                       json={'available_days': doctor['available_days'],
                             'available_time': doctor['available_time'], 'off_dates': []}).status_code == 200
    print('PASS: authentication, patient/doctor data scoping, availability, booking, duplicate protection, cancellation, slot blocking, and schedule ownership.')


if __name__ == '__main__':
    run()
