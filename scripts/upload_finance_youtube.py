#!/usr/bin/env python3
"""fu日常｜每日理財報 YouTube Data API v3 0 元全自動 Shorts 上傳腳本。

沿用 fu日常 頻道的永久 OAuth Secrets（YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN），
自動上傳 data/latest_finance_shorts.mp4 為 private 草稿（或 YT_PRIVACY_STATUS），
並自動搜尋或建立名為「每日理財報」（YT_PLAYLIST_TITLE）的公開播放清單加入歸檔。
若尚未設定 YT_REFRESH_TOKEN，會優雅略過（exit 0），絕不影響 LINE 推播。
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from upload_to_youtube import (  # noqa: E402
    add_video_to_playlist,
    load_dotenv,
    refresh_youtube_access_token,
    upload_video_resumable,
)

PAYLOAD_PATH = ROOT_DIR / "data" / "latest_finance_payload.json"
ARCHIVE_DIR = ROOT_DIR / "finance_archive"
DEFAULT_MP4_PATH = ROOT_DIR / "data" / "latest_finance_shorts.mp4"
DEFAULT_PLAYLIST_TITLE = "fuDay理財報"
DEFAULT_PLAYLIST_ID = "PLCjFljJU6zcc"

# 依理財報類別在每部影片標題最前面自動加上財務相關 emoji（在 fu日常頻道一眼辨識）
CATEGORY_FINANCE_EMOJI: dict[str, str] = {
    "定期定額學ETF": "📈",
    "ETF與指數投資": "📈",
    "錢怎麼分開放才穩": "💰",
    "資產配置與風控": "💰",
    "退休金怎麼領最穩": "🏦",
    "退休金與現金流": "🏦",
    "理財心態不衝動": "🪙",
    "行為財務與心態": "🪙",
    "省錢節稅與防詐": "💳",
    "省錢稅務與防詐": "💳",
    "物價利率看荷包": "💵",
    "總經白話解讀": "💵",
    "變有錢的小習慣": "💰",
    "經典理財智慧": "💰",
}


def find_or_create_finance_playlist(access_token: str, playlist_title: str) -> tuple[str, str]:
    """在 fu日常 頻道中搜尋同名播放清單；若找不到則自動建立新的「每日理財報」公開播放清單。"""
    headers = {"Authorization": f"Bearer {access_token}"}
    target = playlist_title.strip()
    fuzzy_match: tuple[str, str] | None = None
    page_token: str | None = None

    while True:
        params: dict[str, Any] = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        resp = requests.get("https://www.googleapis.com/youtube/v3/playlists", headers=headers, params=params, timeout=20)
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

    create_resp = requests.post(
        "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json={
            "snippet": {
                "title": target,
                "description": "fu日常｜每日理財報 9:16 可愛圖文短片合輯，不報明牌、穩健累積，陪台灣家庭安心學理財。",
                "defaultLanguage": "zh-TW",
            },
            "status": {"privacyStatus": "public"},
        },
        timeout=20,
    )
    if create_resp.status_code >= 400:
        raise RuntimeError(f"建立 YouTube 播放清單失敗 ({create_resp.status_code}): {create_resp.text}")
    created = create_resp.json()
    return str(created.get("id", "")), target


def build_finance_youtube_metadata(payload: dict[str, Any]) -> tuple[str, str, list[str]]:
    raw_title = str(payload.get("title") or "每日穩健理財知識").strip().rstrip("！!")
    # 清除標題原本可能誤帶的前導 emoji，避免重複
    raw_title = re.sub(r"^[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f\s]+", "", raw_title).strip() or "每日穩健理財知識"
    category = str(payload.get("category") or "每日理財").strip()
    lead_emoji = CATEGORY_FINANCE_EMOJI.get(category, "💰")
    article_text = str(payload.get("article_text") or "").strip()
    meta = payload.get("card_meta") or {}
    bullets = [re.sub(r"[【】]", "", str(b)).strip() for b in (meta.get("bullets") or []) if str(b).strip()]
    action_tip = re.sub(r"[【】]", "", str(meta.get("action_tip") or "")).strip()

    yt_title = f"{lead_emoji} {raw_title}｜fu日常 每日理財報 #Shorts"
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
            f"#Shorts #fu日常 #每日理財報 #{category} #穩健理財 #ETF #資產配置 #退休規劃 #台灣理財",
        ]
    )
    tags = ["Shorts", "fu日常", "每日理財報", category, "穩健理財", "ETF", "資產配置", "退休金", "台灣理財"]
    return yt_title, "\n".join(desc_parts), tags


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    if os.getenv("DRY_RUN", "").strip().lower() in {"1", "true", "yes"}:
        print("ℹ️ DRY_RUN=true，略過每日理財報 YouTube 上傳。")
        return

    client_id = os.getenv("YT_CLIENT_ID", "").strip()
    client_secret = os.getenv("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("YT_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("ℹ️ 尚未設定 YouTube OAuth Secrets，略過上傳（不影響 LINE 推播）。")
        return

    if not PAYLOAD_PATH.exists():
        print("ℹ️ 找不到 data/latest_finance_payload.json，略過上傳。")
        return
    payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
    if payload.get("skipped"):
        print("ℹ️ 今日每日理財報標記為略過，不上傳 YouTube。")
        return

    mp4_path = Path(os.getenv("YT_MP4_PATH", str(DEFAULT_MP4_PATH)))
    if not mp4_path.exists():
        print(f"ℹ️ 找不到短片檔 {mp4_path}，略過上傳。")
        return

    privacy = os.getenv("YT_PRIVACY_STATUS", "private").strip().lower()
    if privacy not in {"private", "unlisted", "public"}:
        privacy = "private"

    yt_title, yt_desc, yt_tags = build_finance_youtube_metadata(payload)
    print(f"🎬 正在上傳每日理財報 Shorts 至 fu日常 頻道：{yt_title}（狀態：{privacy}）...", flush=True)
    access_token = refresh_youtube_access_token(client_id, client_secret, refresh_token)
    res = upload_video_resumable(
        access_token,
        mp4_path,
        title=yt_title,
        description=yt_desc,
        tags=yt_tags,
        privacy_status=privacy,
        category_id="27",  # Education
    )
    video_id = str(res.get("id") or "").strip()
    shorts_url = f"https://www.youtube.com/shorts/{video_id}" if video_id else ""
    print(f"✅ YouTube 上傳成功：{shorts_url}", flush=True)

    playlist_id = os.getenv("YT_FINANCE_PLAYLIST_ID", DEFAULT_PLAYLIST_ID).strip()
    playlist_title = os.getenv("YT_PLAYLIST_TITLE", DEFAULT_PLAYLIST_TITLE).strip() or DEFAULT_PLAYLIST_TITLE
    resolved_pid = ""
    resolved_ptitle = playlist_title
    if video_id:
        try:
            if playlist_id:
                resolved_pid = playlist_id
            else:
                resolved_pid, resolved_ptitle = find_or_create_finance_playlist(access_token, playlist_title)
            add_video_to_playlist(access_token, resolved_pid, video_id)
            print(f"📂 已加入播放清單：《{resolved_ptitle}》（{resolved_pid}）", flush=True)
        except Exception as exc:
            print(f"⚠️ 加入播放清單失敗（影片本身已成功上傳）：{exc}", file=sys.stderr)

    # 回寫 YouTube 網址至當日 finance_archive/YYYY-MM-DD.json
    date_str = str(payload.get("date") or "").strip()
    if date_str and video_id:
        arch_path = ARCHIVE_DIR / f"{date_str}.json"
        if arch_path.exists():
            arch_data = json.loads(arch_path.read_text(encoding="utf-8"))
            arch_data["youtube_video_id"] = video_id
            arch_data["youtube_shorts_url"] = shorts_url
            arch_data["youtube_privacy"] = privacy
            if resolved_pid:
                arch_data["youtube_playlist_id"] = resolved_pid
                arch_data["youtube_playlist_title"] = resolved_ptitle
            arch_path.write_text(json.dumps(arch_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
