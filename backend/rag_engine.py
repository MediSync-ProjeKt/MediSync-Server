import os
import json
import re
import math
from collections import Counter
from typing import Dict, Any, List, Optional
from .gemini_client import gemini_client

KB_PATH = os.path.join(os.path.dirname(__file__), "knowledge_base", "medical_kb.json")

ENGLISH_STOPWORDS = {
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "are", "is", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "can", "could", "will", "would", "should", "may", "might",
    "the", "and", "but", "for", "nor", "with", "from", "into", "about", "on", "in",
    "at", "to", "of", "my", "me", "your", "this", "that", "these", "those", "any",
    "all", "there", "here", "explain", "tell", "show", "give", "please", "does",
    "mean", "means", "indicate", "report", "value", "values", "level", "levels",
}

# Maps layperson phrasing & clinical synonyms to canonical medical KB concepts
CLINICAL_SYNONYMS: Dict[str, List[str]] = {
    "tired": ["hemoglobin", "ferritin", "tsh", "vitamin", "b12", "oxygen"],
    "fatigue": ["hemoglobin", "ferritin", "tsh", "vitamin", "b12", "iron"],
    "weak": ["hemoglobin", "potassium", "sodium", "vitamin", "b12"],
    "weakness": ["hemoglobin", "potassium", "sodium", "vitamin", "b12"],
    "dizzy": ["hemoglobin", "sodium", "glucose"],
    "clot": ["platelets", "thrombocyte", "hemostasis"],
    "clotting": ["platelets", "thrombocyte", "hemostasis"],
    "bruising": ["platelets", "thrombocyte", "hemostasis"],
    "bleeding": ["platelets", "thrombocyte", "hemostasis"],
    "sugar": ["glucose", "hba1c", "glycemic", "insulin"],
    "diabetic": ["glucose", "hba1c", "metabolic"],
    "diabetes": ["glucose", "hba1c", "metabolic"],
    "jaundice": ["bilirubin", "alt", "ast", "alp", "ggt", "liver"],
    "yellow": ["bilirubin", "liver"],
    "liver": ["alt", "ast", "alp", "bilirubin", "ggt", "albumin", "hepatic"],
    "hepatic": ["alt", "ast", "alp", "bilirubin", "ggt", "albumin"],
    "kidney": ["creatinine", "egfr", "bun", "uric", "sodium", "potassium", "renal"],
    "renal": ["creatinine", "egfr", "bun", "uric", "sodium", "potassium"],
    "filtration": ["egfr", "creatinine", "glomerular"],
    "urine": ["creatinine", "egfr", "bun", "uric"],
    "swelling": ["albumin", "sodium", "creatinine", "egfr"],
    "heart": ["cholesterol", "ldl", "hdl", "triglycerides", "crp", "cardiovascular"],
    "cardiac": ["cholesterol", "ldl", "hdl", "triglycerides", "crp"],
    "thyroid": ["tsh", "t4", "t3", "thyroxine", "pituitary"],
    "hormone": ["tsh", "t4", "t3", "vitamin", "endocrine"],
    "infection": ["wbc", "neutrophils", "lymphocytes", "crp", "leukocyte"],
    "immunity": ["wbc", "neutrophils", "lymphocytes", "vitamin"],
    "inflammation": ["crp", "ferritin", "wbc", "neutrophils"],
    "electrolyte": ["sodium", "potassium", "chloride"],
    "salt": ["sodium", "chloride"],
    "cramp": ["potassium", "sodium", "chloride"],
    "cramps": ["potassium", "sodium", "chloride"],
    "bone": ["vitamin", "alp", "calcium"],
    "sunlight": ["vitamin"],
    "iron": ["ferritin", "hemoglobin", "mcv", "mch", "mchc", "rdw"],
    "anemia": ["hemoglobin", "ferritin", "mcv", "b12", "rdw"],
    "gout": ["uric"],
    "alcohol": ["ggt", "alt", "ast", "mcv", "triglycerides"],
    "dehydration": ["hematocrit", "bun", "creatinine", "sodium", "albumin"],
    "fasting": ["glucose", "triglycerides", "alp", "bilirubin"],
    "biotin": ["tsh", "t4", "t3"],
}


def _tokenize(text: str, drop_stopwords: bool = True) -> List[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    out = []
    for tok in tokens:
        if len(tok) < 2:
            continue
        if drop_stopwords and tok in ENGLISH_STOPWORDS:
            continue
        stem = tok[:-1] if len(tok) > 4 and tok.endswith("s") else tok
        out.append(stem)
    return out


def _expand_query_tokens(query: str) -> List[str]:
    base_tokens = _tokenize(query, drop_stopwords=True)
    if not base_tokens:
        base_tokens = _tokenize(query, drop_stopwords=False)
    expanded = list(base_tokens)
    raw_words = re.findall(r"[a-z0-9]+", (query or "").lower())
    for rw in raw_words:
        if rw in CLINICAL_SYNONYMS:
            for syn in CLINICAL_SYNONYMS[rw]:
                if syn not in expanded:
                    expanded.append(syn)
    return expanded


class HybridRetriever:
    """
    Lightweight pure-Python BM25 + dense/local cosine similarity hybrid retriever.
    """

    def __init__(self, docs_text: List[str], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.n_docs = len(docs_text)
        self.doc_tokens: List[List[str]] = [_tokenize(t, drop_stopwords=True) for t in docs_text]
        self.doc_tfs: List[Counter] = [Counter(tks) for tks in self.doc_tokens]
        self.doc_lens: List[int] = [len(tks) for tks in self.doc_tokens]
        self.avg_len = (sum(self.doc_lens) / self.n_docs) if self.n_docs > 0 else 1.0
        self.doc_vectors: List[List[float]] = [gemini_client.compute_local_embedding(t) for t in docs_text]

        df: Counter = Counter()
        for tks in self.doc_tokens:
            for tok in set(tks):
                df[tok] += 1
        self.idf: Dict[str, float] = {
            tok: math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))
            for tok, freq in df.items()
        }

    def score_all(self, query: str, extra_boosts: Optional[List[float]] = None) -> List[float]:
        if self.n_docs == 0:
            return []

        q_tokens = _expand_query_tokens(query)
        expanded_query_str = f"{query} {' '.join(q_tokens)}"
        q_vec = gemini_client.compute_local_embedding(expanded_query_str)

        bm25_raw = [0.0] * self.n_docs
        for idx in range(self.n_docs):
            tf_map = self.doc_tfs[idx]
            dl = self.doc_lens[idx] or 1
            score = 0.0
            for tok in q_tokens:
                tf = tf_map.get(tok, 0)
                if tf > 0:
                    idf = self.idf.get(tok, 0.5)
                    denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / max(self.avg_len, 1.0)))
                    score += idf * ((tf * (self.k1 + 1.0)) / denom)
            bm25_raw[idx] = score

        max_bm25 = max(bm25_raw) if bm25_raw else 0.0
        cos_scores = [max(0.0, gemini_client.cosine_similarity(q_vec, self.doc_vectors[i])) for i in range(self.n_docs)]
        max_cos = max(cos_scores) if cos_scores else 0.0

        combined: List[float] = []
        for i in range(self.n_docs):
            b_norm = (bm25_raw[i] / max_bm25) if max_bm25 > 0 else 0.0
            c_norm = (cos_scores[i] / max_cos) if max_cos > 0 else 0.0
            hybrid = 0.65 * b_norm + 0.35 * c_norm
            if extra_boosts and i < len(extra_boosts):
                hybrid += extra_boosts[i]
            combined.append(hybrid)

        return combined


class MedicalRAGEngine:
    """
    Hybrid Retrieval-Augmented Generation (RAG) engine for medical laboratory interpretation.
    Combines BM25 lexical scoring, clinical synonym expansion, and semantic cosine similarity
    over both the verified Medical Knowledge Base and sliding-window patient report chunks.
    """

    def __init__(self):
        self.kb = self._load_kb()
        self.indexed_chunks = self._build_knowledge_index()
        self._kb_texts = [
            f"{c.get('title', '')} {c.get('content', '')} {' '.join(c.get('keywords', []))}"
            for c in self.indexed_chunks
        ]
        self._kb_retriever = HybridRetriever(self._kb_texts)

    def _load_kb(self) -> Dict[str, Any]:
        try:
            with open(KB_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"Error loading medical_kb.json in RAG engine: {e}")
            return {"panels": {}, "parameters": {}, "reference_range_limitations_guide": {}}

    def _build_knowledge_index(self) -> List[Dict[str, Any]]:
        """
        Decomposes the medical knowledge base into searchable, modular knowledge documents.
        """
        chunks = []

        # 1. Index Panels
        for panel_id, panel_data in self.kb.get("panels", {}).items():
            chunks.append({
                "chunk_id": f"panel_{panel_id}",
                "type": "panel_overview",
                "panel_id": panel_id,
                "title": panel_data.get("name", ""),
                "content": (
                    f"{panel_data.get('name')}: {panel_data.get('clinical_overview')} "
                    f"Purpose: {panel_data.get('clinical_purpose')} "
                    f"Primary indicators: {', '.join(panel_data.get('primary_indicators', []))}."
                ),
                "source": panel_data.get("reference_source", "Clinical Laboratory Practice"),
                "keywords": [panel_id, panel_data.get("name", "").lower(), "panel", "test", "overview"]
            })

        # 2. Index Parameters
        for param_id, param_data in self.kb.get("parameters", {}).items():
            name = param_data.get("canonical_name", param_id)
            panel = param_data.get("panel", "general")
            content = (
                f"{name} ({param_data.get('unit')}): {param_data.get('clinical_definition')} "
                f"Reference range: {param_data.get('standard_reference_interval')}. "
                f"Elevations context: {param_data.get('elevation_interpretation')} "
                f"Decreased context: {param_data.get('decrease_interpretation')} "
                f"Biological and pre-analytical limitations: {param_data.get('biological_limitations')}"
            )
            keywords = [param_id, name.lower()] + [a.lower() for a in param_data.get("aliases", [])] + [panel]

            chunks.append({
                "chunk_id": f"param_{param_id}",
                "type": "parameter_guide",
                "param_id": param_id,
                "title": name,
                "panel": panel,
                "content": content,
                "doctor_questions": param_data.get("doctor_discussion_points", ""),
                "source": "ADLM Clinical Reference / Tietz Clinical Chemistry",
                "keywords": keywords
            })

        # 3. Index Reference Range Limitations Guide
        guide = self.kb.get("reference_range_limitations_guide", {})
        for idx, principle in enumerate(guide.get("core_principles", [])):
            chunks.append({
                "chunk_id": f"principle_{idx}",
                "type": "reference_limitation",
                "title": principle.get("principle", ""),
                "content": f"{principle.get('principle')}: {principle.get('explanation')}",
                "source": "Clinical Laboratory Standards & Evidence-Based Medicine",
                "keywords": ["reference range", "limitations", "confidence interval", "pre-analytical", "assay", "false positive", "cutoff"]
            })

        # 4. Index Authoritative References
        for idx, ref in enumerate(guide.get("authoritative_references", [])):
            chunks.append({
                "chunk_id": f"ref_{idx}",
                "type": "authoritative_reference",
                "title": ref.get("organization", ""),
                "content": f"{ref.get('organization')} - {ref.get('resource')} ({ref.get('url', '')})",
                "source": ref.get("organization", "Medical Guideline"),
                "keywords": ["source", "reference", "guideline", "citation", ref.get("organization", "").lower()]
            })

        return chunks

    def retrieve_context_for_parameters(self, detected_parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Retrieves matching clinical knowledge chunks for all parameters detected in a patient's report.
        """
        matched_chunks = []
        referenced_panels = set()
        citations = []

        for param in detected_parameters:
            param_id = param.get("id")
            panel_id = param.get("panel")
            if panel_id:
                referenced_panels.add(panel_id)

            for chunk in self.indexed_chunks:
                if chunk.get("type") == "parameter_guide" and chunk.get("param_id") == param_id:
                    matched_chunks.append({
                        "parameter": param.get("name"),
                        "observed_patient_value": param.get("value"),
                        "status": param.get("status"),
                        "clinical_definition": chunk.get("title"),
                        "educational_content": chunk.get("content"),
                        "biological_limitations": chunk.get("content").split("Biological and pre-analytical limitations:")[-1].strip(),
                        "doctor_questions": chunk.get("doctor_questions"),
                        "source": chunk.get("source")
                    })
                    if chunk.get("source") not in citations:
                        citations.append(chunk.get("source"))

        panel_overviews = []
        for panel_id in referenced_panels:
            for chunk in self.indexed_chunks:
                if chunk.get("type") == "panel_overview" and chunk.get("panel_id") == panel_id:
                    panel_overviews.append({
                        "panel_name": chunk.get("title"),
                        "description": chunk.get("content"),
                        "source": chunk.get("source")
                    })
                    if chunk.get("source") not in citations:
                        citations.append(chunk.get("source"))

        limitations = [
            c.get("content") for c in self.indexed_chunks if c.get("type") == "reference_limitation"
        ]
        authoritative_sources = self.kb.get("reference_range_limitations_guide", {}).get("authoritative_references", [])

        return {
            "parameter_contexts": matched_chunks,
            "panel_overviews": panel_overviews,
            "range_limitations": limitations,
            "citations": citations,
            "authoritative_sources": authoritative_sources
        }

    def search_knowledge(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        """
        Hybrid BM25 + semantic cosine + clinical synonym search across the Medical Knowledge Base.
        """
        if not self.indexed_chunks:
            return []

        expanded_tokens = set(_expand_query_tokens(query))
        kw_boosts: List[float] = []
        for chunk in self.indexed_chunks:
            chunk_kws = {kw.lower() for kw in chunk.get("keywords", [])}
            overlap = sum(1 for tok in expanded_tokens if any(tok in kw for kw in chunk_kws))
            kw_boosts.append(0.18 * overlap)

        scores = self._kb_retriever.score_all(query, extra_boosts=kw_boosts)
        ranked = sorted(
            [(scores[i], self.indexed_chunks[i]) for i in range(len(self.indexed_chunks)) if scores[i] > 0.08],
            key=lambda x: x[0],
            reverse=True,
        )
        return [item[1] for item in ranked[:top_k]]

    def build_report_chunks(self, report_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Chunks a patient's medical report into searchable sections:
        metadata, parameters, observations, doctor questions, doctor notes,
        and overlapping 4-line sliding windows over extracted raw text.
        """
        if not report_data:
            return []

        chunks = []
        analysis = report_data.get("analysis", {})

        # 1. Metadata & Summary Chunk
        chunks.append({
            "section": "metadata_and_summary",
            "title": analysis.get("report_title", "Medical Report Overview"),
            "content": (
                f"Patient: {report_data.get('patient_name', 'Unknown')} | "
                f"File: {report_data.get('filename', 'N/A')} | "
                f"Sample Date: {analysis.get('sample_date_detected') or report_data.get('created_at', 'N/A')} | "
                f"Report Notes: {report_data.get('report_notes') or 'None'} | "
                f"Overview: {analysis.get('summary_overview', '')}"
            )
        })

        # 2. Individual Parameters
        for p in analysis.get("parameters", []):
            chunks.append({
                "section": "parameter",
                "title": p.get("name", "Parameter"),
                "status": p.get("status", "Normal"),
                "content": (
                    f"{p.get('name')}: Observed {p.get('value')} | "
                    f"Reference Range: {p.get('reference_range')} | "
                    f"Status: {p.get('status')} | "
                    f"Explanation: {p.get('explanation', '')} | "
                    f"Pre-analytical notes: {p.get('biological_limitations', '')}"
                )
            })

        # 3. General Observations & Doctor Questions
        for idx, obs in enumerate(analysis.get("general_observations", [])):
            chunks.append({
                "section": "observation",
                "title": f"General Observation {idx + 1}",
                "content": obs
            })
        for idx, q in enumerate(analysis.get("questions_for_doctor", [])):
            chunks.append({
                "section": "doctor_question",
                "title": f"Suggested Question {idx + 1}",
                "content": q
            })

        # 4. Doctor Consultation Notes attached to report
        for note in report_data.get("doctor_notes", []):
            chunks.append({
                "section": "doctor_note",
                "title": f"Doctor Note by {note.get('doctor_name', 'Physician')}",
                "content": f"{note.get('doctor_name', 'Physician')} ({note.get('created_at', '')}): {note.get('notes', '')}"
            })

        # 5. Overlapping sliding windows (4 lines, stride 2) + high-precision raw lines
        raw_text = report_data.get("extracted_raw_text", "") or ""
        non_empty_lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
        window_size = 4
        stride = 2

        if len(non_empty_lines) <= window_size:
            for idx, clean_line in enumerate(non_empty_lines):
                chunks.append({
                    "section": "raw_report_line",
                    "title": f"Report Line {idx + 1}",
                    "content": clean_line
                })
        else:
            for start in range(0, len(non_empty_lines), stride):
                window = non_empty_lines[start:start + window_size]
                chunks.append({
                    "section": "raw_report_line",
                    "title": f"Report Section Lines {start + 1}-{start + len(window)}",
                    "content": " | ".join(window)
                })
                if start + window_size >= len(non_empty_lines):
                    break

        return chunks

    def search_report(self, report_data: Optional[Dict[str, Any]], query: str, top_k: int = 8) -> List[Dict[str, Any]]:
        """
        Hybrid BM25 + semantic cosine search across all sections of the patient's active report.
        """
        if not report_data:
            return []

        chunks = self.build_report_chunks(report_data)
        if not chunks:
            return []

        q_tokens = _expand_query_tokens(query)
        if not q_tokens:
            return chunks[:top_k]

        texts = [f"{c.get('title', '')} {c.get('content', '')}" for c in chunks]
        retriever = HybridRetriever(texts)

        boosts = [
            0.12 if c.get("section") in ("parameter", "doctor_note", "metadata_and_summary") else 0.0
            for c in chunks
        ]
        scores = retriever.score_all(query, extra_boosts=boosts)

        ranked = sorted(
            [(scores[i], chunks[i]) for i in range(len(chunks)) if scores[i] > 0.08],
            key=lambda x: x[0],
            reverse=True,
        )
        return [item[1] for item in ranked[:top_k]]


rag_engine = MedicalRAGEngine()
