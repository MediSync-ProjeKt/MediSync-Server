import os
import json
import httpx
from typing import Dict, Any, List, Optional

MEDGEMMA_SYSTEM_PROMPT = """You are MedGemma Clinical Report Explainer, an expert medical laboratory communication model.
You follow strict evidence-based clinical safety directives:
1. PRIMARY DATA SOURCE: Use the patient's own laboratory report strictly as the primary source for all observed values, units, and printed reference intervals.
2. RAG SUPPORTING CONTEXT: Use the supplied medical knowledge base context exclusively to explain what tests measure, biological mechanisms, and pre-analytical limitations.
3. ZERO DISEASE FABRICATION: You MUST NOT diagnose, infer, or conclude any disease (e.g. do NOT say "You have anemia", "You have kidney disease", "You have diabetes", "You have hypothyroidism").
4. OBJECTIVE THRESHOLDS: Describe values objectively as 'Within standard reference range', 'Slightly above reference range', or 'Slightly below reference range'.
5. Always provide thoughtful questions for the patient to discuss with their attending physician.
6. Always include a prominent non-diagnostic medical disclaimer.
"""

class MedGemmaConnector:
    """
    Connects MedGemma (via Ollama, vLLM, Hugging Face, or OpenAI-compatible endpoint)
    or Gemini Flash, backed by deterministic RAG synthesis.
    """

    def __init__(self):
        self.medgemma_url = os.getenv("MEDGEMMA_API_URL", "http://localhost:11434/v1/chat/completions")
        self.medgemma_key = os.getenv("MEDGEMMA_API_KEY", "")
        self.gemini_key = os.getenv("GEMINI_API_KEY", "")
        self.active_provider = os.getenv("MODEL_PROVIDER", "auto") # "medgemma", "gemini", "auto"

    def _get_gemini_key(self) -> str:
        return (self.gemini_key or os.getenv("GEMINI_API_KEY", "")).strip()

    async def generate_structured_analysis(
        self,
        extracted_text: str,
        detected_parameters: List[Dict[str, Any]],
        rag_context: Dict[str, Any],
        metadata: Dict[str, Any],
        filename: str,
        file_bytes: Optional[bytes] = None,
        mime_type: str = "",
        is_image: bool = False
    ) -> Dict[str, Any]:
        """
        Generates structured medical report analysis by combining the patient's extracted values
        with verified RAG knowledge base context. Supports Gemini Vision for image uploads.
        """
        # Try MedGemma if explicitly configured or running locally
        if self.active_provider == "medgemma" or (self.active_provider == "auto" and self.medgemma_key):
            try:
                medgemma_res = await self._call_medgemma_endpoint(extracted_text, detected_parameters, rag_context)
                if medgemma_res:
                    return self._enrich_analysis_payload(medgemma_res, detected_parameters, rag_context, metadata, filename, "MedGemma")
            except Exception as e:
                print(f"MedGemma call failed or unavailable ({e}). Falling back to grounded RAG synthesis engine.")

        # Try Gemini if key is available (including multimodal image support)
        gemini_key = self._get_gemini_key()
        if gemini_key and self.active_provider in ["gemini", "auto"]:
            try:
                gemini_res = await self._call_gemini_endpoint(
                    extracted_text=extracted_text,
                    parameters=detected_parameters,
                    rag_context=rag_context,
                    gemini_key=gemini_key,
                    file_bytes=file_bytes,
                    mime_type=mime_type,
                    is_image=is_image,
                    filename=filename,
                )
                if gemini_res:
                    return self._enrich_analysis_payload(gemini_res, detected_parameters, rag_context, metadata, filename, "Gemini-2.5-Flash")
            except Exception as e:
                print(f"Gemini call failed ({e}). Falling back to grounded RAG synthesis engine.")

        # Grounded RAG Synthesis Engine (Runs 100% offline with zero dependencies, 100% fidelity)
        return self._grounded_rag_synthesis(detected_parameters, rag_context, metadata, filename)

    async def _call_medgemma_endpoint(
        self,
        extracted_text: str,
        parameters: List[Dict[str, Any]],
        rag_context: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Calls a MedGemma instance running via Ollama, vLLM, or Hugging Face Inference API.
        """
        user_prompt = f"""Analyze this medical report using ONLY the provided report text for values and the knowledge context for definitions.
Report Text:
{extracted_text}

Retrieved Medical Knowledge Base Context:
{json.dumps(rag_context.get('parameter_contexts', []), indent=2)}

Return a valid JSON object matching the MediSync clinical analysis format. Never diagnose diseases."""

        payload = {
            "model": "medgemma-7b",
            "messages": [
                {"role": "system", "content": MEDGEMMA_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt}
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"}
        }

        headers = {"Content-Type": "application/json"}
        if self.medgemma_key:
            headers["Authorization"] = f"Bearer {self.medgemma_key}"

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(self.medgemma_url, json=payload, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                return json.loads(content)
        return None

    async def _call_gemini_endpoint(
        self,
        extracted_text: str,
        parameters: List[Dict[str, Any]],
        rag_context: Dict[str, Any],
        gemini_key: str = "",
        file_bytes: Optional[bytes] = None,
        mime_type: str = "",
        is_image: bool = False,
        filename: str = ""
    ) -> Optional[Dict[str, Any]]:
        """
        Calls Gemini API with RAG-grounded system instructions (supports text, PDFs, and images).
        """
        import base64
        from .gemini_analyzer import GEMINI_API_URL, GEMINI_FALLBACK_URL, SYSTEM_INSTRUCTION

        key_to_use = gemini_key or self._get_gemini_key()
        if not key_to_use:
            return None

        parts = []
        if is_image and file_bytes:
            effective_mime = (mime_type or "").strip()
            if not effective_mime or effective_mime == "application/octet-stream":
                lower_fn = filename.lower()
                if lower_fn.endswith(".pdf"):
                    effective_mime = "application/pdf"
                elif lower_fn.endswith(".png"):
                    effective_mime = "image/png"
                elif lower_fn.endswith(".webp"):
                    effective_mime = "image/webp"
                else:
                    effective_mime = "image/jpeg"
            b64_data = base64.b64encode(file_bytes).decode("utf-8")
            parts.append({
                "inlineData": {
                    "mimeType": effective_mime,
                    "data": b64_data
                }
            })

        prompt = f"""PATIENT'S OWN REPORT VALUES (PRIMARY SOURCE):
{extracted_text}

RETRIEVED MEDICAL KNOWLEDGE BASE CONTEXT (SUPPORTING EDUCATIONAL CONTEXT ONLY):
{json.dumps(rag_context.get('parameter_contexts', []), indent=2)}

Analyze according to system directives:
1. Patient's own report (and uploaded image/PDF if attached) is the single source for actual values. Extract ALL visible parameters, values, units, and printed ranges.
2. Knowledge base context supplies educational explanations and pre-analytical limitations.
3. DO NOT diagnose diseases.
4. Output strict JSON matching the clinical analysis schema, also including "extracted_ocr_summary" containing all text/remarks visible on the report."""
        parts.append({"text": prompt})

        payload = {
            "systemInstruction": {"parts": [{"text": f"{MEDGEMMA_SYSTEM_PROMPT}\n\n{SYSTEM_INSTRUCTION}"}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2
            }
        }

        from .gemini_client import gemini_client
        resp_json, _ = await gemini_client.generate_content(
            api_key=key_to_use,
            payload=payload,
            timeout=45.0
        )
        if resp_json:
            cand = resp_json.get("candidates", [])
            if cand:
                raw_parts = cand[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in raw_parts if not p.get("thought")).strip()
                if text.startswith("```"):
                    import re
                    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
                parsed = json.loads(text)
                if isinstance(parsed, list) and parsed:
                    parsed = parsed[0]
                if isinstance(parsed, dict):
                    return parsed
        return None

    def _grounded_rag_synthesis(
        self,
        detected_parameters: List[Dict[str, Any]],
        rag_context: Dict[str, Any],
        metadata: Dict[str, Any],
        filename: str
    ) -> Dict[str, Any]:
        """
        Deterministic, grounded clinical synthesis: combines extracted patient metrics
        with retrieved knowledge base educational chunks. Strictly adheres to zero disease conclusions.
        """
        patient_name = metadata.get("patient_name") or "Registered Patient"
        sample_date = metadata.get("sample_date") or "Document Specimen"

        formatted_parameters = []
        high_parameters = []
        low_parameters = []
        doctor_questions = []
        wellness_tips = [
            "Maintain baseline daily hydration unless specific fluid restrictions have been advised by your doctor.",
            "Record the timing of any supplements, prescription medications, or meals consumed before sample collection.",
            "Bring this analytical summary and your original laboratory documentation to your physician consultation."
        ]

        for p in detected_parameters:
            name = p.get("name")
            val = p.get("value")
            status = p.get("status", "Normal")
            ref = p.get("reference_range", "N/A")
            desc = p.get("clinical_definition", "Laboratory biomarker.")
            limitations = p.get("biological_limitations", "Values can vary based on hydration and testing conditions.")
            q = p.get("doctor_discussion_points")

            if status == "High":
                high_parameters.append(name)
                desc = p.get("elevation_interpretation", desc)
            elif status == "Low":
                low_parameters.append(name)
                desc = p.get("decrease_interpretation", desc)

            formatted_parameters.append({
                "name": name,
                "value": val,
                "reference_range": ref,
                "status": status,
                "is_out_of_range": p.get("is_out_of_range", False),
                "explanation": desc,
                "biological_limitations": limitations
            })

            if q and q not in doctor_questions:
                doctor_questions.append(q)

        # Overview summary
        panels_included = [p.get("panel_name") for p in rag_context.get("panel_overviews", [])]
        panel_names_str = ", ".join(panels_included) if panels_included else "routine health markers"
        
        if len(detected_parameters) == 0:
            overview = (
                f"Your report '{filename}' has been uploaded. "
                f"No individual numeric lab values could be automatically parsed from this file."
            )
        else:
            overview = (
                f"This laboratory evaluation covers {len(detected_parameters)} indicators across {panel_names_str}. "
                f"Values have been extracted directly from the uploaded patient documentation and contextualized using "
                f"standard clinical reference materials. "
            )

            if high_parameters or low_parameters:
                out_items = []
                if high_parameters:
                    out_items.append(f"{', '.join(high_parameters)} (above reference interval)")
                if low_parameters:
                    out_items.append(f"{', '.join(low_parameters)} (below reference interval)")
                overview += f"Parameters observed outside standard benchmarks include: {'; '.join(out_items)}. "
                overview += "Laboratory ranges represent population reference statistics; non-pathological shifts commonly occur from hydration, recent diet, exertion, or assay variation."
            else:
                overview += "All identified parameters fall within standard laboratory reference intervals."

        if not doctor_questions:
            doctor_questions = [
                "How do these findings compare with my previous baseline lab tests?",
                "Are any repeat tests or specialized subfractions recommended in the coming months?",
                "Are there any specific lifestyle or nutritional adjustments appropriate for my personal profile?"
            ]

        general_observations = []
        if high_parameters:
            general_observations.append(
                f"Indicators observed above standard reference boundaries: {', '.join(high_parameters)}. Discuss biological factors like hydration, fasting timing, or recent exertion with your physician."
            )
        if low_parameters:
            general_observations.append(
                f"Indicators observed below standard reference boundaries: {', '.join(low_parameters)}. Discuss nutritional status, baseline variability, and follow-up timing with your physician."
            )
        if not high_parameters and not low_parameters and formatted_parameters:
            general_observations.append("All identified biomarkers sit within standard population reference boundaries.")
        general_observations.append(
            "Reference ranges describe statistical distributions from healthy cohorts (central 95%); a single borderline value is educational rather than a diagnosis."
        )

        return {
            "report_title": f"Clinical Laboratory Analysis ({filename})",
            "patient_name_detected": patient_name,
            "sample_date_detected": sample_date,
            "ai_engine": "MedGemma Grounded RAG Engine",
            "summary_overview": overview,
            "general_observations": general_observations,
            "disclaimer": (
                "MANDATORY MEDICAL DISCLAIMER: This automated AI analysis is for informational and educational purposes only. "
                "It does NOT provide medical diagnoses, nor does it conclude or confirm the presence of any disease or condition. "
                "Laboratory reference intervals represent statistical population distributions; individual clinical interpretation "
                "must always be performed by a licensed physician or healthcare professional."
            ),
            "parameters": formatted_parameters,
            "panels_analyzed": rag_context.get("panel_overviews", []),
            "reference_range_limitations": rag_context.get("range_limitations", []),
            "authoritative_sources": rag_context.get("authoritative_sources", []),
            "lifestyle_and_wellness_tips": wellness_tips,
            "questions_for_doctor": doctor_questions
        }

    def _enrich_analysis_payload(
        self,
        model_output: Dict[str, Any],
        parameters: List[Dict[str, Any]],
        rag_context: Dict[str, Any],
        metadata: Dict[str, Any],
        filename: str,
        engine_name: str
    ) -> Dict[str, Any]:
        """
        Enriches model response with verified RAG citations and reference limitations guide.
        """
        if not isinstance(model_output, dict):
            model_output = {}

        # Normalize list fields safely for frontend rendering
        for list_field in ("parameters", "general_observations", "questions_for_doctor", "lifestyle_and_wellness_tips"):
            val = model_output.get(list_field)
            if val is None:
                model_output[list_field] = []
            elif isinstance(val, str):
                model_output[list_field] = [val]
            elif not isinstance(val, list):
                model_output[list_field] = []

        if not model_output["parameters"] and parameters:
            model_output["parameters"] = [
                {
                    "name": p.get("name"),
                    "value": p.get("value"),
                    "reference_range": p.get("reference_range", "N/A"),
                    "status": p.get("status", "Normal"),
                    "explanation": p.get("clinical_definition", ""),
                    "biological_limitations": p.get("biological_limitations", "")
                }
                for p in parameters
            ]

        for p in model_output["parameters"]:
            if isinstance(p, dict):
                raw_status = str(p.get("status", "Normal")).lower()
                if "high" in raw_status or "elevated" in raw_status:
                    p["status"] = "High"
                elif "low" in raw_status or "decreased" in raw_status:
                    p["status"] = "Low"
                elif "border" in raw_status:
                    p["status"] = "Borderline"
                else:
                    p["status"] = "Normal"

        # Ensure mandatory disclaimer is present
        model_output["disclaimer"] = (
            "MANDATORY MEDICAL DISCLAIMER: This automated AI analysis is for educational purposes only. "
            "It does NOT diagnose or conclude diseases. Consult your doctor for clinical advice."
        )
        model_output["ai_engine"] = engine_name
        model_output["report_title"] = model_output.get("report_title") or f"Clinical Laboratory Analysis ({filename})"
        model_output["panels_analyzed"] = rag_context.get("panel_overviews", [])
        model_output["reference_range_limitations"] = rag_context.get("range_limitations", [])
        model_output["authoritative_sources"] = rag_context.get("authoritative_sources", [])
        if "patient_name_detected" not in model_output or not model_output["patient_name_detected"]:
            model_output["patient_name_detected"] = metadata.get("patient_name") or "Registered Patient"
        return model_output

medgemma_connector = MedGemmaConnector()

