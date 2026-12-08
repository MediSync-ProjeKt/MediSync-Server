import base64
import hashlib
import hmac
import json
import os
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional
from fastapi import Header, Request, HTTPException
from fastapi.responses import JSONResponse

# Known scraper, automated vulnerability scanner, and hostile bot signatures
BLOCKED_USER_AGENTS = [
    "sqlmap", "nikto", "nmap", "masscan", "zgrab", "gobuster",
    "dirbuster", "wpscan", "havij", "acunetix", "netsparker",
    "nessus", "metasploit", "python-urllib", "scrapy", "mechanize",
    "libwww-perl", "autoit", "morfeus", "zmeu", "babygrid"
]

class InMemoryRateLimiter:
    """
    Sliding window per-IP rate limiter to protect against bot DDoS and rapid scraping.
    """
    def __init__(self, window_seconds: int = 60, max_requests: int = 60, max_post_requests: int = 15):
        self.window_seconds = window_seconds
        self.max_requests = max_requests
        self.max_post_requests = max_post_requests
        self.requests: Dict[str, List[float]] = defaultdict(list)
        self.post_requests: Dict[str, List[float]] = defaultdict(list)
        self.last_cleanup = time.time()

    def _cleanup(self, now: float):
        if now - self.last_cleanup > 300: # Clean up every 5 minutes
            cutoff = now - self.window_seconds
            for ip in list(self.requests.keys()):
                self.requests[ip] = [t for t in self.requests[ip] if t > cutoff]
                if not self.requests[ip]:
                    del self.requests[ip]
            for ip in list(self.post_requests.keys()):
                self.post_requests[ip] = [t for t in self.post_requests[ip] if t > cutoff]
                if not self.post_requests[ip]:
                    del self.post_requests[ip]
            self.last_cleanup = now

    def check_rate_limit(self, ip: str, method: str) -> Optional[JSONResponse]:
        now = time.time()
        self._cleanup(now)
        cutoff = now - self.window_seconds

        # Clean old timestamps for this IP
        self.requests[ip] = [t for t in self.requests[ip] if t > cutoff]
        self.post_requests[ip] = [t for t in self.post_requests[ip] if t > cutoff]

        # Check total requests
        if len(self.requests[ip]) >= self.max_requests:
            return JSONResponse(
                status_code=429,
                content={
                    "error": "Rate limit exceeded",
                    "detail": "Too many requests from this client. MediSync anti-bot protection triggered.",
                    "retry_after_seconds": self.window_seconds
                },
                headers={"Retry-After": str(self.window_seconds)}
            )

        # Stricter limit on POST/mutations (upload, book appointment)
        if method.upper() in ["POST", "PUT", "DELETE"]:
            if len(self.post_requests[ip]) >= self.max_post_requests:
                return JSONResponse(
                    status_code=429,
                    content={
                        "error": "Submission rate limit exceeded",
                        "detail": "Form submission rate limit exceeded. Anti-spam bot protection triggered.",
                        "retry_after_seconds": self.window_seconds
                    },
                    headers={"Retry-After": str(self.window_seconds)}
                )
            self.post_requests[ip].append(now)

        self.requests[ip].append(now)
        return None

rate_limiter = InMemoryRateLimiter()

def inspect_request_for_bots(request: Request) -> Optional[JSONResponse]:
    """
    Validates request against known malicious bot signatures, headers, and rate limits.
    """
    # 1. Extract IP
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    else:
        client_ip = request.client.host if request.client else "127.0.0.1"

    # 2. Check User-Agent
    user_agent = (request.headers.get("user-agent") or "").lower()
    
    # Missing or empty User-Agent on write requests is typical of simple bot scripts
    if request.method in ["POST", "PUT", "DELETE"] and not user_agent:
        return JSONResponse(
            status_code=403,
            content={"error": "Forbidden", "detail": "Invalid or missing User-Agent header (Bot detected)."}
        )

    # Check for known hostile bot signatures
    for bad_ua in BLOCKED_USER_AGENTS:
        if bad_ua in user_agent:
            return JSONResponse(
                status_code=403,
                content={"error": "Access Denied", "detail": f"Automated bot signature identified ({bad_ua}). Access blocked."}
            )

    # 3. Rate limiting check
    limit_resp = rate_limiter.check_rate_limit(client_ip, request.method)
    if limit_resp:
        return limit_resp

    return None

def verify_honeypot(trap_value: Optional[str]):
    """
    Honeypot verification: Legitimate human users will leave hidden trap fields empty.
    Automated web spambots fill all input elements.
    """
    if trap_value and trap_value.strip():
        raise HTTPException(
            status_code=400,
            detail="Automated bot submission detected via honeypot trap."
        )


# ----------------- Signed HS256 JWT Authentication & RBAC -----------------

JWT_SECRET = os.getenv("MEDISYNC_JWT_SECRET", "medisync-dev-secret-change-in-prod")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_access_token(user: Dict[str, Any], expires_seconds: int = 259200) -> str:
    """Issues an HS256 JWT containing uid, role, email, name, doctor_id, and exp."""
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    now = int(time.time())
    payload_dict = {
        "uid": user.get("uid", ""),
        "role": user.get("role", "patient"),
        "email": user.get("email", ""),
        "name": user.get("name", ""),
        "doctor_id": user.get("doctor_id"),
        "iat": now,
        "exp": now + expires_seconds,
    }
    payload = _b64url_encode(json.dumps(payload_dict).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def create_share_token(claims: Dict[str, Any], expires_seconds: int = 900) -> str:
    """Issues a short-lived HS256 JWT (default 15 min) for QR/token medical data sharing."""
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    now = int(time.time())
    payload_dict = {
        **claims,
        "iat": now,
        "exp": now + expires_seconds,
    }
    payload = _b64url_encode(json.dumps(payload_dict).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def verify_access_token(token: str) -> Dict[str, Any]:
    """Verifies an HS256 JWT signature and expiration, returning the payload claims."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Malformed token")
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(expected_sig, _b64url_decode(sig_b64)):
            raise ValueError("Invalid signature")
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        return payload
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")


async def get_current_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """FastAPI dependency that requires a valid Bearer JWT."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required (missing Bearer token)")
    token = authorization.split(" ", 1)[1].strip()
    return verify_access_token(token)


def require_doctor(user: Dict[str, Any]) -> Dict[str, Any]:
    if user.get("role") != "doctor":
        raise HTTPException(status_code=403, detail="Doctor role required for this action")
    return user


