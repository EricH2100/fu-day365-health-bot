#!/usr/bin/env python3
"""fu日常｜將當日生成的 Shorts MP4 暫掛至 GitHub Release 滾動中轉區（保留 7 天自動清理）並清掉暫存檔。

使用 GitHub Actions 內建 GITHUB_TOKEN（免額外金鑰、0 元、不佔 Git 倉庫體積）：
  1. 確認滾動 Release tag `shorts-dropoff` 存在。
  2. 上傳 `data/latest_shorts.mp4` 為 `fu_daily_shorts_YYYY-MM-DD.mp4`（同名自動覆蓋）。
  3. 自動清理超過 7 天的舊暫存資產。
  4. 將下載網址寫入 `archive/YYYY-MM-DD.json` 的 `shorts_download_url`（供 Mac 自動移入桌面短片資料夾）。
  5. 立刻刪除執行機上的暫存檔 `data/latest_shorts.mp4` 與 `data/latest_raw_art.jpg`。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_payload.json"
ARCHIVE_DIR = ROOT_DIR / "archive"
SHORTS_PATH = ROOT_DIR / "data" / "latest_shorts.mp4"
RAW_ART_PATH = ROOT_DIR / "data" / "latest_raw_art.jpg"
RELEASE_TAG = "shorts-dropoff"
KEEP_DAYS = 7


def cleanup_temp_files() -> None:
    for p in (SHORTS_PATH, RAW_ART_PATH):
        if p.exists():
            p.unlink(missing_ok=True)
            print(f"🧹 已清理暫存檔：{p.name}", flush=True)


def main() -> None:
    try:
        if not SHORTS_PATH.exists():
            print("ℹ️ 找不到 data/latest_shorts.mp4，略過中轉上傳。")
            return

        token = os.getenv("GITHUB_TOKEN", "").strip()
        repo = os.getenv("GITHUB_REPOSITORY", "EricH2100/fu-day365-health-bot").strip()
        if not token:
            print("ℹ️ 未提供 GITHUB_TOKEN，略過中轉上傳。")
            return

        date_str = ""
        if PAYLOAD_PATH.exists():
            payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
            if payload.get("skipped"):
                return
            date_str = str(payload.get("date") or "").strip()
        if not date_str:
            date_str = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        api_base = f"https://api.github.com/repos/{repo}"

        # 1. 取得或建立滾動 Release
        rel_resp = requests.get(f"{api_base}/releases/tags/{RELEASE_TAG}", headers=headers, timeout=20)
        if rel_resp.status_code == 404:
            rel_resp = requests.post(
                f"{api_base}/releases",
                headers=headers,
                json={
                    "tag_name": RELEASE_TAG,
                    "name": "fu日常 Shorts 桌面同步暫存中轉站（7 天自動清理）",
                    "body": "提供 Mac 本機 sync_from_cloud.py 將每日生成的 9:16 短片自動移入桌面短片資料夾，超過 7 天自動刪除暫存。",
                    "draft": False,
                    "prerelease": True,
                },
                timeout=20,
            )
        rel_resp.raise_for_status()
        rel = rel_resp.json()
        rel_id = rel["id"]
        upload_url_tpl = rel["upload_url"].split("{", 1)[0]
        asset_name = f"fu_daily_shorts_{date_str}.mp4"

        # 2. 移除同名舊資產與超過 7 天的舊暫存
        cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
        assets_resp = requests.get(f"{api_base}/releases/{rel_id}/assets", headers=headers, timeout=20)
        if assets_resp.ok:
            for asset in assets_resp.json() or []:
                aname = str(asset.get("name") or "")
                aid = asset.get("id")
                created = str(asset.get("created_at") or "")
                expired = False
                try:
                    if created:
                        expired = datetime.fromisoformat(created.replace("Z", "+00:00")) < cutoff
                except Exception:
                    pass
                if aname == asset_name or expired:
                    requests.delete(f"{api_base}/releases/assets/{aid}", headers=headers, timeout=15)
                    print(f"🧹 已清理雲端舊中轉檔：{aname}", flush=True)

        # 3. 上傳當日 MP4 資產
        with SHORTS_PATH.open("rb") as f:
            up_resp = requests.post(
                f"{upload_url_tpl}?name={asset_name}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "Content-Type": "video/mp4",
                },
                data=f,
                timeout=120,
            )
        up_resp.raise_for_status()
        download_url = str(up_resp.json().get("browser_download_url") or "")
        print(f"✅ 已將當日短片掛至桌面中轉區：{download_url}", flush=True)

        # 4. 回寫下載網址至 archive/YYYY-MM-DD.json
        arch_path = ARCHIVE_DIR / f"{date_str}.json"
        if arch_path.exists() and download_url:
            arch_data = json.loads(arch_path.read_text(encoding="utf-8"))
            arch_data["shorts_download_url"] = download_url
            arch_path.write_text(json.dumps(arch_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"⚠️ 短片中轉上傳略過（不影響主流程）：{exc}", file=sys.stderr)
    finally:
        cleanup_temp_files()


if __name__ == "__main__":
    main()
