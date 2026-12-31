#!/usr/bin/env python3
"""fu日常｜每週全雲端 PDCA 自我優化分析引擎（0 元、整合 YouTube 觀看／互動／觀眾留言回饋）。

工作流程（每週日台灣時間 20:00 自動執行）：
  1. Check（數據收集與體檢）：
     - 掃描近 7～14 天 archive/*.json（檢查字數、版型 B 結構、深讀版、禁用詞、兜底異常）
     - 透過 YouTube Data API v3 拉取『每日健康報』播放清單所有影片之觀看數、讚數、留言數、實際秒數
     - 透過 commentThreads.list 抓取每支影片的真實觀眾留言內容（許願點菜、疑問、建議吐槽）
     - 拉取 GitHub Actions 近 7 天排程成功率
  2. Plan / Do（Cloudflare 免費 70B 深度診斷）：
     - 對比高觀看 vs 低觀看影片的標題、開頭鉤子、主題與片長
     - 歸納觀眾留言回饋，轉化為下週優先選題與寫作微調規則
  3. Act（安全區全自動微調 ＋ 紅線保護）：
     - 僅更新 prompts/pdca_overrides.json（嚴格型別檢驗、長度上限、紅線禁用詞攔截、Shorts 字數鎖在 120～180 字）
     - 絕不觸碰排程、金鑰、核心上傳邏輯、鎖定童音與畫風
  4. Report（留檔與推播）：
     - 寫出完整繁中週報 reports/weekly_pdca_YYYY-MM-DD.md（供本機自動同步進 Obsidian）
     - 推播精簡 1 屏 PDCA 週報摘要至 LINE_TARGET_ID（非 DRY_RUN 時）
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    from zoneinfo import ZoneInfo

    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parent.parent
ARCHIVE_DIR = ROOT_DIR / "archive"
REPORTS_DIR = ROOT_DIR / "reports"
OVERRIDES_PATH = ROOT_DIR / "prompts" / "pdca_overrides.json"
REPO = "EricH2100/fu-day365-health-bot"
PLAYLIST_ID = os.getenv("YT_PLAYLIST_ID", "PLHkpGd9dHNPM")
CF_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

# 安全區紅線：自動規則絕不可出現以下違規指令或舊設定
REDLINE_TOKENS = [
    "印章",
    "只做一事",
    "只做一件事",
    "fo.lab",
    "fo教練",
    "去五辛",
    "純淨全素",
    "必須吃素",
    "改換配音",
    "修改排程",
    "yt_refresh_token",
    "line_channel_access_token",
]


def load_local_env() -> None:
    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def parse_iso8601_duration(iso_dur: str) -> int:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", iso_dur or "")
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mi * 60 + s


def refresh_yt_token() -> str:
    cid = os.getenv("YT_CLIENT_ID", "").strip()
    csec = os.getenv("YT_CLIENT_SECRET", "").strip()
    rtok = os.getenv("YT_REFRESH_TOKEN", "").strip()
    if not (cid and csec and rtok):
        return ""
    try:
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": cid,
                "client_secret": csec,
                "refresh_token": rtok,
                "grant_type": "refresh_token",
            },
            timeout=20,
        )
        if r.ok:
            return str(r.json().get("access_token") or "")
        print(f"⚠️ YouTube Token 刷新失敗 ({r.status_code}): {r.text[:200]}", file=sys.stderr)
    except Exception as exc:
        print(f"⚠️ YouTube Token 連線異常：{exc}", file=sys.stderr)
    return ""


def collect_recent_archives(days: int = 10) -> list[dict[str, Any]]:
    if not ARCHIVE_DIR.exists():
        return []
    files = sorted(ARCHIVE_DIR.glob("*.json"))[-days:]
    out: list[dict[str, Any]] = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("skipped"):
                continue
            article = str(d.get("article_text") or "")
            deep = str(d.get("deep_dive_text") or "")
            card_meta = d.get("card_meta") or {}
            yt_url = str(d.get("youtube_shorts_url") or "")
            vid_m = re.search(r"/shorts/([A-Za-z0-9_-]{6,})", yt_url)
            issues: list[str] = []
            if len(article) < 160:
                issues.append(f"LINE 正文偏短（{len(article)}字）")
            if "🔍" not in article:
                issues.append("尚為舊版格式（未套版型 B）")
            if not deep:
                issues.append("無 Obsidian 深讀版")
            for bad in ("小貼士", "質量", "視頻"):
                if bad in article or bad in str(card_meta):
                    issues.append(f"含非台灣慣用詞「{bad}」")
            if "【" in str(card_meta.get("action_tip") or ""):
                issues.append("行動條含多餘【】括號")
            out.append(
                {
                    "date": d.get("date", f.stem),
                    "weekday": d.get("weekday", ""),
                    "category": d.get("category", ""),
                    "title": d.get("title", ""),
                    "article_len": len(article),
                    "deep_dive_len": len(deep),
                    "bullets": card_meta.get("bullets") or [],
                    "action_tip": card_meta.get("action_tip") or "",
                    "video_id": vid_m.group(1) if vid_m else "",
                    "issues": issues,
                }
            )
        except Exception as exc:
            print(f"⚠️ 讀取存檔 {f.name} 失敗：{exc}", file=sys.stderr)
    return out


def collect_youtube_metrics_and_comments(access_token: str, archive_vids: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not access_token:
        return [], []
    headers = {"Authorization": f"Bearer {access_token}"}
    vid_ids: list[str] = []
    seen: set[str] = set()

    # 1. 拉取「fuDay健康報」播放清單所有影片 ID
    try:
        pr = requests.get(
            "https://www.googleapis.com/youtube/v3/playlistItems",
            headers=headers,
            params={"part": "snippet", "playlistId": PLAYLIST_ID, "maxResults": 30},
            timeout=20,
        )
        if pr.ok:
            for item in pr.json().get("items") or []:
                vid = str((item.get("snippet") or {}).get("resourceId", {}).get("videoId") or "").strip()
                if vid and vid not in seen:
                    seen.add(vid)
                    vid_ids.append(vid)
    except Exception as exc:
        print(f"⚠️ 讀取播放清單失敗：{exc}", file=sys.stderr)

    for vid in archive_vids:
        if vid and vid not in seen:
            seen.add(vid)
            vid_ids.append(vid)

    if not vid_ids:
        return [], []

    # 2. 批次查詢每支影片觀看數、讚數、留言數與實際秒數
    videos: list[dict[str, Any]] = []
    try:
        vr = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            headers=headers,
            params={"part": "snippet,statistics,contentDetails,status", "id": ",".join(vid_ids[:30])},
            timeout=20,
        )
        if vr.ok:
            for item in vr.json().get("items") or []:
                sn = item.get("snippet") or {}
                st = item.get("statistics") or {}
                cd = item.get("contentDetails") or {}
                status = item.get("status") or {}
                views = int(st.get("viewCount") or 0)
                likes = int(st.get("likeCount") or 0)
                cmts = int(st.get("commentCount") or 0)
                videos.append(
                    {
                        "video_id": item.get("id", ""),
                        "title": str(sn.get("title") or "").replace("｜fu日常 #Shorts", "").strip(),
                        "published_at": str(sn.get("publishedAt") or "")[:10],
                        "privacy": status.get("privacyStatus", ""),
                        "duration_sec": parse_iso8601_duration(cd.get("duration", "")),
                        "views": views,
                        "likes": likes,
                        "comments_count": cmts,
                        "like_rate_pct": round((likes / views * 100.0), 2) if views > 0 else 0.0,
                    }
                )
    except Exception as exc:
        print(f"⚠️ 讀取 YouTube 影片數據失敗：{exc}", file=sys.stderr)

    # 3. 拉取每支影片真實觀眾留言
    all_comments: list[dict[str, Any]] = []
    for v in videos[:15]:
        vid = v["video_id"]
        if v["comments_count"] == 0 and v["views"] == 0:
            continue
        try:
            cr = requests.get(
                "https://www.googleapis.com/youtube/v3/commentThreads",
                headers=headers,
                params={"part": "snippet", "videoId": vid, "maxResults": 20, "order": "time"},
                timeout=15,
            )
            if not cr.ok:
                continue
            for it in cr.json().get("items") or []:
                top = (it.get("snippet") or {}).get("topLevelComment", {}).get("snippet", {})
                text = str(top.get("textOriginal") or top.get("textDisplay") or "").strip()
                if not text:
                    continue
                all_comments.append(
                    {
                        "video_id": vid,
                        "video_title": v["title"],
                        "author": str(top.get("authorDisplayName") or "觀眾"),
                        "likes": int(top.get("likeCount") or 0),
                        "date": str(top.get("publishedAt") or "")[:10],
                        "text": text[:280],
                    }
                )
        except Exception:
            continue

    videos.sort(key=lambda x: (x["views"], x["likes"], x["published_at"]), reverse=True)
    return videos, all_comments


def collect_github_reliability() -> dict[str, Any]:
    try:
        r = requests.get(
            f"https://api.github.com/repos/{REPO}/actions/runs",
            headers={"Accept": "application/vnd.github+json"},
            params={"per_page": 20},
            timeout=20,
        )
        if not r.ok:
            return {"checked": 0, "success": 0, "failure": 0}
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        runs = []
        for run in r.json().get("workflow_runs") or []:
            if "weekly" in str(run.get("name") or "").lower():
                continue
            ts = run.get("created_at", "")
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except Exception:
                continue
            if dt >= cutoff:
                runs.append(run)
        succ = sum(1 for x in runs if x.get("conclusion") == "success")
        fail = sum(1 for x in runs if x.get("conclusion") == "failure")
        return {"checked": len(runs), "success": succ, "failure": fail}
    except Exception:
        return {"checked": 0, "success": 0, "failure": 0}


def call_cloudflare_70b(prompt: str, max_tokens: int = 2000) -> str:
    """優先使用免費 Groq（消耗 0 Cloudflare Neurons），異常時自動切換 Cloudflare 70B。"""
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key:
        for model_id, extra in [
            ("openai/gpt-oss-120b", {"reasoning_effort": "low"}),
            ("qwen/qwen3.8-27b", {}),
            ("openai/gpt-oss-20b", {"reasoning_effort": "low"}),
        ]:
            try:
                gr = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                    json={"model": model_id, "messages": [{"role": "user", "content": prompt}], "max_tokens": max(max_tokens, 3200), **extra},
                    timeout=75,
                )
                gr.raise_for_status()
                choices = gr.json().get("choices") or []
                if choices:
                    raw_txt = str(choices[0].get("message", {}).get("content") or "")
                    txt = re.sub(r"<think>[\s\S]*?</think>", "", raw_txt).strip()
                    if txt:
                        print(f"✅ 已透過免費 Groq ({model_id}) 完成每週健康 PDCA 分析！", flush=True)
                        return txt
            except Exception as exc:
                print(f"⚠️ Groq ({model_id}) 暫時不可用：{exc}", file=sys.stderr)

    acc = os.getenv("CF_ACCOUNT_ID", "").strip()
    tok = os.getenv("CF_API_TOKEN", "").strip()
    if not (acc and tok):
        raise RuntimeError("缺少 GROQ_API_KEY 與 CF_ACCOUNT_ID / CF_API_TOKEN。")
    r = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{CF_TEXT_MODEL}",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        json={"messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens},
        timeout=60,
    )
    r.raise_for_status()
    res = r.json().get("result", {})
    if isinstance(res, dict):
        choices = res.get("choices")
        if isinstance(choices, list) and choices:
            return str(choices[0].get("message", {}).get("content", "")).strip()
        if res.get("response"):
            return str(res["response"]).strip()
    raise RuntimeError(f"Cloudflare 70B 回傳異常：{str(res)[:200]}")


def parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            return json.loads(m.group(0))
        raise


def is_safe_text(text: str) -> bool:
    low = text.lower()
    return not any(tok in low for tok in REDLINE_TOKENS)


def validate_and_merge_overrides(current: dict[str, Any], proposal: dict[str, Any], today_str: str) -> tuple[dict[str, Any], list[str]]:
    """安全區嚴格驗證：只允許合法字串陣列與 120～180 字範圍，攔截紅線違規項。"""
    merged = json.loads(json.dumps(current)) if current else {}
    changes: list[str] = []

    def sanitize_list(val: Any, max_items: int, max_len: int, fallback: list[str]) -> list[str]:
        if not isinstance(val, list):
            return fallback
        out: list[str] = []
        seen_l: set[str] = set()
        for x in val:
            s = re.sub(r"\s+", " ", str(x or "")).strip()[:max_len]
            if not s or not is_safe_text(s) or s in seen_l:
                continue
            seen_l.add(s)
            out.append(s)
            if len(out) >= max_items:
                break
        return out if out else fallback

    for field, limit, max_len in [
        ("extra_writing_rules", 6, 90),
        ("avoid_phrases", 12, 20),
        ("priority_topics_from_comments", 5, 50),
        ("preferred_hook_styles", 4, 80),
        ("extra_rss_keywords", 8, 24),
    ]:
        old_val = list(merged.get(field) or [])
        if field in proposal:
            new_val = sanitize_list(proposal.get(field), limit, max_len, old_val)
            # 確保基本台灣用語禁用詞不被清掉
            if field == "avoid_phrases":
                for core_bad in ("小貼士", "質量", "視頻"):
                    if core_bad not in new_val:
                        new_val.append(core_bad)
            if new_val != old_val:
                merged[field] = new_val
                changes.append(f"`{field}` 更新為 {len(new_val)} 項")

    if isinstance(proposal.get("shorts_target_chars"), dict):
        old_c = merged.get("shorts_target_chars") or {"min": 135, "max": 155}
        try:
            mn = max(120, min(160, int(proposal["shorts_target_chars"].get("min", old_c.get("min", 135)))))
            mx = max(mn + 15, min(180, int(proposal["shorts_target_chars"].get("max", old_c.get("max", 155)))))
            new_c = {"min": mn, "max": mx}
            if new_c != old_c:
                merged["shorts_target_chars"] = new_c
                changes.append(f"`shorts_target_chars` 調整為 {mn}～{mx} 字")
        except Exception:
            pass

    merged["updated_at"] = today_str
    merged["version"] = int(current.get("version", 0)) + (1 if changes else 0)
    return merged, changes


def send_line_summary(text: str) -> None:
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    target = (os.getenv("LINE_TARGET_ID") or os.getenv("LINE_ADMIN_USER_ID") or "").strip()
    if not (token and target):
        print("ℹ️ 尚未設定 LINE 金鑰或對象，略過週報 LINE 通知。")
        return
    r = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"to": target, "messages": [{"type": "text", "text": text[:1500]}]},
        timeout=25,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"LINE 推播週報失敗 ({r.status_code}): {r.text}")
    print("✅ 已推播本週 PDCA 精簡摘要至管理員 LINE！")


def main() -> None:
    load_local_env()
    now_tw = datetime.now(TAIPEI_TZ)
    today_str = now_tw.strftime("%Y-%m-%d")
    dry_run = env_bool("DRY_RUN", default=False)
    apply_changes = env_bool("APPLY_CHANGES", default=True)

    print(f"[{today_str}] 開始執行 fu日常每週 PDCA 自我優化分析（DRY_RUN={dry_run}, APPLY_CHANGES={apply_changes}）...", flush=True)
    archives = collect_recent_archives(days=10)
    yt_token = refresh_yt_token()
    videos, comments = collect_youtube_metrics_and_comments(
        yt_token, [a["video_id"] for a in archives if a.get("video_id")]
    )
    gh_rel = collect_github_reliability()
    current_overrides = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8")) if OVERRIDES_PATH.exists() else {}

    total_views = sum(v["views"] for v in videos)
    total_likes = sum(v["likes"] for v in videos)
    total_comments = sum(v["comments_count"] for v in videos)
    avg_dur = round(sum(v["duration_sec"] for v in videos) / len(videos), 1) if videos else 0.0
    public_count = sum(1 for v in videos if v["privacy"] == "public")
    private_count = sum(1 for v in videos if v["privacy"] == "private")

    print(
        f"📊 數據蒐集完成：近檔 {len(archives)} 篇｜YT 影片 {len(videos)} 支（總觀看 {total_views}、讚 {total_likes}、留言 {total_comments}、擷取真實留言 {len(comments)} 則）｜GitHub 近 7 天 {gh_rel['success']}/{gh_rel['checked']} 成功",
        flush=True,
    )

    analysis_prompt = f"""你是台灣家庭健康頻道「fu日常」的成長顧問與數據主編。請根據以下過去一週的真實系統運行數據、YouTube Shorts 觀看／互動／留言回饋，以及內容體檢結果，執行一次嚴謹務實的 **PDCA 每週自我優化分析**。

【重要安全紅線（不可違反）】
- 對象是一般非素食台灣家庭長輩（禁止建議全素／五辛）。
- 鎖定品牌名「fu日常」、可愛繪本風無印章、台灣曉臻軟萌童音、LINE 版型 B（180～220 字）與 30 秒 Shorts。
- 絕不編造不存在的觀看數字或留言；若本週留言為 0 則，請誠實標註「本週尚無觀眾留言」並改從觀看數、公開狀態、片長與標題吸引力提出具體優化。

【現有安全區規則（prompts/pdca_overrides.json）】
{json.dumps(current_overrides, ensure_ascii=False, indent=2)}

【YouTube Shorts 表現數據（依觀看由高到低）】
{json.dumps(videos, ensure_ascii=False, indent=2)}

【YouTube 真實觀眾留言（共 {len(comments)} 則）】
{json.dumps(comments, ensure_ascii=False, indent=2)}

【近期待檢健康報內容體檢】
{json.dumps(archives, ensure_ascii=False, indent=2)}

【GitHub Actions 近 7 天穩定度】
{json.dumps(gh_rel, ensure_ascii=False)}

請嚴格只回傳一個純 JSON 物件（不要加 ```json 或額外文字），包含以下 3 個欄位：
{{
  "report_markdown": "完整台灣繁體中文 PDCA 週報內容（約 650～950 字，請使用 ### 小標，包含：### 1. 本週 YouTube 與系統體檢總覽 ### 2. 高低觀看歸因分析（具體拆解 Top 3 與 Bottom 3 在『前 3 秒鉤子張力、標題反差感／痛點具體度、片長秒數』上的差異） ### 3. 觀眾留言與互動轉化分析（若留言偏低，點評本週結尾數字投票問句並提出更低門檻的 1/2 投票設計） ### 4. 下週具體 PDCA 調整與量化觀察指標）",
  "line_summary": "給頻道主的精簡週報摘要（220～360 字，不用 Markdown 星號或井號，每點務必用 \\n 換行分段：\\n📊 本週總覽：...\\n🏆 表現最佳：...\\n💬 留言洞察：...\\n🛠️ 下週自動優化：...）",
  "proposed_overrides": {{
    "extra_writing_rules": ["每條必須是具體可執行的寫作／標題規則（嚴禁空泛口號如『增加吸引力/觀看數』，也禁止把標題改回平淡口號），總計 2～4 條"],
    "avoid_phrases": ["小貼士", "質量", "視頻", "總而言之", "從今天開始", "輕鬆保養"],
    "priority_topics_from_comments": ["若有觀眾點菜或高觀看痛點主題方向填 1～3 個，否則空陣列"],
    "preferred_hook_styles": ["必須是具體的 Shorts 流量結構規則（保留『第 1 秒直拋反常識爆點不打招呼』與『結尾 1/2 數字投票破零留言』，嚴禁寫出『什麼是您最關心的健康問題』這類空泛問卷句），總計 2～3 條"],
    "shorts_target_chars": {{"min": 135, "max": 155}},
    "extra_rss_keywords": ["依據高觀看痛點或留言需求加 2～5 個具體健康關鍵字（勿填過泛的『健康』二字）"]
  }}
}}
"""
    raw = call_cloudflare_70b(analysis_prompt, max_tokens=2200)
    ai_out = parse_json_object(raw)

    report_body = str(ai_out.get("report_markdown") or "").strip()
    line_summary = re.sub(r"[*#`]", "", str(ai_out.get("line_summary") or "")).strip()
    proposal = ai_out.get("proposed_overrides") or {}

    new_overrides, change_notes = validate_and_merge_overrides(current_overrides, proposal, today_str)
    if apply_changes and not dry_run and change_notes:
        OVERRIDES_PATH.write_text(json.dumps(new_overrides, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"✅ 已套用安全區 PDCA 自動微調：{'; '.join(change_notes)}", flush=True)
    elif dry_run:
        print(f"[DRY_RUN] 預覽安全區調整（未寫入正式檔）：{change_notes or ['維持現行最佳設定']}", flush=True)
    else:
        print("ℹ️ 本週現行設定表現良好，無須更動安全區參數。", flush=True)

    # 組合完整 Obsidian 友好 Markdown 週報（含真實數據表格）
    yt_table_rows = "\n".join(
        f"| {v['published_at']} | {v['title']} | {v['privacy']} | {v['duration_sec']}s | {v['views']} | {v['likes']} | {v['comments_count']} |"
        for v in videos
    ) or "| - | 尚無影片數據 | - | - | 0 | 0 | 0 |"

    cmt_lines = "\n".join(
        f"- **[{c['date']}｜{c['video_title']}]** {c['author']}：{c['text']}"
        for c in comments
    ) or "- （本週尚無觀眾留言）"

    applied_lines = "\n".join(f"- {c}" for c in change_notes) if change_notes else "- 本週維持現行安全區規則，持續觀察。"

    full_report = f"""---
tags:
  - 健康
  - fu日常
  - 健康報/PDCA週報
  - 數據分析
date: {today_str}
total_views: {total_views}
total_likes: {total_likes}
total_comments: {total_comments}
---
# Metadata
up :: [[210 fu日常每日健康報/INDEX|fu日常每日健康報]]

# fu日常｜每週 PDCA 自我優化週報（{today_str}）

## 一、本週關鍵儀表板

- **YouTube Shorts 追蹤影片數**：{len(videos)} 支（公開 {public_count} 支／草稿未公開 {private_count} 支）
- **累計觀看 / 讚數 / 留言**：**{total_views}** 次觀看 ｜ **{total_likes}** 個讚 ｜ **{total_comments}** 則留言（平均片長 **{avg_dur} 秒**）
- **GitHub Actions 近 7 天穩定度**：成功 **{gh_rel['success']}** 次 ／ 異常 **{gh_rel['failure']}** 次

### YouTube Shorts 表現明細（依觀看排序）

| 發佈日 | 標題 | 狀態 | 秒數 | 觀看 | 讚 | 留言 |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
{yt_table_rows}

### 本週真實觀眾留言紀錄

{cmt_lines}

---

## 二、AI 深度 PDCA 分析結論

{report_body}

---

## 三、本週安全區自動調優紀錄（`prompts/pdca_overrides.json`）

{applied_lines}

```json
{json.dumps(new_overrides, ensure_ascii=False, indent=2)}
```
"""

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / f"weekly_pdca_{today_str}.md"
    if not dry_run:
        report_path.write_text(full_report, encoding="utf-8")
        print(f"✅ 已產出每週 PDCA 報告：{report_path}", flush=True)
    else:
        print(f"[DRY_RUN] 週報預覽長度：{len(full_report)} 字", flush=True)

    line_msg = (
        f"📊 fu日常｜每週 PDCA 優化週報（{today_str}）\n\n"
        f"{line_summary}\n\n"
        f"📂 完整數據表與調整明細已存檔，開機將自動同步至 Obsidian《PDCA週報》。"
    )
    if dry_run:
        print("\n=== 週報摘要預覽 ===\n" + line_msg)
        print("\n=== 完整週報預覽 ===\n" + full_report)
    elif env_bool("ENABLE_PDCA_LINE_PUSH", default=False):
        send_line_summary(line_msg)
    else:
        print("ℹ️ 已設定每週 PDCA 結果僅留檔至 reports/ 與 Obsidian，不推播至 LINE。", flush=True)


if __name__ == "__main__":
    main()
