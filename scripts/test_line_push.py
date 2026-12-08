#!/usr/bin/env python3
"""fu日常｜LINE Business（Messaging API）串接驗證與本機實測推播工具。

用法：
  1. 僅驗證 Token 並查看帳號資訊與本月免費額度（不消耗額度）：
     python scripts/test_line_push.py --verify

  2. 只發一封測試早安報給管理員本人（LINE_ADMIN_USER_ID，絕不打擾訂閱戶）：
     python scripts/test_line_push.py --mode push [--image-url https://...]

  3. 正式群發給所有已加好友的訂閱戶（Broadcast）：
     python scripts/test_line_push.py --mode broadcast [--image-url https://...]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import requests

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(path: Path) -> None:  # type: ignore[misc]
        if not path.exists():
            return
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

ROOT_DIR = Path(__file__).resolve().parent.parent

SAMPLE_ARTICLE_TEXT = """⚠️ 本建議僅供日常衛教與健康參考，不具備醫療診斷或治療效力，身體不適請務必諮詢專業醫師。

早安！這裡是 fu日常 ☀️
今天是 2026年12月8日
飯後在家原地輕鬆超慢跑 10～15 分鐘，小步幅、微微笑、不喘也不痛，既能溫和穩住餐後血糖，也能喚醒肌肉裡的粒線體活力；日常再搭配去五辛全素與溫豆漿植萃保養，簡單又好堅持！

💛 fu日常 · 陪家人一起輕鬆保養每一天"""


def get_headers() -> dict[str, str]:
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("尚未在 .env 填入 LINE_CHANNEL_ACCESS_TOKEN。")
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def verify_connection() -> None:
    headers = get_headers()
    info_resp = requests.get("https://api.line.me/v2/bot/info", headers=headers, timeout=15)
    if info_resp.status_code >= 400:
        raise RuntimeError(f"Token 驗證失敗 ({info_resp.status_code}): {info_resp.text}")
    info = info_resp.json()

    quota_resp = requests.get("https://api.line.me/v2/bot/message/quota", headers=headers, timeout=15)
    used_resp = requests.get("https://api.line.me/v2/bot/message/quota/consumption", headers=headers, timeout=15)
    quota = quota_resp.json() if quota_resp.ok else {}
    used = used_resp.json() if used_resp.ok else {}

    print("✅ LINE Business（Messaging API）連線驗證成功！")
    print(f"   官方帳號名稱：{info.get('displayName')}")
    print(f"   LINE ID：{info.get('basicId')}")
    print(f"   Bot User ID：{info.get('userId')}")
    if quota.get("value") is not None:
        total_q = quota.get("value")
        used_q = used.get("totalUsage", 0)
        print(f"   本月推播額度：已用 {used_q} / 總計 {total_q} 則（剩餘 {max(0, total_q - used_q)} 則）")


def send_test(mode: str, image_url: str, preview_url: str = "") -> None:
    headers = get_headers()
    messages: list[dict[str, Any]] = []
    if image_url:
        if not image_url.startswith("https://"):
            raise RuntimeError("LINE 圖片訊息必須使用 https:// 開頭的公開網址。")
        thumb = preview_url if preview_url.startswith("https://") else image_url
        messages.append(
            {
                "type": "image",
                "originalContentUrl": image_url,
                "previewImageUrl": thumb,
            }
        )
    messages.append({"type": "text", "text": SAMPLE_ARTICLE_TEXT})

    if mode == "push":
        target_id = (os.getenv("LINE_ADMIN_USER_ID") or os.getenv("LINE_TARGET_ID") or "").strip()
        if not target_id:
            raise RuntimeError("使用 push 測試請先在 .env 填入 LINE_ADMIN_USER_ID（Your user ID，U 開頭）。")
        endpoint = "https://api.line.me/v2/bot/message/push"
        payload: dict[str, Any] = {"to": target_id, "messages": messages}
        label = f"單獨推送給管理員（{target_id[:8]}...）"
    else:
        endpoint = "https://api.line.me/v2/bot/message/broadcast"
        payload = {"messages": messages}
        label = "Broadcast 群發給所有訂閱戶"

    print(f"正在發送測試早安報：{label}（共 {len(messages)} 則氣泡，只計 1 則額度）...")
    resp = requests.post(endpoint, headers=headers, json=payload, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"LINE 推播失敗 ({resp.status_code}): {resp.text}")
    print("LINE 回傳：", resp.text)
    print("✅ 發送成功！請打開手機 LINE 查收「fu日常」早安健康報！")


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    parser = argparse.ArgumentParser(description="fu日常 LINE Business 串接驗證與測試推播工具")
    parser.add_argument("--verify", action="store_true", help="僅驗證 Token 與查詢額度，不發送訊息")
    parser.add_argument("--mode", choices=["push", "broadcast"], default="push", help="測試發送模式（預設 push 僅發給管理員）")
    parser.add_argument("--image-url", default="", help="可選：3:4 圖卡原圖公開 HTTPS 網址")
    parser.add_argument("--preview-url", default="", help="可選：3:4 圖卡輕量縮圖公開 HTTPS 網址（< 200KB）")
    args = parser.parse_args()

    try:
        if args.verify:
            verify_connection()
        else:
            verify_connection()
            send_test(mode=args.mode, image_url=args.image_url.strip(), preview_url=args.preview_url.strip())
    except Exception as exc:
        print(f"❌ {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
