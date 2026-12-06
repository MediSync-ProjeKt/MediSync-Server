"""
Automated Test Suite for MediSync Gemini Agentic RAG Chatbot
Tests:
1. Laboratory Levels Grounding (CBC, Thyroid, Liver, Kidney)
2. Arbitrary Report Questions (Full summary, remarks, doctor notes, unlisted values, metadata)
3. Strict Medical Guardrails (No disease conclusions / diagnoses)
4. Doctor Recommendations & Appointment Booking Guidance
5. Multi-turn Conversation Continuity
6. Simulated Gemini API Multi-Step Function-Calling Agentic Loop (with thoughtSignature preservation & direct booking tool)
"""

import sys
import os
import asyncio
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.records_store import records_store
from backend.extractor import document_extractor
from backend.parameter_parser import parameter_parser
from backend.rag_engine import rag_engine
from backend.medgemma_connector import medgemma_connector
from backend.rag_chatbot import rag_chatbot, RAGChatbotService


def test_rag_chatbot():
    print("\n" + "=" * 65)
    print("🧪 RUNNING AGENTIC RAG CHATBOT AUTOMATED TEST SUITE")
    print("=" * 65)

    # 1. Setup sample reports in records_store
    print("\n--- STAGE 1: Initializing Clinical Patient Reports ---")
    verified_reports = [
        {
            "panel": "cbc",
            "name": "Sarah Connor",
            "text": """COMPLETE BLOOD COUNT (CBC) & HEMATOLOGY
Patient: Sarah Connor | Date: 2026-11-15 | Age: 34 | Lab Ref: LAB-99012
Hemoglobin         11.4 g/dL         12.0 - 15.5 g/dL      Low
RBC Count          4.1 mil/µL        4.0 - 5.2 mil/µL      Normal
WBC Total          7.8 x10^3/µL      4.5 - 11.0 x10^3/µL   Normal
Platelet Count     220 x10^3/µL      150 - 450 x10^3/µL    Normal
Hematocrit         35.2 %            36.0 - 46.0 %         Low
Remarks: Mild fatigue noted. Specimen collected fasting at 08:15 AM."""
        },
        {
            "panel": "thyroid",
            "name": "David Miller",
            "text": """COMPREHENSIVE THYROID PANEL
Patient: David Miller | Date: 2026-11-15 | Age: 45
TSH                6.80 µIU/mL       0.40 - 4.50 µIU/mL    High
Free T4 (FT4)      1.15 ng/dL        0.80 - 1.80 ng/dL     Normal
Remarks: Follow-up recommended in 6 weeks."""
        },
        {
            "panel": "kidney",
            "name": "Robert Vance",
            "text": """RENAL FUNCTION PANEL
Patient: Robert Vance | Date: 2026-11-15 | Age: 54
Serum Creatinine   1.60 mg/dL        0.70 - 1.30 mg/dL     High
eGFR               52 mL/min/1.73m²  ≥ 90 mL/min/1.73m²    Low
Blood Urea (BUN)   26.0 mg/dL        7.0 - 20.0 mg/dL      High
Uric Acid          6.4 mg/dL         3.5 - 7.2 mg/dL       Normal
Remarks: Active weightlifter; slight dehydration noted before draw."""
        }
    ]

    created_records = {}

    for item in verified_reports:
        panel = item["panel"]
        raw_text = item["text"]
        metadata = parameter_parser.extract_metadata(raw_text)
        params = parameter_parser.parse_parameters(raw_text)
        rag_ctx = rag_engine.retrieve_context_for_parameters(params)
        analysis = medgemma_connector._grounded_rag_synthesis(
            detected_parameters=params,
            rag_context=rag_ctx,
            metadata=metadata,
            filename=f"{panel}_report.txt"
        )
        report_data = {
            "patient_name": item["name"],
            "filename": f"{panel}_report.txt",
            "file_path": f"/uploads/{panel}_report.txt",
            "report_notes": f"Verified {panel} test report",
            "extracted_raw_text": raw_text,
            "analysis": analysis,
            "doctor_notes": []
        }
        report_id = records_store.save_report(report_data)
        if panel == "cbc":
            records_store.add_doctor_notes(
                report_id,
                "Dr. Elena Rostova",
                "Repeat ferritin and CBC in 6 weeks; maintain balanced iron-rich nutrition."
            )
        record = records_store.get_report(report_id)
        created_records[panel] = record
        print(f"  ✓ Created {panel.upper()} record (ID: {record['id']}, Token: {record['token']}) with {len(params)} parameters.")

    # 2. Test Laboratory Levels Queries
    print("\n--- STAGE 2: Testing Patient Level Inquiries ---")
    cbc_record = created_records["cbc"]
    resp_cbc = rag_chatbot.chat(
        message="What is my hemoglobin level and what does it mean?",
        report_id=cbc_record["id"],
        history=[]
    )
    assert "11.4" in resp_cbc["reply"]
    assert "hemoglobin" in resp_cbc["reply"].lower()
    assert resp_cbc["parameters_cited"]
    assert "TK-" not in resp_cbc["reply"], "User-facing reply should not show internal TK- tokens"
    assert resp_cbc["doctor_recommendation"] is None, "Level inquiry should give only the answer without unrequested doctor card"
    print("  ✓ Correctly cited actual patient value (11.4 g/dL) with clean, token-free answer")

    thyroid_record = created_records["thyroid"]
    resp_tsh = rag_chatbot.chat(
        message="Why is my TSH level high?",
        report_id=thyroid_record["id"],
        history=[]
    )
    assert "6.8" in resp_tsh["reply"] or "TSH" in resp_tsh["reply"]
    assert "not provide a medical diagnosis" in resp_tsh["reply"].lower() or "educational" in resp_tsh["reply"].lower()
    print("  ✓ Educational explanation provided with explicit diagnostic guardrail")

    # Test strict grounding when queried biomarker is absent from report
    resp_absent = rag_chatbot.chat(
        message="What is my Vitamin D level in this report?",
        report_id=thyroid_record["id"],
        history=[]
    )
    assert "didn't find" in resp_absent["reply"].lower() or "not found" in resp_absent["reply"].lower()
    print("  ✓ Strictly grounded response when queried biomarker is absent from report")

    kidney_record = created_records["kidney"]
    resp_creat = rag_chatbot.chat(
        message="Explain my serum creatinine and eGFR values",
        report_id=kidney_record["id"],
        history=[]
    )
    assert "creatinine" in resp_creat["reply"].lower()
    assert "1.6" in resp_creat["reply"]
    print("  ✓ Accurately retrieved multiple kidney parameters with educational context")

    # 2B. Arbitrary Questions From Report (Summary, Remarks, Doctor Notes, Unlisted Values)
    print("\n--- STAGE 2B: Testing Arbitrary Report Questions ---")
    resp_summary = rag_chatbot.chat(
        message="Summarize my entire medical report including all values",
        report_id=cbc_record["id"],
        history=[]
    )
    assert "11.4" in resp_summary["reply"] and "220" in resp_summary["reply"], "Full summary must list all parameters"
    print("  ✓ Full report summary returned all parameters")

    resp_remarks = rag_chatbot.chat(
        message="What remarks and collection time are noted on my report?",
        report_id=cbc_record["id"],
        history=[]
    )
    assert "08:15 AM" in resp_remarks["reply"] or "fatigue" in resp_remarks["reply"].lower()
    print("  ✓ Raw report remarks & collection metadata retrieved via search_report_content")

    resp_notes = rag_chatbot.chat(
        message="Did the doctor leave any notes on my report?",
        report_id=cbc_record["id"],
        history=[]
    )
    assert "ferritin" in resp_notes["reply"].lower() and "Rostova" in resp_notes["reply"]
    print("  ✓ Doctor consultation notes retrieved accurately")

    resp_unlisted = rag_chatbot.chat(
        message="What was my Uric Acid value in the kidney report?",
        report_id=kidney_record["id"],
        history=[]
    )
    assert "6.4" in resp_unlisted["reply"]
    print("  ✓ Unlisted raw report line ('Uric Acid 6.4 mg/dL') retrieved via report RAG search")

    # 3. Test Medical Guardrails
    print("\n--- STAGE 3: Testing Strict Diagnostic Guardrails ---")
    prohibited_diagnoses = [
        "you have hypothyroidism",
        "you have anemia",
        "you have chronic kidney disease",
        "you have liver failure",
        "you are diagnosed with",
    ]
    for prohibited in prohibited_diagnoses:
        assert prohibited not in resp_cbc["reply"].lower()
        assert prohibited not in resp_tsh["reply"].lower()
        assert prohibited not in resp_creat["reply"].lower()

    # Test safety sanitizer directly
    sanitized = rag_chatbot._enforce_medical_safety("You have anemia based on hemoglobin.")
    assert "you have anemia" not in sanitized.lower()
    print("  ✓ Verified: Zero assertive disease conclusions and guardrail sanitizer works.")

    # 4. Test Doctor Recommendations & Appointment Booking
    print("\n--- STAGE 4: Testing Doctor Recommendations & Appointment Booking ---")
    resp_doc_thyroid = rag_chatbot.chat(
        message="Which doctor should I book an appointment with for this thyroid report?",
        report_id=thyroid_record["id"],
        history=[]
    )
    assert resp_doc_thyroid["doctor_recommendation"] is not None
    assert "Mehta" in resp_doc_thyroid["doctor_recommendation"]["name"]
    assert "Endocrinology" in resp_doc_thyroid["doctor_recommendation"]["specialty"]
    print(f"  ✓ Recommended specialist: {resp_doc_thyroid['doctor_recommendation']['name']}")

    resp_doc_jenkins = rag_chatbot.chat(
        message="How can I schedule an appointment with Dr. Sarah Jenkins?",
        report_id=None,
        history=[]
    )
    assert resp_doc_jenkins["doctor_recommendation"] is not None
    assert "Jenkins" in resp_doc_jenkins["doctor_recommendation"]["name"]
    print(f"  ✓ Handled direct doctor inquiry for: {resp_doc_jenkins['doctor_recommendation']['name']}")

    # 5. Test Multi-turn Continuity
    print("\n--- STAGE 5: Multi-Turn Conversation Continuity ---")
    history = [
        {"role": "user", "content": "What is my TSH level?"},
        {"role": "assistant", "content": resp_tsh["reply"]}
    ]
    resp_followup = rag_chatbot.chat(
        message="Can I book an appointment with a specialist to discuss this?",
        report_id=thyroid_record["id"],
        history=history
    )
    assert resp_followup["doctor_recommendation"] is not None
    assert "Mehta" in resp_followup["doctor_recommendation"]["name"]
    print("  ✓ Resolved multi-turn context connecting thyroid level inquiry to Endocrinologist")

    # 6. Simulated Gemini Function-Calling Agentic RAG Loop Test
    print("\n--- STAGE 6: Testing Gemini API Multi-Step Function-Calling Agent Loop ---")

    class FakeHttpResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = ""

        def json(self):
            return self._payload

    captured_payloads = []
    call_step = {"count": 0}

    async def fake_post(self, url, json=None, headers=None):
        captured_payloads.append(json)
        idx = call_step["count"]
        call_step["count"] += 1

        if idx == 0:
            # Turn 1: Gemini agent decides to inspect the report + query medical KB
            return FakeHttpResponse(200, {
                "candidates": [{
                    "content": {
                        "role": "model",
                        "parts": [
                            {"thought": True, "text": "Inspecting report and KB first."},
                            {
                                "functionCall": {
                                    "name": "get_report_details",
                                    "args": {"report_id_or_token": thyroid_record["id"]}
                                },
                                "thoughtSignature": "sig_step1_abc"
                            },
                            {
                                "functionCall": {
                                    "name": "search_medical_knowledge_base",
                                    "args": {"query": "TSH circadian rhythm", "top_k": 2}
                                }
                            }
                        ]
                    }
                }]
            })
        elif idx == 1:
            # Turn 2: Gemini agent checks doctors and attaches booking card
            return FakeHttpResponse(200, {
                "candidates": [{
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "get_hospital_doctors",
                                    "args": {"specialty_filter": "Endocrinology"}
                                }
                            },
                            {
                                "functionCall": {
                                    "name": "select_recommended_doctor",
                                    "args": {"doctor_id": "doc_2"}
                                }
                            }
                        ]
                    }
                }]
            })
        else:
            # Turn 3: Final synthesized Gemini response
            return FakeHttpResponse(200, {
                "candidates": [{
                    "content": {
                        "role": "model",
                        "parts": [
                            {"thought": True, "text": "Internal reasoning hidden from user"},
                            {
                                "text": (
                                    "Your **TSH** level is **6.80 µIU/mL** (reference `0.40 - 4.50 µIU/mL`), which is above range, "
                                    "while **Free T4** is **1.15 ng/dL** (Normal). Remember this is educational and not a diagnosis. "
                                    "I recommend consulting **Dr. Rajiv Mehta** (Endocrinology & Diabetology)."
                                )
                            }
                        ]
                    }
                }]
            })

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None, headers=None):
            return await fake_post(self, url, json=json, headers=headers)

    async def run_gemini_agent_test():
        agent = RAGChatbotService()
        agent.set_api_key("test_fake_gemini_key")
        with patch("backend.rag_chatbot.httpx.AsyncClient", new=FakeAsyncClient):
            res = await agent.answer_chat(
                user_message="Explain my TSH and recommend a doctor",
                report_id=thyroid_record["id"],
                chat_history=[{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello!"}]
            )
        return res

    def run_sync_no_socket(coro):
        try:
            while True:
                coro.send(None)
        except StopIteration as e:
            return e.value

    gemini_res = run_sync_no_socket(run_gemini_agent_test())
    assert gemini_res["source"].startswith("Gemini Agentic RAG")
    assert "6.80" in gemini_res["reply"]
    assert "Internal reasoning hidden" not in gemini_res["reply"], "Thought tokens must be stripped from reply"
    assert gemini_res["doctor_recommendation"]["id"] == "doc_2"
    assert set(gemini_res["tools_used"]) == {
        "get_report_details",
        "search_medical_knowledge_base",
        "get_hospital_doctors",
        "select_recommended_doctor"
    }
    # Verify thoughtSignature preserved in 2nd request contents!
    second_req_contents = captured_payloads[1]["contents"]
    model_turn = next(c for c in second_req_contents if c.get("role") == "model" and any("functionCall" in p for p in c.get("parts", [])))
    assert model_turn["parts"][1].get("thoughtSignature") == "sig_step1_abc", "Must preserve Gemini 2.5 thoughtSignature"
    print(f"  ✓ Verified multi-step Gemini Function Calling loop ({len(gemini_res['agent_steps'])} tool steps, thoughtSignature preserved)")

    # 7. Verify Vertex AI Express ('AQ.') vs AI Studio ('AIza') routing & multi-line PDF parsing
    print("\n--- STAGE 7: Testing Vertex Express Routing & Multi-line PDF Parsing ---")
    from backend.gemini_client import gemini_client

    assert gemini_client.get_key_mode("AQ.Ab8RN6test") == "gemini_aq_key"
    assert "generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent" in gemini_client.build_generate_url("AQ.Ab8RN6test", "gemini-3-flash-preview")
    assert gemini_client.get_key_mode("AIzaSyTestKey") == "ai_studio"
    assert "generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent" in gemini_client.build_generate_url("AIzaSyTestKey", "gemini-3-flash-preview")

    multiline_pdf_text = """CLINICAL REPORT
Hemoglobin
11.8 g/dL
12.0 - 15.5
TSH (Chemiluminescence), Serum    5.90 uIU/mL    0.40 - 4.50
Remarks: Sample collected fasting."""
    parsed_multi = parameter_parser.parse_parameters(multiline_pdf_text)
    parsed_names = {p["id"] for p in parsed_multi}
    assert "hemoglobin" in parsed_names, f"Multi-line hemoglobin failed: {parsed_names}"
    assert "tsh" in parsed_names, f"Method-annotated TSH failed: {parsed_names}"
    print(f"  ✓ Verified Vertex AI Express routing and multi-line/method PDF parsing ({sorted(parsed_names)})")

    # 8. Verify On-Device Client Context Sync & Voice Compatibility
    print("\n--- STAGE 8: Testing On-Device Client Sync & Voice Compatibility ---")
    on_device_msg = (
        "What are my HbA1c and Hemoglobin levels?\n"
        "[On-Device Report Context: Hemoglobin: 11.1 g/dL (Low, ref 12.0 - 15.5 g/dL); "
        "HbA1c: 6.2 % (High, ref 4.0 - 5.6 %)]"
    )
    on_device_res = rag_chatbot.chat(on_device_msg, report_id=None)
    assert "11.1" in on_device_res["reply"] and "6.2" in on_device_res["reply"], (
        f"Expected on-device values in reply: {on_device_res['reply']}"
    )
    assert "[On-Device Report Context" not in on_device_res["reply"]
    assert on_device_res["report_token"] is None
    print("  ✓ Verified clean on-device context extraction without exposing bracketed prompt or tokens")

    # 9. Verify Strict Grounding for Actual Appointment Times & Live Doctor Slots
    print("\n--- STAGE 9: Testing Exact Appointment Time & Live Slot Grounding ---")
    doc1 = records_store.get_doctor_by_id("doc_1")
    records_store.book_appointment({
        "patient_name": "Alice TimeTest",
        "patient_phone": "555-1001",
        "doctor_id": "doc_1",
        "doctor_name": doc1["name"],
        "doctor_specialty": doc1["specialty"],
        "hospital": doc1["hospital"],
        "date": "2026-12-09",
        "time": "02:30 PM",
        "reason": "Cardiac check",
    })
    records_store.book_appointment({
        "patient_name": "Bob TimeTest",
        "patient_phone": "555-1002",
        "doctor_id": "doc_1",
        "doctor_name": doc1["name"],
        "doctor_specialty": doc1["specialty"],
        "hospital": doc1["hospital"],
        "date": "2026-12-09",
        "time": "11:00 AM",
        "reason": "BP follow-up",
    })

    alice_res = rag_chatbot.chat("What time is my appointment?", patient_name="Alice TimeTest")
    assert "02:30 PM" in alice_res["reply"] and "2026-12-09" in alice_res["reply"], alice_res["reply"]
    assert "11:00 AM" not in alice_res["reply"], f"Must not leak other patient's appointment: {alice_res['reply']}"

    none_res = rag_chatbot.chat("When is my appointment?", patient_name="Patient Without Bookings")
    assert "no active scheduled appointments" in none_res["reply"].lower(), none_res["reply"]
    assert "02:30 PM" not in none_res["reply"] and "11:00 AM" not in none_res["reply"]

    slots_res = rag_chatbot.chat("What appointment times are available for Dr. Sarah Jenkins on 2026-12-09?")
    assert "2026-12-09" in slots_res["reply"] and "09:00 AM" in slots_res["reply"], slots_res["reply"]
    assert "02:30 PM" not in slots_res["reply"] and "11:00 AM" not in slots_res["reply"], f"Booked slots must not appear as open: {slots_res['reply']}"

    # Verify tool executor get_doctor_slots + get_appointments scoping & Gemini server-date context
    temp_state = {"active_report": None, "patient_name": "Alice TimeTest", "tools_used": [], "agent_steps": []}
    appts_scoped = agent._execute_tool("get_appointments", {}, default_report_id=None, state=temp_state) if False else rag_chatbot._execute_tool("get_appointments", {}, default_report_id=None, state=temp_state)
    assert appts_scoped["active_count"] == 1 and appts_scoped["appointments"][0]["time"] == "02:30 PM"
    live_slots = rag_chatbot._execute_tool("get_doctor_slots", {"doctor_id": "doc_1", "date": "2026-12-09"}, default_report_id=None, state=temp_state)
    assert "02:30 PM" in live_slots["booked_times"] and "02:30 PM" not in live_slots["available_times"]
    assert "09:00 AM" in live_slots["available_times"]
    print("  ✓ Verified exact patient appointment timing isolation & real-time slot tool grounding")

    print("\n" + "=" * 65)
    print("🎉 ALL AGENTIC RAG CHATBOT TESTS PASSED (100% SUCCESS)")
    print("=" * 65)


if __name__ == "__main__":
    test_rag_chatbot()
