import os
import shutil
from fastapi import Depends, FastAPI, UploadFile, File, Form, HTTPException, Response, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from dotenv import load_dotenv

load_dotenv()

from backend.records_store import records_store
from backend.extractor import document_extractor
from backend.parameter_parser import parameter_parser
from backend.rag_engine import rag_engine
from backend.medgemma_connector import medgemma_connector
from backend.voice_pipeline import voice_pipeline
from backend.rag_chatbot import rag_chatbot
from backend.security import (
    create_access_token,
    create_share_token,
    get_current_user,
    inspect_request_for_bots,
    require_doctor,
    verify_access_token,
    verify_honeypot,
)

app = FastAPI(
    title="MediSync Medical Ecosystem API",
    description="Three-layer Medical Assistant Backend: Layer 1 (Personal AI Health Assistant & Centralized Vault), Layer 2 (Patient-Doctor Pairing & Ecosystem), Layer 3 (Hospital Administration Client).",
    version="2.5.0"
)

# Bot Protection & Security Headers Middleware
@app.middleware("http")
async def bot_and_security_middleware(request: Request, call_next):
    # 1. Anti-Bot and Scraper Inspection
    bot_block_response = inspect_request_for_bots(request)
    if bot_block_response:
        return bot_block_response

    # 2. Process Request
    response = await call_next(request)

    # 3. Add Defensive Security Headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=*, camera=*"
    
    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "uploads")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)

# Robots.txt to instruct compliant crawlers to avoid sensitive records
@app.get("/robots.txt", response_class=PlainTextResponse)
def get_robots_txt():
    return """User-agent: *
Disallow: /api/
Disallow: /uploads/
Disallow: /*?token=*
"""

# Pydantic Schemas
class LoginRequest(BaseModel):
    email: str
    password: str
    role: Optional[str] = None  # "patient", "doctor", "hospital_admin"

class RegisterRequest(BaseModel):
    email: str
    password: str
    name: str
    role: str  # "patient", "doctor", "hospital_admin"
    phone: Optional[str] = None
    specialty: Optional[str] = None
    hospital_id: Optional[str] = None

class ProfileUpdateRequest(BaseModel):
    uid: str
    name: Optional[str] = None
    phone: Optional[str] = None
    specialty: Optional[str] = None

class ChangePasswordRequest(BaseModel):
    uid: str
    current_password: str
    new_password: str

class InterpretedParameterItem(BaseModel):
    name: str
    value: str
    reference_range: Optional[str] = "N/A"
    status: Optional[str] = "Normal"
    explanation: Optional[str] = ""

class MedicalProfileUpdateRequest(BaseModel):
    patient_name: str
    report_type: str = "Laboratory Pathology"
    parameters: List[InterpretedParameterItem] = []
    recorded_at: Optional[str] = None

class DoctorNotesRequest(BaseModel):
    doctor_name: str
    notes: str
    prescription: Optional[str] = None
    appointment_id: Optional[str] = None

class ScheduleUpdateRequest(BaseModel):
    available_days: List[str]
    available_time: Optional[str] = None
    off_dates: Optional[List[str]] = None

class PairingRequest(BaseModel):
    patient_name: str
    doctor_id: str
    notes: Optional[str] = None
    patient_uid: Optional[str] = None

class HospitalPairRequest(BaseModel):
    patient_name: str
    patient_uid: Optional[str] = None

class HospitalDeliverReportRequest(BaseModel):
    patient_name: str
    sample_type: str = "cbc"  # cbc, lipid, metabolic, thyroid, liver, kidney
    report_title: Optional[str] = None
    clinical_notes: Optional[str] = None

class AppointmentRequest(BaseModel):
    patient_name: str
    patient_phone: str
    doctor_id: str
    date: str
    time: str
    reason: str
    hospital_id: Optional[str] = None
    report_token: Optional[str] = None
    patient_uid: Optional[str] = None
    bot_trap: Optional[str] = None  # Anti-Bot Honeypot

class StatusUpdateRequest(BaseModel):
    status: str

class ShareRedeemRequest(BaseModel):
    token: str

class VoiceQueryRequest(BaseModel):
    query_text: str
    report_id: Optional[str] = None
    bot_trap: Optional[str] = None  # Anti-Bot Honeypot

class ChatMessage(BaseModel):
    role: str  # "user" or "assistant"
    content: str

class ChatRequest(BaseModel):
    message: str
    report_id: Optional[str] = None
    patient_name: Optional[str] = None
    history: Optional[List[ChatMessage]] = None
    bot_trap: Optional[str] = None  # Anti-Bot Honeypot

# ----------------- Layer 0: Authentication & Profiles -----------------

@app.post("/api/auth/login")
async def login(req: LoginRequest):
    user = records_store.authenticate_user(req.email, req.password, req.role)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    jwt_token = create_access_token(user)
    return {"success": True, "user": user, "access_token": jwt_token, "token": jwt_token}

@app.post("/api/auth/register")
async def register(req: RegisterRequest):
    try:
        user_dict = {
            "email": req.email,
            "password": req.password,
            "name": req.name,
            "role": req.role,
            "phone": req.phone or "",
            "specialty": req.specialty,
            "hospital_id": req.hospital_id
        }
        created = records_store.register_user(user_dict)
        jwt_token = create_access_token(created)
        return {"success": True, "user": created, "access_token": jwt_token, "token": jwt_token}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))



@app.put("/api/auth/profile")
async def update_profile(req: ProfileUpdateRequest, current_user: dict = Depends(get_current_user)):
    if current_user.get("uid") != req.uid:
        raise HTTPException(status_code=403, detail="Cannot modify another user's profile")
    updated = records_store.update_user_profile(
        uid=req.uid,
        name=req.name,
        phone=req.phone,
        specialty=req.specialty
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    return {"success": True, "user": updated}

@app.post("/api/auth/change-password")
async def change_password(req: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    if current_user.get("uid") != req.uid:
        raise HTTPException(status_code=403, detail="Cannot change another user's password")
    try:
        ok = records_store.change_password(req.uid, req.current_password, req.new_password)
        if not ok:
            raise HTTPException(status_code=401, detail="Current password is incorrect")
        return {"success": True, "message": "Password updated successfully"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/patients/{uid}/medical-profile")
async def get_patient_medical_profile(uid: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") != "doctor" and current_user.get("uid") != uid:
        raise HTTPException(status_code=403, detail="Access denied to another patient's medical profile")
    return records_store.get_medical_profile(uid)

@app.post("/api/patients/{uid}/medical-profile")
async def sync_patient_medical_profile(uid: str, req: MedicalProfileUpdateRequest, current_user: dict = Depends(get_current_user)):
    if current_user.get("uid") != uid:
        raise HTTPException(status_code=403, detail="Cannot update another patient's medical profile")
    profile = records_store.upsert_medical_profile(
        uid=uid,
        patient_name=req.patient_name,
        report_type=req.report_type,
        parameters=[p.model_dump() for p in req.parameters],
        recorded_at=req.recorded_at
    )
    return {"success": True, "profile": profile}

# ----------------- Layer 1: Personal AI Health Assistant & Vault -----------------

@app.post("/api/chat")
async def chat_with_rag(req: ChatRequest):
    """
    RAG-grounded conversational agent that answers inquiries regarding
    observed patient laboratory levels and hospital doctor appointment scheduling.
    """
    verify_honeypot(req.bot_trap)
    history_dicts = [{"role": h.role, "content": h.content} for h in req.history] if req.history else []
    result = await rag_chatbot.answer_chat(
        user_message=req.message,
        report_id=req.report_id,
        chat_history=history_dicts,
        patient_name=req.patient_name
    )
    return result

@app.get("/api/agent-status")
async def get_agent_status():
    """Returns Agentic RAG and Clinical Knowledge Base readiness without exposing secrets."""
    return {
        "agent_ready": True,
        "gemini_configured": bool(rag_chatbot._get_api_key()),
        "kb_panels": len(rag_engine.kb.get("panels", {})),
        "kb_parameters": len(rag_engine.kb.get("parameters", {})),
        "database": records_store.backend_name,
    }

@app.get("/api/knowledge-base")
async def get_medical_knowledge_base():
    """
    Returns the structured medical knowledge base covering test descriptions,
    reference range limitations guide, and authoritative citations.
    """
    return rag_engine.kb

@app.post("/api/analyze-report")
async def analyze_report(
    file: UploadFile = File(...),
    patient_name: str = Form("Anonymous Patient"),
    patient_uid: Optional[str] = Form(None),
    report_notes: Optional[str] = Form(None),
    report_type: Optional[str] = Form("Laboratory Pathology"),
    bot_trap: Optional[str] = Form(None)  # Anti-Bot Honeypot
):
    # Verify no automated bot filled the invisible honeypot field
    verify_honeypot(bot_trap)

    try:
        content = await file.read()
        filename = file.filename or "uploaded_report.pdf"
        file_path = os.path.join(UPLOAD_DIR, filename)
        
        with open(file_path, "wb") as f:
            f.write(content)

        # 1. Document Extraction (PDF & Image table/text parser)
        doc_data = document_extractor.extract_from_bytes(content, filename, file.content_type or "")
        extracted_text = doc_data.get("full_text", "")

        # 2. Extract Metadata & Lab Parameters
        metadata = parameter_parser.extract_metadata(extracted_text)
        if patient_name and patient_name != "Anonymous Patient":
            metadata["patient_name"] = patient_name

        detected_parameters = parameter_parser.parse_parameters(extracted_text)

        # 3. Retrieve Medical Knowledge Base Context via RAG Engine
        rag_context = rag_engine.retrieve_context_for_parameters(detected_parameters)

        # 4. Generate Grounded Structured Analysis via MedGemma Connector
        is_multimodal = bool(doc_data.get("needs_multimodal", False))
        analysis = await medgemma_connector.generate_structured_analysis(
            extracted_text=extracted_text,
            detected_parameters=detected_parameters,
            rag_context=rag_context,
            metadata=metadata,
            filename=filename,
            file_bytes=content,
            mime_type=file.content_type or "",
            is_image=is_multimodal
        )

        # If multimodal Vision OCR extracted values from an image/scanned PDF where pypdf yielded empty text,
        # reconstruct searchable raw text from Vision output so RAG & search index it properly.
        if not extracted_text and isinstance(analysis, dict):
            ocr_lines = []
            if analysis.get("extracted_ocr_summary"):
                ocr_lines.append(str(analysis["extracted_ocr_summary"]))
            for p in analysis.get("parameters", []):
                ocr_lines.append(
                    f"{p.get('name')}: {p.get('value')} (Ref: {p.get('reference_range', 'N/A')}) [{p.get('status', 'Normal')}]"
                )
            extracted_text = "\n".join(ocr_lines).strip()

        # 5. Store Record in Database
        report_data = {
            "patient_uid": patient_uid or "",
            "patient_name": metadata.get("patient_name") or patient_name,
            "filename": filename,
            "file_path": file_path,
            "report_type": report_type or "Laboratory Pathology",
            "source": "Uploaded by Patient",
            "report_notes": report_notes,
            "extracted_raw_text": extracted_text[:50000],
            "analysis": analysis,
            "doctor_notes": []
        }
        report_id = records_store.save_report(report_data)
        saved_record = records_store.get_report(report_id)

        return {
            "success": True,
            "report_id": report_id,
            "token": saved_record.get("token"),
            "qr_url": f"/api/qr/{saved_record.get('token')}",
            "record": saved_record
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Report analysis failed: {str(e)}")

@app.post("/api/sample-report")
async def inject_sample_report(
    sample_type: str = "cbc",
    patient_name: str = "Sarah Connor",
    source: str = "Clinical Sample Demonstration"
):
    sample_texts = {
        "cbc": """COMPLETE BLOOD COUNT (CBC) & HEMATOLOGY PANEL
Patient: Sarah Connor | Age: 34 | Sex: Female
Date: 2026-11-15 | Lab Ref: LAB-77291
Parameter          Observed Value    Reference Interval    Status
Hemoglobin         11.4 g/dL         12.0 - 15.5 g/dL      Low
RBC Count          4.1 mil/µL        4.0 - 5.2 mil/µL      Normal
WBC Total          7.8 x10^3/µL      4.5 - 11.0 x10^3/µL   Normal
Platelet Count     220 x10^3/µL      150 - 450 x10^3/µL    Normal
Hematocrit         35.2 %            36.0 - 46.0 %         Low
MCV                82.0 fL           80.0 - 100.0 fL       Normal
Remarks: Specimen satisfactory. Routine wellness evaluation.""",

        "lipid": """COMPREHENSIVE LIPID & CARDIOVASCULAR PROFILE
Patient: Sarah Connor | Age: 34 | Sex: Female
Date: 2026-11-15 | Lab Ref: LIP-88120
Parameter          Observed Value    Reference Interval    Status
Total Cholesterol  228 mg/dL         125 - 200 mg/dL       High
Triglycerides      165 mg/dL         < 150 mg/dL           High
HDL Cholesterol    42 mg/dL          > 50 mg/dL            Low
LDL Cholesterol    153 mg/dL         < 100 mg/dL           High
VLDL               33 mg/dL          5 - 30 mg/dL          High
Remarks: Fasting 12 hours confirmed. Recommend cardiovascular lifestyle review.""",

        "metabolic": """FASTING METABOLIC & GLUCOSE PANEL
Patient: Sarah Connor | Age: 34 | Sex: Female
Date: 2026-11-15 | Lab Ref: MET-90142
Parameter          Observed Value    Reference Interval    Status
Fasting Glucose    108 mg/dL         70 - 99 mg/dL         High
HbA1c              5.8 %             < 5.7 %               High
Insulin (Fasting)  14.2 µIU/mL       2.6 - 24.9 µIU/mL     Normal
Remarks: Fasting confirmed. Consider follow-up evaluation in 3 months.""",

        "thyroid": """COMPREHENSIVE THYROID FUNCTION PROFILE
Patient: Sarah Connor | Age: 34 | Sex: Female
Date: 2026-11-15 | Lab Ref: THY-88410
Parameter          Observed Value    Reference Interval    Status
TSH                5.20 µIU/mL       0.40 - 4.50 µIU/mL    High
Free T4 (FT4)      1.15 ng/dL        0.80 - 1.80 ng/dL     Normal
Remarks: Patient asymptomatic. Repeat TSH recommended in 6-8 weeks.""",

        "liver": """COMPREHENSIVE HEPATIC & LIVER FUNCTION PANEL
Patient: Sarah Connor | Age: 34 | Sex: Female
Date: 2026-11-15 | Lab Ref: LFT-33921
Parameter          Observed Value    Reference Interval    Status
ALT (SGPT)         58 U/L            7 - 35 U/L            High
AST (SGOT)         44 U/L            10 - 40 U/L           High
ALP                85 U/L            44 - 147 U/L          Normal
Total Bilirubin    0.9 mg/dL         0.2 - 1.2 mg/dL       Normal
Remarks: Recent strenuous physical training noted prior to blood draw.""",

        "kidney": """RENAL FUNCTION & METABOLIC PANEL
Patient: Sarah Connor | Age: 34 | Sex: Female
Date: 2026-11-15 | Lab Ref: KFT-44109
Parameter          Observed Value    Reference Interval    Status
Serum Creatinine   1.35 mg/dL        0.70 - 1.30 mg/dL     High
eGFR               58 mL/min/1.73m²  ≥ 90 mL/min/1.73m²    Low
Blood Urea (BUN)   24.0 mg/dL        7.0 - 20.0 mg/dL      High
Uric Acid          6.8 mg/dL         3.5 - 7.2 mg/dL       Normal
Remarks: Specimen satisfactory. Hydration follow-up advised."""
    }

    raw_text = sample_texts.get(sample_type, sample_texts["cbc"])
    filename = f"Sample_{sample_type.upper()}_Report.txt"
    
    metadata = parameter_parser.extract_metadata(raw_text)
    metadata["patient_name"] = patient_name

    detected_parameters = parameter_parser.parse_parameters(raw_text)
    rag_context = rag_engine.retrieve_context_for_parameters(detected_parameters)
    analysis = await medgemma_connector.generate_structured_analysis(
        extracted_text=raw_text,
        detected_parameters=detected_parameters,
        rag_context=rag_context,
        metadata=metadata,
        filename=filename
    )

    report_data = {
        "patient_name": patient_name,
        "filename": filename,
        "file_path": None,
        "report_type": f"Diagnostic {sample_type.upper()} Panel",
        "source": source,
        "report_notes": f"Verified {sample_type.upper()} clinical laboratory test for centralized storage",
        "extracted_raw_text": raw_text,
        "analysis": analysis,
        "doctor_notes": []
    }
    report_id = records_store.save_report(report_data)
    saved = records_store.get_report(report_id)

    return {
        "success": True,
        "report_id": report_id,
        "token": saved.get("token"),
        "qr_url": f"/api/qr/{saved.get('token')}",
        "record": saved
    }

@app.get("/api/reports")
async def list_reports(
    patient_name: Optional[str] = None,
    report_type: Optional[str] = None,
    patient_uid: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    effective_uid = current_user.get("uid") if current_user.get("role") != "doctor" else patient_uid
    effective_name = patient_name or (current_user.get("name") if current_user.get("role") != "doctor" else None)
    return records_store.list_reports(patient_name=effective_name, report_type=report_type, patient_uid=effective_uid)

@app.get("/api/reports/{id_or_token}")
async def get_report_by_token_or_id(id_or_token: str):
    record = records_store.get_report_by_token(id_or_token)
    if not record:
        record = records_store.get_report(id_or_token)
    if not record:
        raise HTTPException(status_code=404, detail="Medical report not found with provided ID or QR Token")
    return record

@app.delete("/api/reports/{report_id}")
async def delete_report(report_id: str, current_user: dict = Depends(get_current_user)):
    record = records_store.get_report(report_id)
    if not record:
        raise HTTPException(status_code=404, detail="Report not found")
    rec_uid = record.get("patient_uid") or ""
    if current_user.get("role") != "doctor" and rec_uid and rec_uid != current_user.get("uid"):
        raise HTTPException(status_code=403, detail="Cannot delete another patient's report")
    success = records_store.delete_report(report_id)
    if not success:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"success": True, "message": "Report deleted from vault"}

@app.get("/api/qr/{token}")
async def get_qr_image(token: str):
    qr_bytes = records_store.generate_qr_code(token)
    return Response(content=qr_bytes, media_type="image/png")

@app.post("/api/reports/{report_id}/notes")
async def add_doctor_notes(report_id: str, req: DoctorNotesRequest, current_user: dict = Depends(get_current_user)):
    require_doctor(current_user)
    success = records_store.add_doctor_notes(
        report_id,
        req.doctor_name,
        req.notes,
        req.prescription,
        appointment_id=req.appointment_id,
    )
    if not success:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"message": "Doctor notes attached successfully", "report": records_store.get_report(report_id)}

@app.post("/api/voice/query")
async def process_voice_query(req: VoiceQueryRequest):
    verify_honeypot(req.bot_trap)
    report_context = None
    if req.report_id:
        record = records_store.get_report(req.report_id) or records_store.get_report_by_token(req.report_id)
        if record:
            report_context = record.get("analysis")
    
    result = await voice_pipeline.process_voice_query(req.query_text, report_context)
    return result

# ----------------- Layer 2: Patient-Doctor Ecosystem & Pairings -----------------

@app.get("/api/doctors")
async def list_doctors():
    return records_store.get_doctors()

@app.get("/api/doctors/{doc_id}")
async def get_doctor(doc_id: str):
    doc = records_store.get_doctor_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return doc

@app.post("/api/doctors/{doc_id}/schedule")
async def update_doctor_schedule(doc_id: str, req: ScheduleUpdateRequest, current_user: dict = Depends(get_current_user)):
    require_doctor(current_user)
    if current_user.get("doctor_id") and current_user.get("doctor_id") != doc_id:
        raise HTTPException(status_code=403, detail="Cannot edit another doctor's schedule")
    updated = records_store.update_doctor_schedule(doc_id, req.available_days, req.available_time, req.off_dates)
    if not updated:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {"success": True, "message": "Doctor schedule updated successfully", "doctor": updated}

@app.get("/api/doctors/{doc_id}/slots")
async def get_doctor_slots(doc_id: str, date: str):
    try:
        info = records_store.get_doctor_slots(doc_id, date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


    if not info:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return info

@app.post("/api/pairings")
async def create_pairing(req: PairingRequest, current_user: dict = Depends(get_current_user)):
    try:
        uid = current_user.get("uid") if current_user.get("role") != "doctor" else req.patient_uid
        pairing = records_store.create_pairing(req.patient_name, req.doctor_id, req.notes, patient_uid=uid)
        return {"success": True, "pairing": pairing}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.get("/api/pairings")
async def list_pairings(
    doctor_id: Optional[str] = None,
    patient_name: Optional[str] = None,
    patient_uid: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    effective_uid = current_user.get("uid") if current_user.get("role") != "doctor" else patient_uid
    return records_store.list_pairings(doctor_id, patient_name, patient_uid=effective_uid)

@app.post("/api/appointments")
async def book_appointment(req: AppointmentRequest, current_user: dict = Depends(get_current_user)):
    verify_honeypot(req.bot_trap)

    doctor = records_store.get_doctor_by_id(req.doctor_id)
    if not doctor:
        raise HTTPException(status_code=404, detail="Selected doctor not found")
    
    effective_uid = current_user.get("uid") if current_user.get("role") != "doctor" else (req.patient_uid or "")
    try:
        appt = records_store.book_appointment({
            "patient_uid": effective_uid,
            "patient_name": req.patient_name,
            "patient_phone": req.patient_phone,
            "doctor_id": req.doctor_id,
            "doctor_name": doctor["name"],
            "doctor_specialty": doctor["specialty"],
            "hospital": doctor.get("hospital", "MediSync Health"),
            "hospital_id": req.hospital_id or doctor.get("hospital_id", "hosp_1"),
            "date": req.date,
            "time": req.time,
            "reason": req.reason,
            "report_token": req.report_token
        })
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"message": "Appointment scheduled successfully", "appointment": appt}

@app.get("/api/appointments")
async def list_appointments(
    doctor_id: Optional[str] = None,
    patient_name: Optional[str] = None,
    hospital_id: Optional[str] = None,
    patient_uid: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    if current_user.get("role") == "doctor":
        effective_doc = doctor_id or current_user.get("doctor_id")
        return records_store.list_appointments(effective_doc, patient_name, hospital_id, patient_uid=patient_uid)
    return records_store.list_appointments(doctor_id, patient_name, hospital_id, patient_uid=current_user.get("uid"))

@app.post("/api/appointments/{appt_id}/status")
async def update_appointment_status(appt_id: str, req: StatusUpdateRequest, current_user: dict = Depends(get_current_user)):
    appt = records_store.get_appointment_by_id(appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.get("status") == "Completed":
        raise HTTPException(status_code=400, detail="Completed visits are finalized and their status cannot be changed.")
    if current_user.get("role") == "doctor":
        doc_id = current_user.get("doctor_id")
        if doc_id and appt.get("doctor_id") != doc_id:
            raise HTTPException(status_code=403, detail="Cannot update another doctor's appointment")
    else:
        if req.status != "Cancellation Requested":
            raise HTTPException(status_code=403, detail="Patients can only request cancellation")
        appt_uid = appt.get("patient_uid") or ""
        if appt_uid and appt_uid != current_user.get("uid"):
            raise HTTPException(status_code=403, detail="Cannot modify another patient's appointment")

    success = records_store.update_appointment_status(appt_id, req.status)
    if not success:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return {"message": f"Appointment status updated to {req.status}"}


# ----------------- Scoped 15-Min JWT Medical Data Share -----------------

@app.post("/api/appointments/{appt_id}/share-token")
async def create_appointment_share_token(appt_id: str, current_user: dict = Depends(get_current_user)):
    appt = records_store.get_appointment_by_id(appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.get("status") == "Completed":
        raise HTTPException(status_code=400, detail="Completed visits are finalized and their status cannot be changed.")
    appt_uid = appt.get("patient_uid") or ""
    if appt_uid and appt_uid != current_user.get("uid"):
        raise HTTPException(status_code=403, detail="Cannot share data for another patient's appointment")
    if appt.get("status") == "Cancelled":
        raise HTTPException(status_code=400, detail="Cannot share data for a cancelled appointment")

    jwt_token = create_share_token(
        {
            "scope": "appointment_share",
            "appointment_id": appt_id,
            "doctor_id": appt.get("doctor_id", ""),
            "doctor_name": appt.get("doctor_name", ""),
            "patient_uid": appt_uid or current_user.get("uid", ""),
            "patient_name": appt.get("patient_name") or current_user.get("name", ""),
        },
        expires_seconds=900,
    )
    return {
        "share_token": jwt_token,
        "expires_in_seconds": 900,
        "doctor_id": appt.get("doctor_id", ""),
        "doctor_name": appt.get("doctor_name", ""),
        "qr_payload": f"medisync://share?jwt={jwt_token}",
    }


@app.post("/api/reports/{report_id}/share-token")
async def create_report_share_token(report_id: str, current_user: dict = Depends(get_current_user)):
    report = records_store.get_report(report_id) or records_store.get_report_by_token(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    rec_uid = report.get("patient_uid") or ""
    if rec_uid and rec_uid != current_user.get("uid") and current_user.get("role") != "doctor":
        raise HTTPException(status_code=403, detail="Cannot share another patient's report")

    jwt_token = create_share_token(
        {
            "scope": "single_report",
            "report_id": report["id"],
            "patient_uid": rec_uid or current_user.get("uid", ""),
            "patient_name": report.get("patient_name") or current_user.get("name", ""),
        },
        expires_seconds=900,
    )
    return {
        "share_token": jwt_token,
        "expires_in_seconds": 900,
        "report_id": report["id"],
        "qr_payload": f"medisync://share?jwt={jwt_token}",
    }


@app.post("/api/share/redeem")
async def redeem_share_token(req: ShareRedeemRequest, current_user: dict = Depends(get_current_user)):
    require_doctor(current_user)
    raw = req.token.strip()
    if "jwt=" in raw:
        raw = raw.split("jwt=", 1)[1].split("&", 1)[0].strip()
    claims = verify_access_token(raw)
    scope = claims.get("scope")

    if scope == "appointment_share":
        target_doc_id = claims.get("doctor_id", "")
        caller_doc_id = current_user.get("doctor_id")
        if caller_doc_id and target_doc_id and caller_doc_id != target_doc_id:
            raise HTTPException(
                status_code=403,
                detail="This 15-minute pass is restricted to the designated appointment doctor.",
            )
        patient_uid = claims.get("patient_uid", "")
        patient_name = claims.get("patient_name", "")
        medical_profile = records_store.get_medical_profile(patient_uid) if patient_uid else None
        reports = records_store.list_reports(
            patient_uid=patient_uid if patient_uid else None,
            patient_name=patient_name if patient_name else None,
        )
        return {
            "scope": "appointment_share",
            "patient_name": patient_name,
            "patient_uid": patient_uid,
            "appointment_id": claims.get("appointment_id"),
            "doctor_id": target_doc_id,
            "medical_profile": medical_profile,
            "reports": reports,
        }

    if scope == "single_report":
        report = records_store.get_report(claims.get("report_id", ""))
        if not report:
            raise HTTPException(status_code=404, detail="Shared report no longer exists")
        return {
            "scope": "single_report",
            "patient_name": claims.get("patient_name") or report.get("patient_name", ""),
            "report": report,
        }

    raise HTTPException(status_code=400, detail="Unsupported share token scope")

# ----------------- Layer 3: Hospital Administration Client -----------------

@app.get("/api/hospitals")
async def list_hospitals():
    return records_store.get_hospitals()

@app.get("/api/hospitals/{hospital_id}")
async def get_hospital(hospital_id: str):
    hosp = records_store.get_hospital_by_id(hospital_id)
    if not hosp:
        raise HTTPException(status_code=404, detail="Hospital not found")
    return hosp

@app.post("/api/hospitals/{hospital_id}/pair")
async def pair_with_hospital(hospital_id: str, req: HospitalPairRequest, current_user: dict = Depends(get_current_user)):
    try:
        uid = current_user.get("uid") if current_user.get("role") != "doctor" else req.patient_uid
        pairing = records_store.pair_patient_with_hospital(req.patient_name, hospital_id, patient_uid=uid)
        return {"success": True, "pairing": pairing}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.get("/api/hospital-pairings")
async def list_hospital_pairings(
    patient_name: Optional[str] = None,
    patient_uid: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    effective_uid = current_user.get("uid") if current_user.get("role") != "doctor" else patient_uid
    return records_store.list_hospital_pairings(patient_name, patient_uid=effective_uid)

@app.post("/api/hospitals/{hospital_id}/reports/deliver")
async def deliver_hospital_report(hospital_id: str, req: HospitalDeliverReportRequest):
    """
    Hospital Lab pushes an official clinical report directly to the patient's centralized vault.
    """
    hosp = records_store.get_hospital_by_id(hospital_id)
    if not hosp:
        raise HTTPException(status_code=404, detail="Hospital not found")

    res = await inject_sample_report(
        sample_type=req.sample_type,
        patient_name=req.patient_name,
        source=f"Official Diagnostic Delivery from {hosp['name']}"
    )
    return {
        "success": True,
        "message": f"Official {req.sample_type.upper()} report delivered to {req.patient_name}'s vault",
        "record": res.get("record"),
        "report_id": res.get("report_id")
    }

@app.get("/api/hospitals/{hospital_id}/analytics")
async def get_hospital_analytics(hospital_id: str):
    return records_store.get_hospital_analytics(hospital_id)

@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "medisync-server",
        "version": "2.5.0",
        "database": records_store.backend_name
    }

@app.get("/")
async def api_root():
    return {
        "service": "MediSync Medical Ecosystem API",
        "version": "2.5.0",
        "status": "online",
        "docs": "/docs",
        "health": "/health"
    }
