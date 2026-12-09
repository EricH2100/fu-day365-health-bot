#!/usr/bin/env python3
"""fu日常｜YouTube Data API v3 0 元全自動 Shorts 上傳腳本（純 requests，免重型依賴）。

需求環境變數（GitHub Secrets 或本機 .env）：
  - YT_CLIENT_ID
  - YT_CLIENT_SECRET
  - YT_REFRESH_TOKEN
  - YT_PRIVACY_STATUS（可選，預設 private 私人草稿；通過審核後可改 public）

若尚未設定 YT_REFRESH_TOKEN，腳本會優雅略過（exit 0），絕不影響原本的 LINE 推播流程。
"""

from __future__ import annotations

import json
import os
import re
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
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

ROOT_DIR = Path(__file__).resolve().parent.parent
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_payload.json"
ARCHIVE_DIR = ROOT_DIR / "archive"
DEFAULT_MP4_PATH = ROOT_DIR / "data" / "latest_shorts.mp4"


def refresh_youtube_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"YouTube OAuth Token 刷新失敗 ({resp.status_code}): {resp.text}")
    token = resp.json().get("access_token", "")
    if not token:
        raise RuntimeError("Google OAuth 未回傳 access_token。")
    return str(token)


def upload_video_resumable(
    access_token: str,
    mp4_path: Path,
    *,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "private",
    category_id: str = "26",
) -> dict[str, Any]:
    """使用 YouTube Data API v3 Resumable Upload 上傳 Shorts MP4。"""
    file_size = mp4_path.stat().st_size
    metadata = {
        "snippet": {
            "title": title[:95],
            "description": description[:4800],
            "tags": tags[:15],
            "categoryId": category_id,
            "defaultLanguage": "zh-TW",
            "defaultAudioLanguage": "zh-TW",
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }

    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json=metadata,
        timeout=30,
    )
    if init_resp.status_code >= 400:
        raise RuntimeError(f"YouTube 初始化上傳失敗 ({init_resp.status_code}): {init_resp.text}")

    upload_url = init_resp.headers.get("Location")
    if not upload_url:
        raise RuntimeError("YouTube 未回傳 resumable upload Location。")

    with mp4_path.open("rb") as f:
        up_resp = requests.put(
            upload_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "video/mp4",
                "Content-Length": str(file_size),
            },
            data=f,
            timeout=180,
        )
    if up_resp.status_code >= 400:
        raise RuntimeError(f"YouTube 影片檔案上傳失敗 ({up_resp.status_code}): {up_resp.text}")
    return up_resp.json()


def build_youtube_metadata(payload: dict[str, Any]) -> tuple[str, str, list[str]]:
    raw_title = str(payload.get("title") or "每日健康小知識").strip().rstrip("！!")
    category = str(payload.get("category") or "每日健康").strip()
    article_text = str(payload.get("article_text") or "").strip()
    meta = payload.get("card_meta") or {}
    bullets = [re.sub(r"[【】]", "", str(b)).strip() for b in (meta.get("bullets") or []) if str(b).strip()]
    action_tip = str(meta.get("action_tip") or "").strip()

    yt_title = f"{raw_title}｜fu日常 #Shorts"
    desc_parts = [
        article_text,
        "",
        "📌 本集重點整理：",
        *[f"• {b}" for b in bullets],
    ]
    if action_tip:
        desc_parts.append(f"💛 今日小行動：{action_tip}")
    desc_parts.extend(
        [
            "",
            f"#Shorts #fu日常 #每日健康報 #{category} #粒線體 #養生 #長輩友善 #超慢跑",
        ]
    )
    tags = ["Shorts", "fu日常", "每日健康報", category, "粒線體", "養生", "超慢跑", "健康知識", "台灣"]
    return yt_title, "\n".join(desc_parts), tags


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")

    client_id = os.getenv("YT_CLIENT_ID", "").strip()
    client_secret = os.getenv("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("YT_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("ℹ️ 尚未設定 YouTube 上傳金鑰（YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN），略過 YouTube 上傳。")
        return

    if os.getenv("DRY_RUN", "").strip().lower() in {"1", "true", "yes"}:
        print("[DRY_RUN] 測試模式略過實際上傳 YouTube。")
        return

    mp4_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_MP4_PATH
    if not mp4_path.exists():
        print(f"找不到短片檔案 {mp4_path}，略過 YouTube 上傳。")
        return

    payload: dict[str, Any] = {}
    if PAYLOAD_PATH.exists():
        payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
        if payload.get("skipped") and len(sys.argv) <= 1:
            print("今日標記為略過，不重複上傳 YouTube。")
            return

    privacy = os.getenv("YT_PRIVACY_STATUS", "private").strip() or "private"
    yt_title, yt_desc, yt_tags = build_youtube_metadata(payload)

    print(f"正在刷新 YouTube OAuth Token 並上傳《{yt_title}》（狀態：{privacy}）...", flush=True)
    access_token = refresh_youtube_access_token(client_id, client_secret, refresh_token)
    res = upload_video_resumable(
        access_token,
        mp4_path,
        title=yt_title,
        description=yt_desc,
        tags=yt_tags,
        privacy_status=privacy,
    )
    video_id = res.get("id", "")
    shorts_url = f"https://youtube.com/shorts/{video_id}" if video_id else ""
    print(f"✅ YouTube Shorts 上傳成功！網址：{shorts_url}（狀態：{privacy}）", flush=True)

    # 將 YouTube Shorts 網址回寫至當日 archive/YYYY-MM-DD.json（供 Obsidian 同步保存）
    date_str = str(payload.get("date") or "").strip()
    if date_str and shorts_url:
        arch_path = ARCHIVE_DIR / f"{date_str}.json"
        if arch_path.exists():
            arch_data = json.loads(arch_path.read_text(encoding="utf-8"))
            arch_data["youtube_shorts_url"] = shorts_url
            arch_data["youtube_privacy"] = privacy
            arch_path.write_text(json.dumps(arch_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
