#!/usr/bin/env python3
"""fu日常｜一次性 YouTube OAuth 授權助手（取得永久 YT_REFRESH_TOKEN）。

使用方式：
  1. 先將從 Google Cloud Console 下載／複製的 YT_CLIENT_ID 與 YT_CLIENT_SECRET 填入 .env。
  2. 執行：python scripts/youtube_auth_setup.py
  3. 瀏覽器會自動開啟 Google 授權頁，請選擇你的「fu日常」YouTube 頻道並按允許。
  4. 程式會自動收到回調、換取永久 YT_REFRESH_TOKEN 並寫入本機 .env。
"""

from __future__ import annotations

import os
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"
REDIRECT_PORT = 8765
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
SCOPE = "https://www.googleapis.com/auth/youtube"


def read_env_map() -> dict[str, str]:
    env: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def upsert_env(key: str, value: str) -> None:
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    replaced = False
    new_lines = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        new_lines.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def main() -> None:
    env = read_env_map()
    client_id = (os.getenv("YT_CLIENT_ID") or env.get("YT_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("YT_CLIENT_SECRET") or env.get("YT_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        raise SystemExit("請先在 .env 填入 YT_CLIENT_ID 與 YT_CLIENT_SECRET 再執行本腳本。")

    auth_params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "select_account consent",
            "login_hint": os.getenv("YT_LOGIN_HINT", "kdsl2009@gmail.com"),
        }
    )
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{auth_params}"

    holder: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs:
                holder["code"] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(
                    "<h2>✅ 授權成功！</h2><p>已自動取得 fu日常 YouTube 上傳權限，你可以關閉此視窗回到終端。</p>".encode("utf-8")
                )
            else:
                holder["error"] = qs.get("error", ["unknown"])[0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Authorization failed.")

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
    print(f"正在開啟瀏覽器進行 Google 授權，請選擇「fu日常」YouTube 頻道：\n{auth_url}\n", flush=True)
    webbrowser.open(auth_url)

    while "code" not in holder and "error" not in holder:
        server.handle_request()

    if "error" in holder:
        raise SystemExit(f"❌ 授權失敗：{holder['error']}")

    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": holder["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    resp.raise_for_status()
    token_json = resp.json()
    refresh_token = token_json.get("refresh_token", "")
    access_token = token_json.get("access_token", "")
    if not refresh_token:
        raise SystemExit("❌ 未取得 refresh_token（請確認授權頁已點選允許，或到 Google 帳號移除舊授權後重試）。")

    # 驗證授權頻道身分，防止再次選錯帳號
    if access_token:
        ch = requests.get(
            "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        )
        if ch.ok:
            items = ch.json().get("items") or []
            if items:
                cid = items[0].get("id", "")
                ctitle = (items[0].get("snippet") or {}).get("title", "")
                print(f"🔎 授權頻道確認：{ctitle}（ID：{cid}）", flush=True)

    upsert_env("YT_REFRESH_TOKEN", refresh_token)
    print("✅ 已取得永久 YT_REFRESH_TOKEN 並自動寫入本機 .env！")


if __name__ == "__main__":
    main()
