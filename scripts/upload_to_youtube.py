#!/usr/bin/env python3
"""fu日常｜YouTube Data API v3 0 元全自動 Shorts 上傳腳本（純 requests，免重型依賴）。

需求環境變數（GitHub Secrets 或本機 .env）：
  - YT_CLIENT_ID
  - YT_CLIENT_SECRET
  - YT_REFRESH_TOKEN
  - YT_PRIVACY_STATUS（可選，預設 private 私人草稿；通過審核後可改 public）
  - YT_PLAYLIST_TITLE（可選，預設「fuDay健康報」，自動搜尋或建立播放清單並加入）
  - YT_PLAYLIST_ID（可選，若指定則直接使用該播放清單 ID）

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
DEFAULT_PLAYLIST_TITLE = "fuDay健康報"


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


def find_or_create_playlist(access_token: str, playlist_title: str) -> tuple[str, str]:
    """在頻道中搜尋同名播放清單；若找不到則自動建立一個新的公開播放清單。"""
    headers = {"Authorization": f"Bearer {access_token}"}
    target = playlist_title.strip()
    fuzzy_match: tuple[str, str] | None = None
    page_token: str | None = None

    while True:
        params: dict[str, Any] = {
            "part": "snippet",
            "mine": "true",
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/playlists",
            headers=headers,
            params=params,
            timeout=20,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"查詢 YouTube 播放清單失敗 ({resp.status_code}): {resp.text}")
        data = resp.json()
        for item in data.get("items", []):
            pid = str(item.get("id", "")).strip()
            ptitle = str((item.get("snippet") or {}).get("title", "")).strip()
            if not pid:
                continue
            if ptitle == target:
                return pid, ptitle
            if fuzzy_match is None and target and target in ptitle:
                fuzzy_match = (pid, ptitle)
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    if fuzzy_match is not None:
        return fuzzy_match

    # 頻道尚未建立該清單，自動新建一個公開播放清單
    create_resp = requests.post(
        "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json={
            "snippet": {
                "title": target,
                "description": "fu日常｜每日健康報 9:16 可愛圖文短片合輯，陪家人一起輕鬆保養每一天。",
                "defaultLanguage": "zh-TW",
            },
            "status": {
                "privacyStatus": "public",
            },
        },
        timeout=20,
    )
    if create_resp.status_code >= 400:
        raise RuntimeError(f"建立 YouTube 播放清單失敗 ({create_resp.status_code}): {create_resp.text}")
    created = create_resp.json()
    return str(created.get("id", "")), target


def add_video_to_playlist(access_token: str, playlist_id: str, video_id: str) -> dict[str, Any]:
    """將指定影片加入指定 YouTube 播放清單。"""
    resp = requests.post(
        "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json={
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {
                    "kind": "youtube#video",
                    "videoId": video_id,
                },
            }
        },
        timeout=20,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"加入 YouTube 播放清單失敗 ({resp.status_code}): {resp.text}")
    return resp.json()


def assign_video_to_target_playlist(access_token: str, video_id: str) -> tuple[str, str]:
    """依環境變數 YT_PLAYLIST_ID 或 YT_PLAYLIST_TITLE（預設「每日健康報」）將影片加入清單。"""
    playlist_id = os.getenv("YT_PLAYLIST_ID", "").strip()
    playlist_title = os.getenv("YT_PLAYLIST_TITLE", DEFAULT_PLAYLIST_TITLE).strip() or DEFAULT_PLAYLIST_TITLE
    if playlist_id:
        resolved_title = playlist_title
    else:
        playlist_id, resolved_title = find_or_create_playlist(access_token, playlist_title)
    add_video_to_playlist(access_token, playlist_id, video_id)
    return playlist_id, resolved_title


HEALTH_CATEGORY_EMOJIS = {
    "飲食與斷食": "🥗",
    "運動與肌肉": "🏃",
    "睡眠與壓力": "🌙",
    "大腦與神經": "🧠",
    "皮膚與抗老化": "✨",
    "前沿科學與特殊保養": "🌿",
}


def pick_health_emoji(category: str, title: str = "") -> str:
    if category in HEALTH_CATEGORY_EMOJIS:
        return HEALTH_CATEGORY_EMOJIS[category]
    if any(k in title for k in ("心臟", "心血管", "血壓")):
        return "❤️"
    if any(k in title for k in ("睡", "失眠", "壓力")):
        return "🌙"
    if any(k in title for k in ("腦", "記憶", "失智", "專注")):
        return "🧠"
    if any(k in title for k in ("跑", "肌", "運動", "散步")):
        return "🏃"
    if any(k in title for k in ("吃", "飲食", "斷食", "血糖", "營養")):
        return "🥗"
    return "💚"


def build_youtube_metadata(payload: dict[str, Any]) -> tuple[str, str, list[str]]:
    raw_title = str(payload.get("title") or "每日健康小知識").strip().rstrip("！!")
    category = str(payload.get("category") or "每日健康").strip()
    article_text = str(payload.get("article_text") or "").strip()
    meta = payload.get("card_meta") or {}
    bullets = [re.sub(r"[【】]", "", str(b)).strip() for b in (meta.get("bullets") or []) if str(b).strip()]
    action_tip = str(meta.get("action_tip") or "").strip()

    emoji = pick_health_emoji(category, raw_title)
    prefixed_title = raw_title if raw_title.startswith(tuple(HEALTH_CATEGORY_EMOJIS.values()) + ("💚", "❤️")) else f"{emoji} {raw_title}"
    yt_title = f"{prefixed_title}｜fu日常 #Shorts"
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
            f"#Shorts #fu日常 #fuDay健康報 #每日健康報 #{category} #粒線體 #養生 #長輩友善",
        ]
    )
    tags = ["Shorts", "fu日常", "fuDay健康報", "每日健康報", category, "粒線體", "養生", "健康知識", "台灣"]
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

    # 支援直接把已上傳的影片補加到播放清單：python scripts/upload_to_youtube.py --add-existing <VIDEO_ID>
    if len(sys.argv) >= 3 and sys.argv[1] == "--add-existing":
        existing_video_id = sys.argv[2].strip()
        access_token = refresh_youtube_access_token(client_id, client_secret, refresh_token)
        pid, ptitle = assign_video_to_target_playlist(access_token, existing_video_id)
        print(f"✅ 已將影片 {existing_video_id} 加入播放清單「{ptitle}」（ID：{pid}）！", flush=True)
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

    playlist_id = ""
    playlist_title = ""
    if video_id:
        try:
            playlist_id, playlist_title = assign_video_to_target_playlist(access_token, video_id)
            print(f"✅ 已自動加入播放清單「{playlist_title}」（ID：{playlist_id}）", flush=True)
        except Exception as exc:
            print(f"⚠️ 影片已上傳成功，但加入播放清單失敗（請確認授權已包含 youtube 清單權限）：{exc}", flush=True)

    # 將 YouTube Shorts 網址與播放清單資訊回寫至當日 archive/YYYY-MM-DD.json（供 Obsidian 同步保存）
    date_str = str(payload.get("date") or "").strip()
    if date_str and shorts_url:
        arch_path = ARCHIVE_DIR / f"{date_str}.json"
        if arch_path.exists():
            arch_data = json.loads(arch_path.read_text(encoding="utf-8"))
            arch_data["youtube_shorts_url"] = shorts_url
            arch_data["youtube_privacy"] = privacy
            if playlist_id:
                arch_data["youtube_playlist_id"] = playlist_id
                arch_data["youtube_playlist_title"] = playlist_title
            arch_path.write_text(json.dumps(arch_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
