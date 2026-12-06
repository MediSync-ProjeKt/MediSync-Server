import os
import re
import math
import hashlib
import httpx
from typing import Any, Dict, List, Optional, Tuple

AI_STUDIO_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
VERTEX_EXPRESS_BASE_URL = "https://aiplatform.googleapis.com/v1/publishers/google/models"

DEFAULT_GEMINI_MODELS = [
    "gemini-3-flash-preview",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.8-flash",
    "gemini-flash-latest",
    "gemini-2.5-flash",
]


class GeminiEndpointClient:
    """
    Unified REST client supporting Google Gemini API keys (both `AIza...` and `AQ....` tokens)
    across AI Studio (`generativelanguage.googleapis.com`) and Vertex AI Express (`aiplatform.googleapis.com`),
    with automatic model fallback and working-model caching.
    """

    def __init__(self):
        self.last_error: Optional[str] = None
        self.last_model: Optional[str] = None
        self._working_base: Optional[str] = None
        self._working_model: Optional[str] = None

    @staticmethod
    def get_key_mode(api_key: str) -> str:
        key = (api_key or "").strip()
        if not key:
            return "none"
        if key.startswith("AQ."):
            return "gemini_aq_key"
        return "ai_studio"

    @staticmethod
    def build_generate_url(api_key: str, model_name: str, base_url: Optional[str] = None) -> str:
        base = base_url or AI_STUDIO_BASE_URL
        return f"{base}/{model_name}:generateContent?key={api_key}"

    @staticmethod
    def normalize_payload_for_vertex(payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Ensures payload uses camelCase keys (`systemInstruction`, `toolConfig`, `generationConfig`)
        accepted by both Vertex AI Express v1 and Gemini AI Studio v1beta.
        """
        normalized = dict(payload)
        key_map = {
            "system_instruction": "systemInstruction",
            "tool_config": "toolConfig",
            "generation_config": "generationConfig",
        }
        for old_k, new_k in key_map.items():
            if old_k in normalized and new_k not in normalized:
                normalized[new_k] = normalized.pop(old_k)

        gen_cfg = normalized.get("generationConfig")
        if isinstance(gen_cfg, dict) and "response_mime_type" in gen_cfg and "responseMimeType" not in gen_cfg:
            gen_cfg = dict(gen_cfg)
            gen_cfg["responseMimeType"] = gen_cfg.pop("response_mime_type")
            normalized["generationConfig"] = gen_cfg

        return normalized

    async def generate_content(
        self,
        api_key: str,
        payload: Dict[str, Any],
        models: Optional[List[str]] = None,
        timeout: float = 35.0,
        client: Optional[httpx.AsyncClient] = None
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """
        Sends generateContent across candidate models and base endpoints.
        Returns (response_json, model_used).
        """
        key = (api_key or "").strip()
        if not key:
            return None, None

        model_list = list(models or DEFAULT_GEMINI_MODELS)
        if self._working_model and self._working_model in model_list:
            model_list.remove(self._working_model)
            model_list.insert(0, self._working_model)

        base_urls = [AI_STUDIO_BASE_URL]
        if key.startswith("AQ."):
            base_urls.append(VERTEX_EXPRESS_BASE_URL)
        if self._working_base and self._working_base in base_urls:
            base_urls.remove(self._working_base)
            base_urls.insert(0, self._working_base)

        clean_payload = self.normalize_payload_for_vertex(payload)
        self.last_error = None

        async def _send(http_client: httpx.AsyncClient) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
            for base_url in base_urls:
                for model_name in model_list:
                    url = self.build_generate_url(key, model_name, base_url=base_url)
                    try:
                        resp = await http_client.post(
                            url,
                            json=clean_payload,
                            headers={"Content-Type": "application/json"}
                        )
                        if resp.status_code == 200:
                            self.last_model = model_name
                            self._working_model = model_name
                            self._working_base = base_url
                            self.last_error = None
                            return resp.json(), model_name

                        err_snippet = (resp.text or "")[:240].replace(key, "[REDACTED]")
                        self.last_error = f"HTTP {resp.status_code} ({model_name}): {err_snippet}"
                        if resp.status_code in (404, 429, 500, 503):
                            continue
                        # Auth/bad-request on this base_url -> break to next base_url
                        print(f"Gemini endpoint error: {self.last_error}")
                        break
                    except Exception as exc:
                        self.last_error = f"{type(exc).__name__}: {str(exc).replace(key, '[REDACTED]')}"
                        print(f"Gemini HTTP call exception: {self.last_error}")
            return None, None

        if client is not None:
            return await _send(client)

        async with httpx.AsyncClient(timeout=timeout) as owned_client:
            return await _send(owned_client)

    @staticmethod
    def compute_local_embedding(text: str, dim: int = 256) -> List[float]:
        """
        Deterministic L2-normalized semantic projection combining word unigrams and
        character 3-grams for fast zero-dependency hybrid similarity.
        """
        vec = [0.0] * dim
        clean = re.sub(r"\s+", " ", (text or "").lower()).strip()
        if not clean:
            return vec

        words = re.findall(r"[a-z0-9]+", clean)
        for w in words:
            digest = hashlib.blake2b(f"w:{w}".encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * (1.5 if len(w) >= 4 else 1.0)

        padded = f" {clean} "
        for i in range(max(0, len(padded) - 2)):
            gram = padded[i:i + 3]
            digest = hashlib.blake2b(f"g:{gram}".encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * 0.45

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    @staticmethod
    def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        return sum(a * b for a, b in zip(vec_a, vec_b))

    async def embed_text(
        self,
        api_key: str,
        text: str,
        model: str = "gemini-embedding-001",
        timeout: float = 15.0
    ) -> List[float]:
        """
        Generates a dense embedding via Gemini `embedContent` when an API key is provided,
        falling back to deterministic local embeddings if unavailable.
        """
        key = (api_key or "").strip()
        if not key:
            return self.compute_local_embedding(text)

        url = f"{AI_STUDIO_BASE_URL}/{model}:embedContent?key={key}"
        payload = {"model": f"models/{model}", "content": {"parts": [{"text": text[:4000]}]}}
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, json=payload, headers={"Content-Type": "application/json"})
                if resp.status_code == 200:
                    values = resp.json().get("embedding", {}).get("values", [])
                    if values:
                        norm = math.sqrt(sum(v * v for v in values))
                        return [v / norm for v in values] if norm > 0 else values
        except Exception:
            pass
        return self.compute_local_embedding(text)


gemini_client = GeminiEndpointClient()
