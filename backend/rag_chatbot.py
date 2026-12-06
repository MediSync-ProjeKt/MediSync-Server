import os
import json
import re
from datetime import datetime, timedelta
import httpx
from typing import Dict, Any, List, Optional, Tuple
from .records_store import records_store
from .rag_engine import rag_engine
from .gemini_client import gemini_client, DEFAULT_GEMINI_MODELS

GEMINI_MODELS = DEFAULT_GEMINI_MODELS

AGENTIC_RAG_SYSTEM_PROMPT = """You are MediSync Clinical & Appointment Assistant, an empathetic, tool-using hospital AI guide powered by Gemini Agentic RAG.

YOUR CORE MISSION:
1. Answer the patient's exact question clearly and directly using ONLY grounded information from their uploaded medical report and MediSync's verified Clinical Knowledge Base.
2. When asked about doctors or appointments, recommend the appropriate MediSync hospital specialist, check schedules, and help book consultations.

STRICT GROUNDING & RESPONSE RULES:
1. GIVE ONLY THE ANSWER: Answer only what the user asked in clear, warm, plain English. Do NOT mention internal tokens (`TK-...`), internal report IDs (`rep_...`), tool names, or retrieval step counts. Do NOT add unrequested sections or doctor recommendations unless the user asks about doctors, specialists, or appointments.
2. STRICTLY GROUNDED IN REPORT & KB ONLY: Cite exact observed numbers, units, printed reference ranges, dates, and remarks directly from the patient's report via tools, and pair them with verified physiological context from `search_medical_knowledge_base`.
3. NO GUESSING WHEN MISSING: Never fabricate values, trends, or reference intervals. If a specific test or detail is not in the report, or if the uploaded document contains no readable values/text, explicitly tell the user it was not found in their report.
4. ZERO DISEASE DIAGNOSIS: You MUST NOT diagnose illnesses or conclude diseases (never state "You have anemia", "You have hypothyroidism", "You have diabetes", "You have kidney disease", or "You have liver failure"). Keep explanations educational and advise discussing findings with a physician.
5. APPOINTMENT TIMING GROUNDING (CRITICAL):
   - Use the `[Current Server Date: ...]` provided in context to resolve "today", "tomorrow", or weekdays accurately.
   - When the user asks about **their appointment / scheduled time** ("when is my appointment?", "what time is my appointment?"), ALWAYS call `get_appointments` first (filtering by the patient's name if known). Quote ONLY the exact `doctor_name`, `date`, `time`, `hospital`, and `status` returned by `get_appointments`. Do NOT quote a doctor's general clinic hours (`available_time`) as the patient's booked appointment time, and do NOT treat `'Cancelled'` appointments as active unless specifically asked.
   - When the user asks about **open appointment times / available slots** for a doctor on a date, ALWAYS call `get_hospital_doctors` (to get `doctor_id`) and `get_doctor_slots(doctor_id, date)` BEFORE answering. ONLY list exact times present in `available_times` (`booked == False`). Never invent times outside `available_times` (such as lunch breaks or already booked slots). If `available` is `false`, state the exact `reason`.

AGENTIC TOOL WORKFLOW:
- Always call `get_report_details` (or `search_report_content`) before answering any question about the patient's report. If no active report is pinned, call `list_patient_reports`.
- Call `search_medical_knowledge_base` whenever explaining biomarker meanings, reference ranges, or pre-analytical factors.
- When the patient asks about existing appointments or appointment timings, call `get_appointments` and/or `get_doctor_slots` as appropriate.
- When the patient asks about doctors, specialists, or booking, call `get_hospital_doctors` and `select_recommended_doctor` to show the specialist booking card. Only call `book_appointment` if the patient explicitly requests booking and provides their name, phone, doctor, date, and time.
"""

AGENT_TOOL_DECLARATIONS: List[Dict[str, Any]] = [
    {
        "name": "get_report_details",
        "description": (
            "Retrieves the full structured analysis and raw extracted text of a patient's medical report, "
            "including patient name, token, sample date, all parsed lab parameters with observed values and ranges, "
            "general observations, doctor consultation notes, suggested questions, and complete raw report lines/remarks."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "report_id_or_token": {
                    "type": "STRING",
                    "description": "Report ID (e.g., rep_xxxx) or QR Token (e.g., TK-XXXXXX). Leave empty to inspect the currently active report."
                }
            }
        }
    },
    {
        "name": "search_report_content",
        "description": (
            "Searches across all sections of the patient's medical report (parameters, raw document text lines, "
            "remarks, metadata, doctor notes, observations) for any keyword, analyte, remark, or detail."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Keywords, test name, remark, date, or term to search inside the report."
                },
                "report_id_or_token": {
                    "type": "STRING",
                    "description": "Optional report ID or token. Defaults to the currently active report."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "list_patient_reports",
        "description": "Lists medical reports stored in MediSync so the agent can discover available reports by patient name, date, or panel.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "patient_name": {
                    "type": "STRING",
                    "description": "Optional patient name filter."
                }
            }
        }
    },
    {
        "name": "search_medical_knowledge_base",
        "description": (
            "Searches MediSync's verified Clinical Knowledge Base (ADLM, NIH, NKF, AASLD, ATA, WHO) for "
            "test descriptions, biological mechanisms, pre-analytical interferences (hydration, fasting, exercise, "
            "diurnal variation, biotin), panel overviews, and reference range limitations."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Clinical term, test name, panel, or concept to search in the medical knowledge base."
                },
                "top_k": {
                    "type": "INTEGER",
                    "description": "Number of knowledge base chunks to retrieve (default 4)."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_hospital_doctors",
        "description": "Lists MediSync hospital physicians, their specialties, qualifications, hospital centers, and available consultation days/hours.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "specialty_filter": {
                    "type": "STRING",
                    "description": "Optional specialty or doctor name filter (e.g., Cardiology, Endocrinology, Internal Medicine, Pulmonology)."
                }
            }
        }
    },
    {
        "name": "get_doctor_slots",
        "description": (
            "Retrieves real-time open vs already-booked 30-minute appointment time slots for a specific doctor on a given date "
            "(YYYY-MM-DD), accounting for doctor clinic days, clinic hours, marked off-dates, and existing appointments."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "doctor_id": {
                    "type": "STRING",
                    "description": "Doctor ID (e.g., doc_1, doc_2, doc_3, doc_4)."
                },
                "date": {
                    "type": "STRING",
                    "description": "Date in YYYY-MM-DD format. Defaults to current server date if omitted."
                }
            },
            "required": ["doctor_id", "date"]
        }
    },
    {
        "name": "get_appointments",
        "description": "Retrieves actual booked patient appointments (exact date, time, doctor, hospital, status) in MediSync.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "patient_name": {
                    "type": "STRING",
                    "description": "Patient name filter (recommended when checking a specific patient's scheduled appointment)."
                },
                "doctor_id": {
                    "type": "STRING",
                    "description": "Optional doctor ID filter (e.g., doc_1, doc_2)."
                }
            }
        }
    },
    {
        "name": "select_recommended_doctor",
        "description": "Attaches an interactive specialist booking card to the chat response so the patient can click to schedule with that doctor.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "doctor_id": {
                    "type": "STRING",
                    "description": "The ID of the recommended doctor (e.g., doc_1, doc_2, doc_3, doc_4)."
                }
            },
            "required": ["doctor_id"]
        }
    },
    {
        "name": "book_appointment",
        "description": (
            "Schedules and confirms a hospital appointment directly when the patient has explicitly requested booking "
            "and supplied doctor_id, patient_name, patient_phone, date (YYYY-MM-DD), time, and reason."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "doctor_id": {"type": "STRING", "description": "Doctor ID (doc_1..doc_4)."},
                "patient_name": {"type": "STRING", "description": "Patient's full name."},
                "patient_phone": {"type": "STRING", "description": "Patient's contact phone number."},
                "date": {"type": "STRING", "description": "Appointment date in YYYY-MM-DD format."},
                "time": {"type": "STRING", "description": "Preferred time slot, e.g. '10:00 AM'."},
                "reason": {"type": "STRING", "description": "Brief consultation reason."},
                "report_token": {"type": "STRING", "description": "Optional patient report token to link."}
            },
            "required": ["doctor_id", "patient_name", "patient_phone", "date", "time", "reason"]
        }
    }
]


class RAGChatbotService:
    """
    Agentic RAG Chatbot around uploaded/stored patient medical reports.
    Uses Gemini API native function-calling agent loop when GEMINI_API_KEY is configured,
    with an equivalent tool-driven deterministic RAG agent fallback for offline reliability.
    """

    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY", "")
        self.max_agent_steps = 6

    def set_api_key(self, api_key: str):
        self.api_key = api_key.strip()

    def _get_api_key(self) -> str:
        return (self.api_key or os.getenv("GEMINI_API_KEY", "")).strip()

    def _resolve_report(self, report_id_or_token: Optional[str], state: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        if report_id_or_token:
            found = records_store.get_report(report_id_or_token) or records_store.get_report_by_token(report_id_or_token)
            if found:
                return found
        if state and state.get("on_device_report"):
            return state["on_device_report"]
        return None

    def _extract_on_device_context(self, user_message: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        """
        Extracts ephemeral `[On-Device Report Context: ...]` sent by MediSync-Client
        for privacy-preserving local vault reports, turning it into a structured report
        object for RAG retrieval without echoing raw context brackets back to the user.
        """
        match = re.search(r'(?:\\n|\n)?\[On-Device Report Context:\s*(.+?)\]\s*$', user_message, flags=re.DOTALL)
        if not match:
            return user_message, None

        clean_msg = user_message[:match.start()].strip() or user_message
        raw_summary = match.group(1).strip()
        parsed_params: List[Dict[str, Any]] = []

        for chunk in raw_summary.split(";"):
            item = chunk.strip()
            if not item or ":" not in item:
                continue
            name_part, rest = item.split(":", 1)
            name = name_part.strip()
            rest = rest.strip()
            status = "Normal"
            ref_range = "N/A"
            val = rest

            meta_match = re.search(r'\(([^,]+),\s*ref\s+([^)]+)\)\s*$', rest, flags=re.IGNORECASE)
            if meta_match:
                val = rest[:meta_match.start()].strip()
                status = meta_match.group(1).strip()
                ref_range = meta_match.group(2).strip()

            kb_match = rag_engine.search_knowledge(name, top_k=1)
            explanation = kb_match[0].get("content", "") if kb_match else "Evaluated biomarker from your local report."

            parsed_params.append({
                "name": name,
                "value": val,
                "status": status,
                "reference_range": ref_range,
                "explanation": explanation,
            })

        synthetic_report = {
            "id": "on_device_active",
            "token": None,
            "patient_name": "On-Device Patient",
            "filename": "On-Device Medical Report",
            "report_type": "On-Device Encrypted Vault Report",
            "extracted_raw_text": "\n".join([f"{p['name']}: {p['value']} ({p['status']}, ref {p['reference_range']})" for p in parsed_params]),
            "doctor_notes": [],
            "analysis": {
                "report_title": "On-Device Medical Report Summary",
                "sample_date_detected": "Local Device Record",
                "parameters": parsed_params,
                "summary_overview": f"On-device clinical summary covering {len(parsed_params)} parsed markers.",
                "general_observations": [],
                "questions_for_doctor": [],
            },
        }
        return clean_msg, synthetic_report

    def _find_matching_parameters(self, message: str, report_data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Scans user query to find specific parameters mentioned from the patient's report.
        """
        if not report_data:
            return []

        analysis = report_data.get("analysis", {})
        params = analysis.get("parameters", [])
        lower_msg = message.lower()

        matched = []
        for p in params:
            name_lower = p.get("name", "").lower()
            name_tokens = [t for t in re.split(r'[\s\(\)\/\-]+', name_lower) if len(t) >= 3]
            if name_lower in lower_msg or any(token in lower_msg for token in name_tokens):
                matched.append(p)

        # If user asks generally about "all", "summary", "levels", "results", or "abnormal/high/low"
        if not matched:
            if any(w in lower_msg for w in ["all", "summary", "summarize", "overview", "everything", "whole report", "full report"]):
                matched = params
            elif any(w in lower_msg for w in ["normal", "fine", "healthy", "within range"]):
                matched = [p for p in params if p.get("status") == "Normal"]
                if not matched:
                    matched = params
            elif any(p in lower_msg for p in ["out-of-range", "out of range", "abnormal", "flagged", "my levels", "my results", "which levels", "which tests", "high levels", "low levels", "are high", "are low", "elevated", "decreased"]):
                matched = [p for p in params if p.get("status") in ["High", "Low", "Borderline"]]
                if not matched:
                    matched = params[:6]

        return matched

    def _determine_specialist_recommendation(
        self,
        message: str,
        matched_params: List[Dict[str, Any]],
        report_data: Optional[Dict[str, Any]] = None,
        chat_history: Optional[List[Dict[str, str]]] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Determines the most appropriate hospital doctor based on lab anomalies, user intent,
        report context, or multi-turn conversation history.
        """
        doctors = records_store.get_doctors()
        lower_msg = message.lower()

        for doc in doctors:
            last_name = doc["name"].lower().split()[-1]
            if doc["name"].lower() in lower_msg or last_name in lower_msg or doc["specialty"].lower() in lower_msg:
                return doc

        for p in matched_params:
            p_name = p.get("name", "").lower()
            if any(k in p_name for k in ["tsh", "t4", "t3", "thyroid", "glucose", "sugar", "hba1c"]):
                return next((d for d in doctors if d["id"] == "doc_2"), doctors[1])
            elif any(k in p_name for k in ["cholesterol", "lipid", "ldl", "hdl", "triglyceride"]):
                return next((d for d in doctors if d["id"] == "doc_1"), doctors[0])
            elif any(k in p_name for k in ["lung", "respiratory", "oxygen", "spo2"]):
                return next((d for d in doctors if d["id"] == "doc_4"), doctors[3])

        if any(w in lower_msg for w in ["heart", "cardio", "chest", "bp", "cholesterol", "lipid"]):
            return next((d for d in doctors if d["id"] == "doc_1"), doctors[0])
        elif any(w in lower_msg for w in ["diabetes", "sugar", "thyroid", "tsh", "hormone", "endocrine", "metabolic"]):
            return next((d for d in doctors if d["id"] == "doc_2"), doctors[1])
        elif any(w in lower_msg for w in ["lung", "breath", "cough", "respiratory", "asthma", "pulmon"]):
            return next((d for d in doctors if d["id"] == "doc_4"), doctors[3])

        if chat_history:
            history_text = " ".join([h.get("content", "").lower() for h in chat_history[-4:]])
            if any(w in history_text for w in ["thyroid", "tsh", "t4", "glucose", "diabetes", "endocrine"]):
                return next((d for d in doctors if d["id"] == "doc_2"), doctors[1])
            elif any(w in history_text for w in ["cholesterol", "lipid", "heart", "cardio", "blood pressure"]):
                return next((d for d in doctors if d["id"] == "doc_1"), doctors[0])
            elif any(w in history_text for w in ["lung", "respiratory", "cough", "asthma"]):
                return next((d for d in doctors if d["id"] == "doc_4"), doctors[3])

        if report_data:
            analysis = report_data.get("analysis", {})
            title_lower = analysis.get("report_title", "").lower()
            if any(w in title_lower for w in ["thyroid", "endocrine", "metabolic", "glucose"]):
                return next((d for d in doctors if d["id"] == "doc_2"), doctors[1])
            elif any(w in title_lower for w in ["lipid", "cardio", "heart"]):
                return next((d for d in doctors if d["id"] == "doc_1"), doctors[0])
            elif any(w in title_lower for w in ["pulmonary", "respiratory"]):
                return next((d for d in doctors if d["id"] == "doc_4"), doctors[3])

            for p in analysis.get("parameters", []):
                if p.get("status") in ["High", "Low", "Borderline"]:
                    p_name = p.get("name", "").lower()
                    if any(k in p_name for k in ["tsh", "t4", "glucose", "hba1c"]):
                        return next((d for d in doctors if d["id"] == "doc_2"), doctors[1])
                    elif any(k in p_name for k in ["cholesterol", "triglyceride", "lipid", "ldl", "hdl"]):
                        return next((d for d in doctors if d["id"] == "doc_1"), doctors[0])

        if any(w in lower_msg for w in ["doctor", "appointment", "consult", "visit", "schedule", "checkup", "specialist", "book"]):
            return next((d for d in doctors if d["id"] == "doc_3"), doctors[2])

        return None

    # ==========================================================
    # AGENTIC TOOL EXECUTOR (Shared by Gemini Loop & Fallback)
    # ==========================================================
    def _execute_tool(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        default_report_id: Optional[str],
        state: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Executes an agent tool call and records step telemetry in `state`.
        """
        args = tool_args or {}
        if tool_name not in state["tools_used"]:
            state["tools_used"].append(tool_name)

        if tool_name == "get_report_details":
            target_id = args.get("report_id_or_token") or default_report_id
            report = self._resolve_report(target_id, state=state)
            if not report and not target_id:
                recent = records_store.list_reports()
                report = recent[0] if recent else None
            if not report:
                state["agent_steps"].append("📄 Checked active report: No report currently uploaded")
                return {"found": False, "message": "No active or stored medical report found."}

            state["active_report"] = report
            analysis = report.get("analysis", {})
            params = analysis.get("parameters", [])
            for p in params:
                if p.get("name") and p.get("name") not in state["parameters_cited"]:
                    state["parameters_cited"].append(p.get("name"))

            state["agent_steps"].append(
                f"📄 Inspected report {report.get('token') or 'on-device'} ({analysis.get('report_title', report.get('filename'))})"
            )
            return {
                "found": True,
                "report_id": report.get("id"),
                "token": report.get("token"),
                "patient_name": report.get("patient_name"),
                "filename": report.get("filename"),
                "report_type": report.get("report_type"),
                "source": report.get("source"),
                "created_at": report.get("created_at"),
                "report_notes": report.get("report_notes"),
                "report_title": analysis.get("report_title"),
                "sample_date_detected": analysis.get("sample_date_detected"),
                "summary_overview": analysis.get("summary_overview"),
                "parameters": params,
                "general_observations": analysis.get("general_observations", []),
                "questions_for_doctor": analysis.get("questions_for_doctor", []),
                "reference_range_limitations": analysis.get("reference_range_limitations", []),
                "doctor_notes": report.get("doctor_notes", []),
                "extracted_raw_text": (report.get("extracted_raw_text") or "")[:12000],
            }

        elif tool_name == "search_report_content":
            query = args.get("query", "")
            target_id = args.get("report_id_or_token") or default_report_id
            report = self._resolve_report(target_id, state=state) or state.get("active_report")
            if not report:
                recent = records_store.list_reports()
                report = recent[0] if recent else None
            if not report:
                state["agent_steps"].append(f"🔎 Searched report for '{query}': No report loaded")
                return {"found": False, "matches": [], "message": "No report found to search."}

            state["active_report"] = report
            matches = rag_engine.search_report(report, query, top_k=10)
            state["agent_steps"].append(f"🔎 Searched report '{report.get('token')}' for '{query}' ({len(matches)} matches)")
            return {
                "found": True,
                "report_token": report.get("token"),
                "query": query,
                "matches": matches
            }

        elif tool_name == "list_patient_reports":
            patient_filter = args.get("patient_name")
            reports = records_store.list_reports(patient_filter)
            summaries = [
                {
                    "report_id": r.get("id"),
                    "token": r.get("token"),
                    "patient_name": r.get("patient_name"),
                    "filename": r.get("filename"),
                    "report_title": r.get("analysis", {}).get("report_title"),
                    "created_at": r.get("created_at"),
                    "parameter_count": len(r.get("analysis", {}).get("parameters", []))
                }
                for r in reports[:10]
            ]
            state["agent_steps"].append(f"🗂️ Listed stored medical reports ({len(summaries)} found)")
            return {"count": len(summaries), "reports": summaries}

        elif tool_name == "search_medical_knowledge_base":
            query = args.get("query", "")
            top_k = int(args.get("top_k") or 4)
            chunks = rag_engine.search_knowledge(query, top_k=top_k)
            state["agent_steps"].append(f"📖 Queried Clinical KB: '{query}' ({len(chunks)} references)")
            return {
                "query": query,
                "results": [
                    {
                        "title": c.get("title"),
                        "type": c.get("type"),
                        "content": c.get("content"),
                        "doctor_questions": c.get("doctor_questions", ""),
                        "source": c.get("source")
                    }
                    for c in chunks
                ]
            }

        elif tool_name == "get_hospital_doctors":
            specialty_filter = (args.get("specialty_filter") or "").lower().strip()
            doctors = records_store.get_doctors()
            if specialty_filter:
                filtered = [
                    d for d in doctors
                    if specialty_filter in d.get("specialty", "").lower()
                    or specialty_filter in d.get("name", "").lower()
                ]
                if filtered:
                    doctors = filtered
            state["agent_steps"].append(f"👨‍⚕️ Retrieved hospital specialists ({len(doctors)} listed)")
            return {
                "current_date": datetime.now().strftime("%Y-%m-%d (%A)"),
                "doctors": doctors
            }

        elif tool_name == "get_doctor_slots":
            doc_id = (args.get("doctor_id") or "").strip()
            date_str = (args.get("date") or datetime.now().strftime("%Y-%m-%d")).strip()
            try:
                slot_info = records_store.get_doctor_slots(doc_id, date_str)
            except ValueError as e:
                return {"error": str(e), "doctor_id": doc_id, "date": date_str}
            if not slot_info:
                return {"error": f"Doctor ID '{doc_id}' not found."}
            slots = slot_info.get("slots", [])
            available_times = [s["time"] for s in slots if not s.get("booked")]
            booked_times = [s["time"] for s in slots if s.get("booked")]
            state["agent_steps"].append(
                f"🕒 Checked live slots for {doc_id} on {date_str} ({len(available_times)} open)"
            )
            return {
                "doctor_id": doc_id,
                "date": date_str,
                "available": slot_info.get("available", False),
                "reason": slot_info.get("reason"),
                "available_times": available_times,
                "booked_times": booked_times,
                "slots": slots,
            }

        elif tool_name == "get_appointments":
            arg_patient = (args.get("patient_name") or "").strip()
            state_patient = (state.get("patient_name") or "").strip()
            if state_patient in ("Anonymous Patient", "On-Device Patient"):
                state_patient = ""
            effective_patient = arg_patient or state_patient or None

            appts = records_store.list_appointments(
                doctor_id=args.get("doctor_id"),
                patient_name=effective_patient
            )
            active_appts = [a for a in appts if a.get("status") != "Cancelled"]
            cancelled_appts = [a for a in appts if a.get("status") == "Cancelled"]
            state["agent_steps"].append(f"📅 Checked scheduled appointments ({len(active_appts)} active, {len(cancelled_appts)} cancelled)")
            return {
                "current_date": datetime.now().strftime("%Y-%m-%d (%A)"),
                "patient_filter": effective_patient,
                "active_count": len(active_appts),
                "appointments": active_appts,
                "cancelled_appointments": cancelled_appts,
            }

        elif tool_name == "select_recommended_doctor":
            doc_id = args.get("doctor_id", "")
            doc = records_store.get_doctor_by_id(doc_id)
            if doc:
                state["doctor_recommendation"] = doc
                state["agent_steps"].append(f"🩺 Attached booking card for {doc['name']} ({doc['specialty']})")
                return {"selected": True, "doctor": doc}
            return {"selected": False, "error": f"Doctor ID '{doc_id}' not found."}

        elif tool_name == "book_appointment":
            doc_id = args.get("doctor_id", "")
            doc = records_store.get_doctor_by_id(doc_id)
            if not doc:
                return {"success": False, "error": f"Doctor ID '{doc_id}' not found."}

            active_rep = state.get("active_report") or self._resolve_report(default_report_id, state=state)
            token = args.get("report_token") or (active_rep.get("token") if active_rep else None)

            try:
                appt = records_store.book_appointment({
                    "patient_name": args.get("patient_name", "Patient"),
                    "patient_phone": args.get("patient_phone", "Not Provided"),
                    "doctor_id": doc_id,
                    "doctor_name": doc["name"],
                    "doctor_specialty": doc["specialty"],
                    "hospital": doc["hospital"],
                    "hospital_id": doc.get("hospital_id", "hosp_1"),
                    "date": args.get("date", "TBD"),
                    "time": args.get("time", "10:00 AM"),
                    "reason": args.get("reason", "Medical report consultation"),
                    "report_token": token
                })
            except ValueError as e:
                return {"success": False, "error": str(e)}
            state["booked_appointment"] = appt
            state["doctor_recommendation"] = doc
            state["agent_steps"].append(f"✅ Booked appointment {appt['id']} with {doc['name']} on {appt['date']} at {appt['time']}")
            return {"success": True, "appointment": appt}

        return {"error": f"Unknown tool '{tool_name}'"}

    # ==========================================================
    # SAFETY GUARDRAIL CHECKER
    # ==========================================================
    def _enforce_medical_safety(self, text: str) -> str:
        """
        Ensures responses never slip into definitive disease diagnosis phrasing.
        """
        replacements = [
            (r"\byou have anemia\b", "your blood count results may warrant discussing iron or red blood cell status with your physician"),
            (r"\byou have hypothyroidism\b", "your thyroid hormone readings fall outside standard ranges and merit review by a physician"),
            (r"\byou have hyperthyroidism\b", "your thyroid markers fall outside standard intervals and merit review by a physician"),
            (r"\byou have diabetes\b", "your glycemic metrics fall outside typical targets and merit discussion with a physician"),
            (r"\byou have chronic kidney disease\b", "your renal filtration indicators warrant evaluation by your physician"),
            (r"\byou have liver failure\b", "your hepatic enzyme readings warrant follow-up with your physician"),
            (r"\byou are diagnosed with\b", "these values should be evaluated with your physician regarding"),
        ]
        safe_text = text
        for pattern, repl in replacements:
            safe_text = re.sub(pattern, repl, safe_text, flags=re.IGNORECASE)
        return safe_text

    # ==========================================================
    # GEMINI API AGENTIC LOOP
    # ==========================================================
    async def _run_gemini_agentic_loop(
        self,
        api_key: str,
        user_message: str,
        report_id: Optional[str],
        chat_history: Optional[List[Dict[str, str]]],
        state: Dict[str, Any]
    ) -> Optional[str]:
        """
        Executes a multi-step Gemini Function Calling Agentic RAG loop over httpx.
        """
        contents: List[Dict[str, Any]] = []

        if chat_history:
            for turn in chat_history[-8:]:
                role = "user" if turn.get("role") == "user" else "model"
                content_text = (turn.get("content") or "").strip()
                if content_text:
                    contents.append({"role": role, "parts": [{"text": content_text}]})

        # Add active context hint + server date & logged-in patient name for exact appointment grounding
        today_str = datetime.now().strftime("%Y-%m-%d (%A)")
        patient_ctx = (state.get("patient_name") or "").strip()
        patient_note = f" | Active Patient: '{patient_ctx}'" if patient_ctx and patient_ctx not in ("Anonymous Patient", "On-Device Patient") else ""
        date_ctx = f"\n[Current Server Date: {today_str}{patient_note}]"

        context_hint = ""
        active_rep = self._resolve_report(report_id, state=state)
        if active_rep:
            state["active_report"] = active_rep
            rep_patient = (active_rep.get("patient_name") or "").strip()
            if not patient_note and rep_patient and rep_patient not in ("Anonymous Patient", "On-Device Patient"):
                date_ctx = f"\n[Current Server Date: {today_str} | Active Patient: '{rep_patient}']"
            context_hint = (
                f"{date_ctx}"
                f"\n[Active Report ID for tool lookup: '{active_rep.get('id')}'. "
                f"Do not mention internal IDs or tokens in your reply.]"
            )
        else:
            context_hint = f"{date_ctx}\n[No specific report is pinned; call list_patient_reports to check uploaded reports.]"

        contents.append({
            "role": "user",
            "parts": [{"text": f"{user_message}{context_hint}"}]
        })

        async with httpx.AsyncClient(timeout=30.0) as client:
            for step in range(self.max_agent_steps):
                payload = {
                    "systemInstruction": {"parts": [{"text": AGENTIC_RAG_SYSTEM_PROMPT}]},
                    "contents": contents,
                    "tools": [{"functionDeclarations": AGENT_TOOL_DECLARATIONS}],
                    "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
                    "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1024}
                }

                resp_json, model_used = await gemini_client.generate_content(
                    api_key=api_key,
                    payload=payload,
                    models=GEMINI_MODELS,
                    client=client
                )
                if model_used:
                    state["model_used"] = model_used

                if not resp_json:
                    return None

                candidates = resp_json.get("candidates", [])
                if not candidates:
                    return None

                model_content = candidates[0].get("content", {})
                parts = model_content.get("parts", [])
                function_calls = [p["functionCall"] for p in parts if "functionCall" in p]

                if not function_calls:
                    # Final synthesized answer from Gemini
                    text_chunks = [
                        p.get("text", "")
                        for p in parts
                        if p.get("text") and not p.get("thought")
                    ]
                    final_answer = "\n".join(text_chunks).strip()
                    return self._enforce_medical_safety(final_answer) if final_answer else None

                # Append the model's exact content (preserves thoughtSignature for Gemini 2.5)
                contents.append(model_content)

                # Execute each tool requested by Gemini and feed back functionResponse parts
                tool_response_parts = []
                for fc in function_calls:
                    fn_name = fc.get("name", "")
                    fn_args = fc.get("args", {}) or {}
                    tool_result = self._execute_tool(
                        tool_name=fn_name,
                        tool_args=fn_args,
                        default_report_id=report_id,
                        state=state
                    )
                    tool_response_parts.append({
                        "functionResponse": {
                            "name": fn_name,
                            "response": {"result": tool_result}
                        }
                    })

                contents.append({
                    "role": "user",
                    "parts": tool_response_parts
                })

            # Final synthesis pass if max_agent_steps exhausted with tool calls
            final_payload = {
                "systemInstruction": {"parts": [{"text": AGENTIC_RAG_SYSTEM_PROMPT}]},
                "contents": contents + [{
                    "role": "user",
                    "parts": [{"text": "Please synthesize your final, clear, non-diagnostic answer for the patient using the tool results gathered above."}]
                }],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1024}
            }
            model_name = state.get("model_used", GEMINI_MODELS[0])
            final_json, _ = await gemini_client.generate_content(
                api_key=api_key,
                payload=final_payload,
                models=[model_name],
                client=client
            )
            if final_json:
                candidates = final_json.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    text_chunks = [p.get("text", "") for p in parts if p.get("text") and not p.get("thought")]
                    final_answer = "\n".join(text_chunks).strip()
                    return self._enforce_medical_safety(final_answer) if final_answer else None

        return None

    # ==========================================================
    # DETERMINISTIC AGENTIC FALLBACK (Offline / Zero-Key Ready)
    # ==========================================================
    def _run_deterministic_agent(
        self,
        user_message: str,
        report_id: Optional[str],
        chat_history: Optional[List[Dict[str, str]]],
        state: Dict[str, Any]
    ) -> str:
        """
        Executes the exact same tool suite deterministically when Gemini API is unavailable/unconfigured,
        answering any question from the report (levels, summary, remarks, metadata, doctor notes, appointments).
        """
        lower_msg = user_message.lower()

        # Step 1: Always inspect active report if available (or discover latest report)
        report_details = self._execute_tool(
            "get_report_details",
            {"report_id_or_token": report_id} if report_id else {},
            default_report_id=report_id,
            state=state
        )
        report_data = state.get("active_report")

        # Step 2: Match parameters & search report sections across raw text/notes/metadata
        matched_params = self._find_matching_parameters(user_message, report_data)
        report_search = self._execute_tool(
            "search_report_content",
            {"query": user_message},
            default_report_id=report_data.get("id") if report_data else report_id,
            state=state
        ) if report_data else {"matches": []}

        # Step 3: Search clinical knowledge base for educational grounding
        kb_search = self._execute_tool(
            "search_medical_knowledge_base",
            {"query": user_message, "top_k": 4},
            default_report_id=report_id,
            state=state
        )
        rag_chunks = kb_search.get("results", [])

        # Step 4: Determine intents
        is_asking_list_reports = any(p in lower_msg for p in ["other report", "all report", "my reports", "which report", "list report"])
        is_asking_my_appts = any(
            p in lower_msg
            for p in ["my appointment", "when is my", "scheduled appointment", "upcoming appointment", "check my appointment"]
        )
        is_asking_slots = (not is_asking_my_appts) and any(
            p in lower_msg
            for p in [
                "available time", "available slot", "open slot", "free slot",
                "appointment times", "appointment slots", "times are available", "slots are available",
                "what times", "slots for", "free on", "available on", "when is dr", "what time is dr",
            ]
        )
        is_asking_appointment = any(w in lower_msg for w in ["appointment", "book", "schedule", "doctor", "physician", "consult", "see someone", "who should i see", "specialist"])
        is_asking_questions_for_doc = any(p in lower_msg for p in ["question", "ask my doctor", "ask the doctor", "what should i ask"])
        is_asking_doctor_notes = (
            ("note" in lower_msg or "comment" in lower_msg)
            and any(w in lower_msg for w in ["doctor", "physician", "dr.", "leave", "attached"])
        )
        is_asking_metadata_or_remarks = any(w in lower_msg for w in ["remark", "comment", "patient name", "who is", "date", "when was", "token", "lab ref", "reference id", "age", "sex", "gender", "file"])
        is_asking_summary = any(w in lower_msg for w in ["summarize", "summary", "overview", "whole report", "full report", "everything", "explain my report", "tell me about my report"])
        is_asking_limitations = any(w in lower_msg for w in ["reference range", "limitation", "fasting", "hydration", "exercise", "affect", "accurate", "source", "guideline"])
        is_asking_levels = bool(matched_params) or any(w in lower_msg for w in ["level", "test", "result", "high", "low", "abnormal", "out of range", "normal", "range", "value", "meaning", "mean", "indicate", "why is"])

        # Step 5: Specialist determination ONLY when user asks about doctors/appointments
        recommended_doc = None
        if is_asking_appointment:
            recommended_doc = self._determine_specialist_recommendation(
                message=user_message,
                matched_params=matched_params,
                report_data=report_data,
                chat_history=chat_history
            )
            if recommended_doc:
                self._execute_tool(
                    "select_recommended_doctor",
                    {"doctor_id": recommended_doc["id"]},
                    default_report_id=report_id,
                    state=state
                )

        parts: List[str] = []

        # Case A: Listing stored reports
        if is_asking_list_reports:
            listed = self._execute_tool("list_patient_reports", {}, default_report_id=report_id, state=state)
            reports_list = listed.get("reports", [])
            if reports_list:
                parts.append("**Available Medical Reports:**")
                for r in reports_list:
                    parts.append(f"- **{r.get('report_title') or r.get('filename')}** — {r.get('patient_name')} ({r.get('parameter_count')} test values)")
            else:
                parts.append("No medical reports are currently uploaded. Please upload a report in the **Upload & Analyze Report** tab first.")

        # Case B: Checking existing appointments (strictly scoped to active patient when known)
        if is_asking_my_appts:
            patient_filter = (state.get("patient_name") or "").strip()
            if not patient_filter and report_data:
                cand_name = (report_data.get("patient_name") or "").strip()
                if cand_name not in ("Anonymous Patient", "On-Device Patient"):
                    patient_filter = cand_name
            appt_res = self._execute_tool(
                "get_appointments",
                {"patient_name": patient_filter} if patient_filter else {},
                default_report_id=report_id,
                state=state
            )
            appts = appt_res.get("appointments", [])
            if appts:
                parts.append("**Your Scheduled Appointments:**")
                for a in appts[:5]:
                    parts.append(f"- **{a.get('doctor_name')}** ({a.get('doctor_specialty')}) — 📅 **{a.get('date')}** at **{a.get('time')}** ({a.get('hospital')}) | Status: *{a.get('status')}*")
            else:
                parts.append("You currently have no active scheduled appointments on file.")

        # Case B2: Checking live available doctor slots for a date
        if is_asking_slots:
            doc_for_slots = recommended_doc
            if not doc_for_slots:
                docs = records_store.get_doctors()
                for d in docs:
                    if d["name"].lower() in lower_msg or d["name"].lower().split()[-1] in lower_msg:
                        doc_for_slots = d
                        break
                if not doc_for_slots and docs:
                    doc_for_slots = docs[0]
            date_match = re.search(r'\b(\d{4}-\d{2}-\d{2})\b', user_message)
            if date_match:
                target_date = date_match.group(1)
            elif "tomorrow" in lower_msg:
                target_date = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
            else:
                target_date = datetime.now().strftime("%Y-%m-%d")

            if doc_for_slots:
                slot_res = self._execute_tool(
                    "get_doctor_slots",
                    {"doctor_id": doc_for_slots["id"], "date": target_date},
                    default_report_id=report_id,
                    state=state
                )
                if slot_res.get("available_times"):
                    parts.append(
                        f"**Available slots for {doc_for_slots['name']} on {target_date}:**\n"
                        f"{', '.join(slot_res['available_times'])}"
                    )
                else:
                    reason = slot_res.get("reason") or "No open appointment slots are available on this date."
                    parts.append(f"**{doc_for_slots['name']}** on **{target_date}**: {reason}")

        # Case C: Report summary or specific parameter inquiries
        if report_data:
            analysis = report_data.get("analysis", {})
            all_params = analysis.get("parameters", [])
            raw_text_full = (report_data.get("extracted_raw_text") or "").strip()
            raw_lines = [l.strip() for l in raw_text_full.splitlines() if l.strip() and not l.strip().startswith("Scanned Visual Laboratory Document:")]

            raw_matches = [m for m in report_search.get("matches", []) if m.get("section") in ("raw_report_line", "doctor_note")]
            stopwords = {"what", "was", "were", "the", "this", "that", "your", "from", "with", "about", "mean", "does", "have", "any", "for", "and", "report", "value", "values", "level", "levels", "test", "panel", "kidney", "liver", "thyroid", "blood"}
            specific_tokens = [w for w in re.findall(r'\w+', lower_msg) if len(w) >= 3 and w not in stopwords]
            strong_raw_matches = [
                m for m in raw_matches
                if m.get("section") == "raw_report_line"
                and any(t in m.get("content", "").lower() for t in specific_tokens)
            ]

            if is_asking_summary:
                if not all_params and not raw_lines:
                    parts.append(
                        f"I couldn't find any readable test values or text inside **{report_data.get('filename', 'this report')}** "
                        f"(it appears to be a scanned image without selectable text). Please upload a clearer text-based PDF or image with Gemini active so I can read your results."
                    )
                else:
                    parts.append(f"**{analysis.get('report_title', 'Medical Report Summary')}**")
                    meta_bits = []
                    if report_data.get("patient_name") and report_data.get("patient_name") != "Anonymous Patient":
                        meta_bits.append(f"Patient: {report_data.get('patient_name')}")
                    if analysis.get("sample_date_detected"):
                        meta_bits.append(f"Date: {analysis.get('sample_date_detected')}")
                    if meta_bits:
                        parts.append(" • ".join(meta_bits))

                    if all_params:
                        for p in all_params:
                            status_emoji = "🟢" if p.get("status") == "Normal" else ("🟡" if p.get("status") == "Borderline" else "🔴")
                            parts.append(f"- **{p.get('name')}**: **{p.get('value')}** ({status_emoji} {p.get('status')}) — Reference: `{p.get('reference_range')}`")

                    if raw_lines and not all_params:
                        for rl in raw_lines[:15]:
                            parts.append(f"- {rl}")
                    elif raw_lines:
                        remark_lines = [l for l in raw_lines if any(k in l.lower() for k in ("remark", "note", "comment", "impression", "finding"))][:5]
                        for rl in remark_lines:
                            parts.append(f"- {rl}")

                    parts.append("\n> *Educational note: Reference intervals reflect general population statistics and are not a medical diagnosis. Please review your results with your doctor.*")

            elif is_asking_levels and matched_params:
                for p in matched_params:
                    status_emoji = "🟢" if p.get("status") == "Normal" else ("🟡" if p.get("status") == "Borderline" else "🔴")
                    parts.append(
                        f"**{p.get('name')}**: **{p.get('value')}** ({status_emoji} {p.get('status')})\n"
                        f"- **Reference Range**: `{p.get('reference_range')}`\n"
                        f"- **What It Measures**: {p.get('explanation') or 'Key biomarker monitored for general health.'}"
                    )
                    if p.get("biological_limitations"):
                        parts.append(f"- *Factors that can affect this test*: {p.get('biological_limitations')}")
                parts.append("\n> *Educational note: This explanation is for educational purposes only and does not provide a medical diagnosis. Discuss your values with your doctor.*")

            elif strong_raw_matches and not is_asking_appointment:
                for m in strong_raw_matches[:5]:
                    parts.append(f"- {m.get('content', '').strip()}")

            elif is_asking_levels and not matched_params and not strong_raw_matches:
                if not all_params and not raw_lines:
                    parts.append(
                        f"I couldn't find any readable values in **{report_data.get('filename', 'your report')}**, so I can't answer specific test levels from it yet."
                    )
                else:
                    parts.append("I didn't find that specific measurement recorded in your current report.")

            if is_asking_metadata_or_remarks and not is_asking_summary:
                shown_lines = set()
                if "remark" in lower_msg or "comment" in lower_msg or "collection" in lower_msg or "date" in lower_msg:
                    if analysis.get("sample_date_detected"):
                        parts.append(f"- **Specimen Date**: {analysis.get('sample_date_detected')}")
                    for m in raw_matches[:6]:
                        content = m.get("content", "").strip()
                        if content and content not in shown_lines:
                            shown_lines.add(content)
                            parts.append(f"- {content}")
                if not shown_lines and not parts:
                    parts.append(f"- **Patient**: {report_data.get('patient_name')} | **Date**: {analysis.get('sample_date_detected') or 'Not listed'}")

            if is_asking_doctor_notes:
                notes = report_data.get("doctor_notes", [])
                if notes:
                    parts.append("**Physician Notes:**")
                    for n in notes:
                        rx = f" | *Prescription*: {n.get('prescription')}" if n.get("prescription") else ""
                        parts.append(f"- **{n.get('doctor_name')}**: {n.get('notes')}{rx}")
                else:
                    parts.append("No physician notes have been added to this report yet.")

            if is_asking_questions_for_doc:
                doc_qs = analysis.get("questions_for_doctor", [])
                if doc_qs:
                    parts.append("**Questions You Can Ask Your Doctor:**")
                    for q in doc_qs:
                        parts.append(f"- {q}")

            if is_asking_limitations and rag_chunks:
                for c in rag_chunks[:2]:
                    parts.append(f"- **{c.get('title')}**: {c.get('content')}")

        elif not is_asking_list_reports and not is_asking_my_appts and not is_asking_appointment:
            if rag_chunks:
                for c in rag_chunks[:2]:
                    parts.append(f"**{c.get('title')}**\n- {c.get('content')}")
                parts.append("\n> *Note: Upload a medical report first if you'd like answers grounded in your own test values.*")
            else:
                parts.append(
                    "Please upload and analyze a medical report first so I can answer questions directly from your results."
                )

        # Case D: Doctor recommendation & appointment guidance (only when requested, not when just checking existing booking)
        if is_asking_appointment and not is_asking_my_appts and not is_asking_slots:
            if recommended_doc:
                parts.append(
                    f"I recommend scheduling a consultation with **{recommended_doc['name']}** "
                    f"({recommended_doc['specialty']} at {recommended_doc['hospital']}), "
                    f"available {', '.join(recommended_doc.get('available_days', []))} ({recommended_doc.get('available_time')}). "
                    f"You can click the booking card below to schedule directly."
                )
            else:
                parts.append(
                    "You can book an appointment with our specialists in Cardiology, Endocrinology, General Internal Medicine, or Pulmonology using the **Book Appointment** tab."
                )

        if not parts:
            parts.append(
                "Ask me any specific question about your uploaded report (for example, a test value, out-of-range result, remarks, or which doctor to book)."
            )

        return self._enforce_medical_safety("\n".join(parts))

    # ==========================================================
    # PUBLIC CHAT ENTRYPOINTS
    # ==========================================================
    def chat(
        self,
        message: str,
        report_id: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        patient_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Synchronous deterministic RAG agent execution (ideal for offline unit tests and zero-key mode).
        """
        clean_msg, on_device_rep = self._extract_on_device_context(message)
        state: Dict[str, Any] = {
            "active_report": None,
            "on_device_report": on_device_rep,
            "patient_name": patient_name,
            "doctor_recommendation": None,
            "booked_appointment": None,
            "parameters_cited": [],
            "tools_used": [],
            "agent_steps": []
        }

        reply_text = self._run_deterministic_agent(
            user_message=clean_msg,
            report_id=report_id,
            chat_history=history,
            state=state
        )

        active_rep = state.get("active_report")
        matched_params = self._find_matching_parameters(clean_msg, active_rep)

        return {
            "reply": reply_text,
            "response": reply_text,
            "doctor_recommendation": state.get("doctor_recommendation"),
            "recommended_doctor": state.get("doctor_recommendation"),
            "booked_appointment": state.get("booked_appointment"),
            "parameters_cited": state.get("parameters_cited") or [p.get("name") for p in matched_params],
            "matched_parameters": matched_params,
            "report_token": active_rep.get("token") if active_rep else None,
            "agent_steps": state["agent_steps"],
            "tools_used": state["tools_used"],
            "source": "MediSync Agentic RAG Engine"
        }

    async def answer_chat(
        self,
        user_message: str,
        report_id: Optional[str] = None,
        chat_history: Optional[List[Dict[str, str]]] = None,
        patient_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Primary Async Agentic RAG entrypoint:
        Runs Gemini API Function-Calling Agentic RAG loop when GEMINI_API_KEY is configured,
        falling back cleanly to the tool-based deterministic RAG agent if offline or unconfigured.
        """
        clean_msg, on_device_rep = self._extract_on_device_context(user_message)
        state: Dict[str, Any] = {
            "active_report": None,
            "on_device_report": on_device_rep,
            "patient_name": patient_name,
            "doctor_recommendation": None,
            "booked_appointment": None,
            "parameters_cited": [],
            "tools_used": [],
            "agent_steps": []
        }

        api_key = self._get_api_key()
        if api_key:
            try:
                gemini_reply = await self._run_gemini_agentic_loop(
                    api_key=api_key,
                    user_message=clean_msg,
                    report_id=report_id,
                    chat_history=chat_history,
                    state=state
                )
                if gemini_reply:
                    active_rep = state.get("active_report") or self._resolve_report(report_id, state=state)
                    matched_params = self._find_matching_parameters(clean_msg, active_rep)

                    # Auto-attach specialist card if Gemini recommended one in text without calling select_recommended_doctor
                    if not state.get("doctor_recommendation"):
                        for doc in records_store.get_doctors():
                            if doc["name"].lower() in gemini_reply.lower():
                                state["doctor_recommendation"] = doc
                                break

                    model_label = state.get("model_used", GEMINI_MODELS[0])
                    return {
                        "reply": gemini_reply,
                        "response": gemini_reply,
                        "doctor_recommendation": state.get("doctor_recommendation"),
                        "recommended_doctor": state.get("doctor_recommendation"),
                        "booked_appointment": state.get("booked_appointment"),
                        "parameters_cited": state.get("parameters_cited") or [p.get("name") for p in matched_params],
                        "matched_parameters": matched_params,
                        "report_token": active_rep.get("token") if active_rep else None,
                        "agent_steps": state["agent_steps"],
                        "tools_used": state["tools_used"],
                        "source": f"Gemini Agentic RAG ({model_label})"
                    }
            except Exception as e:
                print(f"Gemini Agentic RAG error: {e}. Falling back to MediSync Agentic RAG Engine.")
                state["agent_steps"] = []
                state["tools_used"] = []

        # Deterministic Agentic Fallback
        fallback_reply = self._run_deterministic_agent(
            user_message=clean_msg,
            report_id=report_id,
            chat_history=chat_history,
            state=state
        )
        active_rep = state.get("active_report")
        matched_params = self._find_matching_parameters(clean_msg, active_rep)

        return {
            "reply": fallback_reply,
            "response": fallback_reply,
            "doctor_recommendation": state.get("doctor_recommendation"),
            "recommended_doctor": state.get("doctor_recommendation"),
            "booked_appointment": state.get("booked_appointment"),
            "parameters_cited": state.get("parameters_cited") or [p.get("name") for p in matched_params],
            "matched_parameters": matched_params,
            "report_token": active_rep.get("token") if active_rep else None,
            "agent_steps": state["agent_steps"],
            "tools_used": state["tools_used"],
            "source": "MediSync Agentic RAG Engine"
        }


rag_chatbot = RAGChatbotService()
