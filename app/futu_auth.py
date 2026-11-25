"""富途 OpenAPI 认证（OAuth 2.1 + PKCE）。

- 首次授权用 scripts/futu_auth.py（浏览器点一次）。
- token 存于 ~/.config/tboard/futu.json（600），**不放 .env**（官方建议）。
- access_token 2 小时有效，用 refresh_token 自动续期；refresh_token 默认 14 天。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

API_HOST = "https://webapi.futunn.com"
REDIRECT_URI = "http://127.0.0.1:60355/callback"
DEFAULT_TOKEN_PATH = Path.home() / ".config" / "tboard" / "futu.json"
DEFAULT_KEY_PATH = Path.home() / ".config" / "tboard" / "futu_key.json"


class FutuAuthError(Exception):
    pass


def token_path() -> Path:
    return Path(os.environ.get("FUTU_TOKEN_PATH", str(DEFAULT_TOKEN_PATH)))


def key_path() -> Path:
    return Path(os.environ.get("FUTU_KEY_PATH", str(DEFAULT_KEY_PATH)))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_pkce() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def build_auth_url(client_id: str, challenge: str, state: str) -> str:
    query = urlencode({
        "client_id": client_id,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "state": state,
    })
    return f"{API_HOST}/oauth2/authorize/confirm?{query}"


def register_client(client_name: str = "Tboard Dashboard") -> dict:
    payload = {
        "redirect_uris": [REDIRECT_URI],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": client_name,
    }
    r = httpx.post(f"{API_HOST}/oauth2/register", json=payload, timeout=20)
    r.raise_for_status()
    return r.json()


def exchange_code(client_id: str, code: str, code_verifier: str) -> dict:
    r = httpx.post(
        f"{API_HOST}/oauth2/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": code_verifier,
        },
        timeout=20,
    )
    r.raise_for_status()
    return r.json()


async def refresh_access_token(client_id: str, refresh_token: str) -> dict:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(
            f"{API_HOST}/oauth2/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
            },
        )
    r.raise_for_status()
    return r.json()


# ---------------- token 存储 ----------------

def load_tokens(path: Path | None = None) -> dict:
    p = path or token_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def save_tokens(data: dict, path: Path | None = None) -> None:
    p = path or token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(p)
    os.chmod(p, 0o600)


class TokenManager:
    """读取/自动刷新 access_token。"""

    def __init__(self, path: Path | None = None, client_id: str | None = None):
        self.path = path or token_path()
        self.client_id = client_id or os.environ.get("FUTU_CLIENT_ID", "")

    async def access_token(self) -> str:
        data = load_tokens(self.path)
        if not data.get("access_token"):
            raise FutuAuthError("未授权：请先运行 `uv run python scripts/futu_auth.py` 完成富途授权")

        expires_at = float(data.get("expires_at", 0))
        if time.time() >= expires_at - 120:
            client_id = self.client_id or data.get("client_id", "")
            refresh_token = data.get("refresh_token", "")
            if not (client_id and refresh_token):
                raise FutuAuthError("access_token 已过期且缺少 refresh_token，请重新授权")
            tok = await refresh_access_token(client_id, refresh_token)
            data["access_token"] = tok["access_token"]
            data["expires_at"] = time.time() + float(tok.get("expires_in", 7200))
            if tok.get("scope"):
                data["scope"] = tok["scope"]
                # 权限可能变化，提示调用方
                data["scope_changed"] = True
            save_tokens(data, self.path)
        return data["access_token"]


# ---------------- 传统 API Key（Ed25519 签名）----------------

def load_api_key(path: Path | None = None) -> dict:
    p = path or key_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


class ApiKeySigner:
    """Ed25519 AppKey 签名（官方推荐用于服务端/自有系统）。"""

    def __init__(self, path: Path | None = None):
        cfg = load_api_key(path)
        if not cfg.get("app_key") or not cfg.get("private_key_pem"):
            raise FutuAuthError(f"未找到 AppKey 配置: {path or key_path()}")
        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        self.app_key = cfg["app_key"]
        self._private_key = load_pem_private_key(
            cfg["private_key_pem"].encode(), password=None
        )

    def headers(self, method: str, path: str, query: str = "", body: bytes = b"") -> dict:
        ts = int(time.time() * 1000)
        body_hash = hashlib.sha256(body).hexdigest() if body else ""
        sign_str = f"{ts}\n{method.upper()}\n{path}\n{query}\n{body_hash}"
        signature = base64.b64encode(self._private_key.sign(sign_str.encode())).decode()
        return {
            "X-Api-Key": self.app_key,
            "X-Timestamp": str(ts),
            "X-Nonce": secrets.token_urlsafe(16),
            "Authorization": signature,
        }


class FutuCredentials:
    """优先 API Key；否则回退 OAuth token。"""

    def __init__(self, key: Path | None = None, token: Path | None = None):
        try:
            self.signer: ApiKeySigner | None = ApiKeySigner(key)
        except FutuAuthError:
            self.signer = None
        self.tokens = TokenManager(token)

    @property
    def mode(self) -> str:
        return "API Key" if self.signer else "OAuth"

    async def headers(self, method: str, path: str, query: str = "", body: bytes = b"") -> dict:
        if self.signer is not None:
            return self.signer.headers(method, path, query, body)
        token = await self.tokens.access_token()
        return {"Authorization": f"Bearer {token}"}
