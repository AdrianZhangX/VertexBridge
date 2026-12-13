"""
Pure-Python Vertex AI authentication module (zero third-party dependencies).
Supports:
  1. Express Mode API Key (x-goog-api-key)
  2. Service Account JSON (pure-Python RS256 JWT -> OAuth2 access_token with auto-refresh)
  3. Direct Bearer Access Token (e.g. from `gcloud auth print-access-token`)
"""

from __future__ import annotations

import base64
import hashlib
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple


# RFC 8017 DigestInfo prefix for SHA-256
_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex(
    "3031300d060960864801650304020105000420"
)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _der_read_tlv(buf: bytes, offset: int) -> Tuple[int, bytes, int]:
    """Read one ASN.1 DER Tag-Length-Value element."""
    if offset >= len(buf):
        raise ValueError("Unexpected end of DER data")
    tag = buf[offset]
    offset += 1
    if offset >= len(buf):
        raise ValueError("Unexpected end of DER length")
    length_byte = buf[offset]
    offset += 1
    if length_byte < 0x80:
        length = length_byte
    else:
        num_octets = length_byte & 0x7F
        if num_octets == 0 or offset + num_octets > len(buf):
            raise ValueError("Invalid DER length encoding")
        length = int.from_bytes(buf[offset : offset + num_octets], "big")
        offset += num_octets
    end = offset + length
    if end > len(buf):
        raise ValueError("DER value exceeds buffer length")
    return tag, buf[offset:end], end


def _der_read_int(buf: bytes, offset: int) -> Tuple[int, int]:
    tag, val, next_offset = _der_read_tlv(buf, offset)
    if tag != 0x02:
        raise ValueError(f"Expected ASN.1 INTEGER (0x02), got 0x{tag:02x}")
    return int.from_bytes(val, "big"), next_offset


def parse_rsa_private_key_pem(pem_str: str) -> Tuple[int, int]:
    """
    Parse a PEM-encoded PKCS#8 ('BEGIN PRIVATE KEY') or PKCS#1 ('BEGIN RSA PRIVATE KEY')
    RSA private key and return (modulus_n, private_exponent_d).
    """
    lines = [
        line.strip()
        for line in pem_str.strip().splitlines()
        if line.strip() and not line.strip().startswith("-----")
    ]
    der = base64.b64decode("".join(lines))

    # Top-level SEQUENCE
    tag, seq_body, _ = _der_read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("Invalid private key: top-level element is not SEQUENCE")

    # First element is version INTEGER (0)
    _, pos = _der_read_int(seq_body, 0)
    next_tag, next_val, next_pos = _der_read_tlv(seq_body, pos)

    if next_tag == 0x30:
        # PKCS#8 PrivateKeyInfo: version, AlgorithmIdentifier(SEQUENCE), privateKey(OCTET STRING)
        octet_tag, pkcs1_der, _ = _der_read_tlv(seq_body, next_pos)
        if octet_tag != 0x04:
            raise ValueError("Invalid PKCS#8 key: expected OCTET STRING")
        inner_tag, rsa_seq, _ = _der_read_tlv(pkcs1_der, 0)
        if inner_tag != 0x30:
            raise ValueError("Invalid PKCS#8 inner key: expected SEQUENCE")
        _, rpos = _der_read_int(rsa_seq, 0)  # version
        n, rpos = _der_read_int(rsa_seq, rpos)  # modulus
        _, rpos = _der_read_int(rsa_seq, rpos)  # publicExponent
        d, _ = _der_read_int(rsa_seq, rpos)  # privateExponent
        return n, d
    elif next_tag == 0x02:
        # PKCS#1 RSAPrivateKey: version, n, e, d, ...
        n = int.from_bytes(next_val, "big")
        _, rpos = _der_read_int(seq_body, next_pos)  # publicExponent
        d, _ = _der_read_int(seq_body, rpos)  # privateExponent
        return n, d
    else:
        raise ValueError(f"Unsupported private key structure (tag 0x{next_tag:02x})")


def sign_rs256(message: bytes, pem_private_key: str) -> bytes:
    """Compute RSASSA-PKCS1-v1_5 SHA-256 signature in pure Python."""
    n, d = parse_rsa_private_key_pem(pem_private_key)
    k = (n.bit_length() + 7) // 8
    digest = hashlib.sha256(message).digest()
    t = _SHA256_DIGEST_INFO_PREFIX + digest
    if k < len(t) + 11:
        raise ValueError("RSA key too short for SHA-256 signature")
    ps = b"\xff" * (k - len(t) - 3)
    em = b"\x00\x01" + ps + b"\x00" + t
    m = int.from_bytes(em, "big")
    s = pow(m, d, n)
    return s.to_bytes(k, "big")


def build_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    """Create a urllib opener with optional HTTP/HTTPS proxy and default SSL context."""
    handlers: list[Any] = []
    if proxy_url and proxy_url.strip():
        p = proxy_url.strip()
        handlers.append(urllib.request.ProxyHandler({"http": p, "https": p}))
    ssl_ctx = ssl.create_default_context()
    handlers.append(urllib.request.HTTPSHandler(context=ssl_ctx))
    return urllib.request.build_opener(*handlers)


class VertexAuthManager:
    """Thread-safe OAuth2 token cache & credential manager for Vertex AI."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cached_key: Optional[str] = None
        self._cached_token: Optional[str] = None
        self._expires_at: float = 0.0

    def invalidate(self) -> None:
        with self._lock:
            self._cached_key = None
            self._cached_token = None
            self._expires_at = 0.0

    def get_auth_headers(self, config: Dict[str, Any]) -> Dict[str, str]:
        """Return HTTP headers required to authenticate against Vertex AI."""
        mode = config.get("auth_mode", "express_api_key")

        if mode == "express_api_key":
            api_key = (config.get("vertex_api_key") or "").strip()
            if not api_key:
                raise ValueError("未填写 Vertex AI API Key，请在管理页面配置。")
            return {"x-goog-api-key": api_key}

        if mode == "bearer_token":
            token = (config.get("bearer_token") or "").strip()
            if not token:
                raise ValueError("未填写 Vertex AI Access Token，请在管理页面配置。")
            if token.lower().startswith("bearer "):
                token = token[7:].strip()
            return {"Authorization": f"Bearer {token}"}

        if mode == "service_account":
            sa_raw = (config.get("service_account_json") or "").strip()
            if not sa_raw:
                raise ValueError("未填写 Service Account JSON，请在管理页面粘贴或上传密钥文件。")
            try:
                sa = json.loads(sa_raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Service Account JSON 格式无效: {exc}") from exc

            token = self._get_service_account_token(
                sa, proxy_url=config.get("upstream_proxy", "")
            )
            return {"Authorization": f"Bearer {token}"}

        raise ValueError(f"不支持的认证模式: {mode}")

    def _get_service_account_token(
        self, sa: Dict[str, Any], proxy_url: str = ""
    ) -> str:
        client_email = sa.get("client_email", "").strip()
        private_key = sa.get("private_key", "").strip()
        token_uri = sa.get("token_uri", "https://oauth2.googleapis.com/token").strip()
        if not client_email or not private_key:
            raise ValueError("Service Account JSON 缺少 client_email 或 private_key 字段。")

        cache_key = hashlib.sha256(
            f"{client_email}:{private_key[:64]}:{token_uri}".encode("utf-8")
        ).hexdigest()

        now = time.time()
        with self._lock:
            if (
                self._cached_key == cache_key
                and self._cached_token
                and now < self._expires_at - 300
            ):
                return self._cached_token

        # Build JWT assertion
        iat = int(now)
        exp = iat + 3600
        header = {"alg": "RS256", "typ": "JWT"}
        payload = {
            "iss": client_email,
            "scope": "https://www.googleapis.com/auth/cloud-platform",
            "aud": token_uri,
            "iat": iat,
            "exp": exp,
        }
        signing_input = (
            f"{_b64url(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
            f"{_b64url(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
        ).encode("ascii")
        signature = sign_rs256(signing_input, private_key)
        assertion = f"{signing_input.decode('ascii')}.{_b64url(signature)}"

        form_body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            token_uri,
            data=form_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        opener = build_opener(proxy_url)
        try:
            with opener.open(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"获取 Google OAuth2 Token 失败 (HTTP {exc.code}): {err_body}"
            ) from exc
        except Exception as exc:
            raise RuntimeError(f"连接 Google OAuth2 服务失败: {exc}") from exc

        access_token = data.get("access_token")
        if not access_token:
            raise RuntimeError(f"OAuth2 响应中未包含 access_token: {data}")

        expires_in = int(data.get("expires_in", 3600))
        with self._lock:
            self._cached_key = cache_key
            self._cached_token = access_token
            self._expires_at = time.time() + expires_in

        return access_token


def build_vertex_url(
    config: Dict[str, Any], model: str, stream: bool
) -> Tuple[str, str]:
    """
    Build the Vertex AI endpoint URL and return (url, protocol).
    protocol is either:
      - 'vertex_gemini': native Vertex AI Gemini generateContent / streamGenerateContent
      - 'vertex_openai': Vertex AI OpenAI-compatible endpoint (for partner/open models with '/')
    """
    mode = config.get("auth_mode", "express_api_key")
    clean_model = model.strip()
    if clean_model.startswith("models/"):
        clean_model = clean_model[len("models/") :]

    action = "streamGenerateContent?alt=sse" if stream else "generateContent"

    # Express Mode: global endpoint without project/location
    if mode == "express_api_key":
        if "/" in clean_model and clean_model.startswith("google/"):
            clean_model = clean_model[len("google/") :]
        url = (
            f"https://aiplatform.googleapis.com/v1/publishers/google/"
            f"models/{urllib.parse.quote(clean_model, safe='.-_')}:{action}"
        )
        return url, "vertex_gemini"

    # Standard Mode (Service Account or Bearer Token)
    project_id = (config.get("project_id") or "").strip()
    if not project_id and mode == "service_account":
        try:
            sa = json.loads(config.get("service_account_json") or "{}")
            project_id = (sa.get("project_id") or "").strip()
        except Exception:
            pass

    if not project_id:
        raise ValueError("标准模式需要填写 Google Cloud Project ID。")

    location = (config.get("location") or "global").strip() or "global"
    host = (
        "aiplatform.googleapis.com"
        if location == "global"
        else f"{location}-aiplatform.googleapis.com"
    )

    # If model explicitly specifies a non-google publisher (e.g. meta/llama-..., deepseek-ai/...),
    # route through Vertex AI's OpenAI-compatible endpoint.
    if "/" in clean_model and not clean_model.startswith("google/"):
        url = (
            f"https://{host}/v1beta1/projects/{urllib.parse.quote(project_id)}"
            f"/locations/{urllib.parse.quote(location)}/endpoints/openapi/chat/completions"
        )
        return url, "vertex_openai"

    if clean_model.startswith("google/"):
        clean_model = clean_model[len("google/") :]

    url = (
        f"https://{host}/v1/projects/{urllib.parse.quote(project_id)}"
        f"/locations/{urllib.parse.quote(location)}/publishers/google/"
        f"models/{urllib.parse.quote(clean_model, safe='.-_')}:{action}"
    )
    return url, "vertex_gemini"
