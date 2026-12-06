-- MediSync Supabase PostgreSQL Schema
-- Run this in Supabase SQL Editor (optional: the backend also auto-creates tables on startup)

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
    rating DOUBLE PRECISION DEFAULT 4.8,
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

-- Prevent double-booking of active appointment slots at the database level
CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_appointment_slot
    ON appointments (doctor_id, date, time)
    WHERE status != 'Cancelled';

CREATE INDEX IF NOT EXISTS idx_appointments_doctor_date
    ON appointments (doctor_id, date);

CREATE TABLE IF NOT EXISTS medical_profiles (
    uid TEXT PRIMARY KEY,
    patient_name TEXT NOT NULL,
    metrics_json TEXT DEFAULT '{}',
    classifications_json TEXT DEFAULT '{}',
    updated_at TEXT NOT NULL
);
