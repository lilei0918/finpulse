#!/usr/bin/env python3
"""富途 OpenAPI 首次授权（OAuth 2.1 + PKCE）。

用法：
    uv run python scripts/futu_auth.py

会在 127.0.0.1:60355 启动一次性回调服务器，并打印授权 URL。
在浏览器打开该 URL、登录富途并授权 `quote:read` 即可。
token 保存到 ~/.config/tboard/futu.json（600）。
"""
from __future__ import annotations

import http.server
import secrets
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.futu_auth import (  # noqa: E402
    FutuAuthError,
    build_auth_url,
    exchange_code,
    load_tokens,
    make_pkce,
    register_client,
    save_tokens,
    token_path,
)

PORT = 60355
_result: dict[str, str | None] = {}
_event = threading.Event()


class CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        qs = parse_qs(parsed.query)
        _result["code"] = qs.get("code", [None])[0]
        _result["state"] = qs.get("state", [None])[0]
        _result["error"] = qs.get("error", [None])[0]
        ok = bool(_result["code"])
        body = ("<h2>授权完成</h2><p>可以关闭此页面，回到终端查看结果。</p>"
                if ok else
                f"<h2>授权失败</h2><p>{_result.get('error')}</p>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())
        _event.set()

    def log_message(self, *args):  # 静音
        pass


def main() -> None:
    path = token_path()
    data = load_tokens(path)
    client_id = data.get("client_id") or ""

    if not client_id:
        print("注册 OAuth 客户端 ...")
        info = register_client()
        client_id = info["client_id"]
        data["client_id"] = client_id
        save_tokens(data, path)
        print(f"  client_id = {client_id}")

    verifier, challenge = make_pkce()
    state = secrets.token_urlsafe(24)
    url = build_auth_url(client_id, challenge, state)

    print("\n" + "=" * 70)
    print("请在浏览器打开以下 URL 并完成富途授权（勾选 quote:read）：")
    print(url)
    print("=" * 70)
    print(f"回调监听: http://127.0.0.1:{PORT}/callback （等待最多 10 分钟）\n")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), CallbackHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        got = _event.wait(timeout=600)
    finally:
        server.shutdown()

    if not got or not _result.get("code"):
        raise FutuAuthError(f"未收到授权回调（error={_result.get('error')}）")
    if _result.get("state") != state:
        raise FutuAuthError("state 不匹配，拒绝本次授权")

    print("收到授权码，换取 token ...")
    tok = exchange_code(client_id, _result["code"], verifier)
    data.update({
        "client_id": client_id,
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token", ""),
        "expires_at": __import__("time").time() + float(tok.get("expires_in", 7200)),
        "scope": tok.get("scope", ""),
    })
    save_tokens(data, path)
    print("✓ 授权成功")
    print("  scope:", data.get("scope"))
    print("  token:", path)


if __name__ == "__main__":
    try:
        main()
    except FutuAuthError as e:
        print(f"✗ {e}", file=sys.stderr)
        sys.exit(1)
