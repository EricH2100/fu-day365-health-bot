#!/usr/bin/env python3
"""fu日常｜每日理財報每週全雲端 PDCA 自我優化引擎（每週日台灣時間 20:15 自動執行）。

工作流程：
  1. Check（數據收集與體檢）：
     - 掃描近 10 天 finance_archive/*.json（檢查免責聲明、字數、版型 B、深讀版、台灣財經禁用詞、行動條括號）
     - 自動查詢 fu日常 頻道中「每日理財報」播放清單所有影片之觀看數、按讚數、留言數、實際秒數與真實觀眾留言
     - 拉取 GitHub Actions `daily-finance-newsletter.yml` 近 7 天排程成功率
  2. Plan / Do（Cloudflare 免費 70B 深度診斷）：
     - 對比高觀看 vs 低觀看影片的標題、開場鉤子、主題與秒數
     - 歸納真實觀眾留言點菜需求與回饋
  3. Act（安全區全自動微調 ＋ 財經合規紅線保護）：
     - 僅更新 prompts/finance_pdca_overrides.json（嚴格過濾紅線詞、鎖定 Shorts 字數 120～180 字）
  4. Report（留檔與同步）：
     - 產出完整週報 finance_reports/weekly_pdca_YYYY-MM-DD.md（供 Mac 本機自動同步進 Obsidian，預設不推播 LINE）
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
ARCHIVE_DIR = ROOT_DIR / "finance_archive"
REPORTS_DIR = ROOT_DIR / "finance_reports"
OVERRIDES_PATH = ROOT_DIR / "prompts" / "finance_pdca_overrides.json"
REPO = "EricH2100/fu-day365-health-bot"
PLAYLIST_TITLE = os.getenv("YT_PLAYLIST_TITLE", "fuDay理財報").strip() or "fuDay理財報"
DEFAULT_FINANCE_PLAYLIST_ID = "PLCjFljJU6zcc"
CF_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

# 安全區紅線：嚴禁自動規則碰觸財經合規與核心系統設定
REDLINE_TOKENS = [
    "報明牌",
    "推薦個股",
    "買進目標價",
    "保證獲利",
    "當沖",
    "高槓桿",
    "期貨",
    "選擇權",
    "加密貨幣",
    "刪除免責聲明",
    "移除免責聲明",
    "印章",
    "修改排程",
    "改換配音",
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
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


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


def find_playlist_id_by_title(yt_token: str, target_title: str) -> str:
    explicit = os.getenv("YT_FINANCE_PLAYLIST_ID", DEFAULT_FINANCE_PLAYLIST_ID).strip()
    if explicit:
        return explicit
    if not yt_token:
        return ""
    headers = {"Authorization": f"Bearer {yt_token}"}
    page_token: str | None = None
    fuzzy = ""
    while True:
        params: dict[str, Any] = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        r = requests.get("https://www.googleapis.com/youtube/v3/playlists", headers=headers, params=params, timeout=20)
        if not r.ok:
            break
        data = r.json()
        for item in data.get("items", []):
            pid = str(item.get("id") or "").strip()
            ptitle = str((item.get("snippet") or {}).get("title") or "").strip()
            if ptitle == target_title:
                return pid
            if not fuzzy and target_title in ptitle:
                fuzzy = pid
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return fuzzy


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
            if "不構成任何投資建議" not in article:
                issues.append("缺少合規免責聲明")
            if len(article) < 180:
                issues.append(f"LINE 正文偏短（{len(article)}字）")
            if "🔍" not in article or "💡" not in article or "✅" not in article:
                issues.append("版型 B 段落不完整")
            if not deep or len(deep) < 250:
                issues.append("Obsidian 深讀版偏短或缺失")
            for bad in ("通脹", "市盈率", "股息率", "國債", "質量", "小貼士", "視頻", "點贊", "賬戶"):
                if bad in article or bad in str(card_meta) or bad in deep:
                    issues.append(f"含非台灣財經詞「{bad}」")
            if "【" in str(card_meta.get("action_tip") or ""):
                issues.append("底部行動條含多餘【】括號")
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
                    "video_id": vid_m.group(1) if vid_m else str(d.get("youtube_video_id") or ""),
                    "issues": issues,
                }
            )
        except Exception as exc:
            print(f"⚠️ 讀取理財存檔 {f.name} 失敗：{exc}", file=sys.stderr)
    return out


def collect_youtube_metrics_and_comments(
    yt_token: str, fallback_video_ids: list[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not yt_token:
        return [], []
    headers = {"Authorization": f"Bearer {yt_token}"}
    video_ids: list[str] = []

    playlist_id = find_playlist_id_by_title(yt_token, PLAYLIST_TITLE)
    if playlist_id:
        page_token: str | None = None
        while len(video_ids) < 50:
            params: dict[str, Any] = {"part": "contentDetails", "playlistId": playlist_id, "maxResults": 50}
            if page_token:
                params["pageToken"] = page_token
            r = requests.get("https://www.googleapis.com/youtube/v3/playlistItems", headers=headers, params=params, timeout=20)
            if not r.ok:
                break
            data = r.json()
            for item in data.get("items", []):
                vid = str((item.get("contentDetails") or {}).get("videoId") or "").strip()
                if vid and vid not in video_ids:
                    video_ids.append(vid)
            page_token = data.get("nextPageToken")
            if not page_token:
                break

    for vid in fallback_video_ids:
        if vid and vid not in video_ids:
            video_ids.append(vid)
    if not video_ids:
        return [], []

    videos: list[dict[str, Any]] = []
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            headers=headers,
            params={"part": "snippet,statistics,contentDetails,status", "id": ",".join(batch)},
            timeout=20,
        )
        if not r.ok:
            continue
        for item in r.json().get("items", []):
            snip = item.get("snippet") or {}
            stats = item.get("statistics") or {}
            cd = item.get("contentDetails") or {}
            st = item.get("status") or {}
            videos.append(
                {
                    "video_id": item.get("id", ""),
                    "title": str(snip.get("title") or ""),
                    "published_at": str(snip.get("publishedAt") or "")[:10],
                    "privacy": str(st.get("privacyStatus") or ""),
                    "duration_sec": parse_iso8601_duration(str(cd.get("duration") or "")),
                    "views": int(stats.get("viewCount") or 0),
                    "likes": int(stats.get("likeCount") or 0),
                    "comments_count": int(stats.get("commentCount") or 0),
                }
            )
    videos.sort(key=lambda x: (x["views"], x["likes"], x["published_at"]), reverse=True)

    comments: list[dict[str, Any]] = []
    for v in videos[:20]:
        if v["comments_count"] <= 0:
            continue
        try:
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/commentThreads",
                headers=headers,
                params={"part": "snippet", "videoId": v["video_id"], "maxResults": 10, "order": "time", "textFormat": "plainText"},
                timeout=15,
            )
            if not r.ok:
                continue
            for th in r.json().get("items", []):
                top = ((th.get("snippet") or {}).get("topLevelComment") or {}).get("snippet") or {}
                txt = str(top.get("textDisplay") or "").strip()
                if txt:
                    comments.append(
                        {
                            "video_title": v["title"][:40],
                            "author": str(top.get("authorDisplayName") or "觀眾"),
                            "date": str(top.get("publishedAt") or "")[:10],
                            "text": txt[:240],
                        }
                    )
        except Exception:
            pass
    return videos, comments


def collect_github_reliability() -> dict[str, Any]:
    url = f"https://api.github.com/repos/{REPO}/actions/workflows/daily-finance-newsletter.yml/runs?per_page=14"
    try:
        r = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=15)
        if not r.ok:
            return {"checked": 0, "success": 0, "failure": 0}
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        success = failure = 0
        for run in r.json().get("workflow_runs", []):
            created = str(run.get("created_at") or "")
            if created:
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                if dt < cutoff:
                    continue
            concl = str(run.get("conclusion") or "")
            if concl == "success":
                success += 1
            elif concl in {"failure", "timed_out"}:
                failure += 1
        return {"checked": success + failure, "success": success, "failure": failure}
    except Exception:
        return {"checked": 0, "success": 0, "failure": 0}


def call_cloudflare_70b(prompt: str, max_tokens: int = 2200) -> str:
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
                        print(f"✅ 已透過免費 Groq ({model_id}) 完成每週理財 PDCA 分析！", flush=True)
                        return txt
            except Exception as exc:
                print(f"⚠️ Groq ({model_id}) 暫時不可用：{exc}", file=sys.stderr)

    acc = os.getenv("CF_ACCOUNT_ID", "").strip()
    tok = os.getenv("CF_API_TOKEN", "").strip()
    if not (acc and tok):
        raise RuntimeError("未設定 GROQ_API_KEY 與 CF_ACCOUNT_ID / CF_API_TOKEN，無法執行雲端 PDCA 分析。")
    r = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{CF_TEXT_MODEL}",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        json={"messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens},
        timeout=70,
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


def contains_redline(text: str) -> bool:
    low = text.lower()
    return any(tok.lower() in low for tok in REDLINE_TOKENS)


def validate_and_merge_overrides(
    current: dict[str, Any], proposal: dict[str, Any], today_str: str
) -> tuple[dict[str, Any], list[str]]:
    merged = json.loads(json.dumps(current, ensure_ascii=False))
    changes: list[str] = []

    def sanitize_list(items: Any, max_items: int, max_len: int, fallback: list[str]) -> list[str]:
        if not isinstance(items, list):
            return fallback
        out: list[str] = []
        for x in items:
            s = re.sub(r"\s+", " ", str(x or "")).strip()
            if not s or len(s) > max_len or contains_redline(s):
                continue
            if s not in out:
                out.append(s)
            if len(out) >= max_items:
                break
        return out if out else fallback

    for field, limit, max_len in [
        ("extra_writing_rules", 5, 95),
        ("avoid_phrases", 18, 20),
        ("priority_topics_from_comments", 5, 50),
        ("preferred_hook_styles", 4, 90),
        ("extra_rss_keywords", 10, 24),
    ]:
        old_val = list(merged.get(field) or [])
        if field in proposal:
            new_val = sanitize_list(proposal.get(field), limit, max_len, old_val)
            # 過濾掉腳本無法執行的空泛視覺／剪輯口號，只保留真正會餵進 Prompt 的規則
            if field == "extra_writing_rules":
                unexecutable = ("加入圖片", "加入表格", "視覺效果", "動畫", "背景音樂", "剪輯節奏")
                filtered_rules = [r for r in new_val if not any(u in r for u in unexecutable)]
                new_val = filtered_rules or old_val
            if field == "avoid_phrases":
                for core_bad in ("通脹", "市盈率", "股息率", "國債", "質量", "小貼士", "視頻", "點贊", "賬戶", "合同", "早安，這裡是"):
                    if core_bad not in new_val:
                        new_val.append(core_bad)
            if new_val != old_val:
                merged[field] = new_val
                changes.append(f"`{field}` 更新為 {len(new_val)} 項")

    if isinstance(proposal.get("shorts_target_chars"), dict):
        old_c = merged.get("shorts_target_chars") or {"min": 95, "max": 120}
        try:
            mn = max(85, min(115, int(proposal["shorts_target_chars"].get("min", old_c.get("min", 95)))))
            mx = max(mn + 15, min(135, int(proposal["shorts_target_chars"].get("max", old_c.get("max", 120)))))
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
    target = (os.getenv("LINE_ADMIN_USER_ID") or os.getenv("LINE_FINANCE_TARGET_ID") or os.getenv("LINE_TARGET_ID") or "").strip()
    if not (token and target):
        print("ℹ️ 尚未設定 LINE 金鑰或對象，略過理財 PDCA 週報通知。")
        return
    r = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"to": target, "messages": [{"type": "text", "text": text[:1500]}]},
        timeout=25,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"LINE 推播理財週報失敗 ({r.status_code}): {r.text}")
    print("✅ 已推播每日理財報本週 PDCA 精簡摘要至管理員 LINE！")


def main() -> None:
    load_local_env()
    now_tw = datetime.now(TAIPEI_TZ)
    today_str = now_tw.strftime("%Y-%m-%d")
    dry_run = env_bool("DRY_RUN", default=False)
    apply_changes = env_bool("APPLY_CHANGES", default=True)

    print(f"[{today_str}] 開始執行每日理財報每週 PDCA 自我優化分析（DRY_RUN={dry_run}, APPLY_CHANGES={apply_changes}）...", flush=True)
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

    # 量化結構歸因：片長區間 vs 平均觀看、標題含數字／問號 vs 平淡標題
    def _avg_views(subset: list[dict[str, Any]]) -> float:
        return round(sum(x["views"] for x in subset) / len(subset), 1) if subset else 0.0

    dur_buckets = {
        "short_le_25s": {"count": len([v for v in videos if 0 < v["duration_sec"] <= 25]), "avg_views": _avg_views([v for v in videos if 0 < v["duration_sec"] <= 25])},
        "mid_26_34s": {"count": len([v for v in videos if 26 <= v["duration_sec"] <= 34]), "avg_views": _avg_views([v for v in videos if 26 <= v["duration_sec"] <= 34])},
        "long_ge_35s": {"count": len([v for v in videos if v["duration_sec"] >= 35]), "avg_views": _avg_views([v for v in videos if v["duration_sec"] >= 35])},
    }
    has_num_or_q = [v for v in videos if re.search(r"[\d%％？?]", v["title"])]
    plain_titles = [v for v in videos if not re.search(r"[\d%％？?]", v["title"])]
    title_pattern_stats = {
        "with_number_or_question": {"count": len(has_num_or_q), "avg_views": _avg_views(has_num_or_q)},
        "plain_statement": {"count": len(plain_titles), "avg_views": _avg_views(plain_titles)},
    }

    print(
        f"📊 理財報數據蒐集完成：近檔 {len(archives)} 篇｜YT 影片 {len(videos)} 支（總觀看 {total_views}、讚 {total_likes}、留言 {total_comments}、擷取真實留言 {len(comments)} 則）｜GitHub 近 7 天 {gh_rel['success']}/{gh_rel['checked']} 成功",
        flush=True,
    )

    analysis_prompt = f"""你是台灣 YouTube Shorts 成長總監與財經內容主編。請根據過去一週的真實數據、片長與標題歸因統計，執行**直擊流量痛點、拒絕空話**的 PDCA 每週優化分析。

【最高合規與系統紅線（絕不可違反）】
- 嚴禁建議報個股明牌、喊進喊出、推薦高槓桿或加密貨幣炒作，必須保留合規免責聲明。
- 目前 Shorts 已升級為「v2 逐幕解鎖＋多場景＋18～23 秒（95～120 字）＋自然台灣主播原聲＋1/2 數字投票」。
- **嚴禁在 `extra_writing_rules` 寫出系統無法執行的廢話口號**（例如「增加吸引力」「加入動畫或表格」「提升視覺效果」）；每一條都必須是 LLM 寫標題、選題、寫 0.1 秒鉤子或 1/2 投票時能直接照做的具體指令！
- 絕不編造觀看數字或留言；若留言為 0，直指問題並優化 1/2 數字投票題型。

【現有安全區規則（prompts/finance_pdca_overrides.json）】
{json.dumps(current_overrides, ensure_ascii=False, indent=2)}

【量化結構歸因統計（片長區間 & 標題公式 vs 平均觀看）】
{json.dumps({"duration_buckets": dur_buckets, "title_patterns": title_pattern_stats}, ensure_ascii=False, indent=2)}

【YouTube《fuDay理財報》Shorts 表現數據】
{json.dumps(videos, ensure_ascii=False, indent=2)}

【YouTube 真實觀眾留言（共 {len(comments)} 則）】
{json.dumps(comments, ensure_ascii=False, indent=2)}

【近期每日理財報內容體檢】
{json.dumps(archives, ensure_ascii=False, indent=2)}

【GitHub Actions 近 7 天穩定度】
{json.dumps(gh_rel, ensure_ascii=False)}

嚴格只回傳一個純 JSON 物件（不要加 ```json 或額外文字）：
{{
  "report_markdown": "完整台灣繁體中文 PDCA 週報（約 650～950 字，使用 ### 小標：### 1. 本週 YouTube 流量與系統體檢總覽 ### 2. 高低觀看結構歸因（對比片長區間、標題痛點與數字反差） ### 3. 觀眾留言與 1/2 投票轉化診斷 ### 4. 下週可執行的具體 PDCA 調整與量化指標）",
  "line_summary": "精簡週報摘要（220～350 字，不用 Markdown 星號或井號）",
  "proposed_overrides": {{
    "extra_writing_rules": ["2～4 條具體可執行寫作／標題／選題規則（禁寫空泛口號或視覺剪輯建議）"],
    "avoid_phrases": ["通脹", "市盈率", "股息率", "國債", "質量", "小貼士", "視頻", "點贊", "賬戶", "合同", "溫和環境", "投資新選擇", "早安，這裡是"],
    "priority_topics_from_comments": ["若有觀眾點菜或高共鳴理財痛點填 1～3 個，否則空陣列"],
    "preferred_hook_styles": ["1～3 條 0.1 秒開頭痛點鉤子或結尾 1/2 數字投票句型"],
    "shorts_target_chars": {{"min": 95, "max": 120}},
    "extra_rss_keywords": ["0～8 個台灣家庭高共鳴理財關鍵字"]
  }}
}}
"""
    raw = call_cloudflare_70b(analysis_prompt, max_tokens=2200)
    ai_out = parse_json_object(raw)

    report_body = str(ai_out.get("report_markdown") or "").strip()
    for src, dst in [("點贊", "按讚"), ("質量", "品質"), ("視頻", "影片"), ("信息", "資訊"), ("通脹", "通膨"), ("合同", "合約")]:
        report_body = report_body.replace(src, dst)
    line_summary = re.sub(r"[*#`]", "", str(ai_out.get("line_summary") or "")).strip()
    proposal = ai_out.get("proposed_overrides") or {}

    new_overrides, change_notes = validate_and_merge_overrides(current_overrides, proposal, today_str)
    if apply_changes and not dry_run and change_notes:
        OVERRIDES_PATH.write_text(json.dumps(new_overrides, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"✅ 已套用每日理財報安全區 PDCA 微調：{'; '.join(change_notes)}", flush=True)
    elif dry_run:
        print(f"[DRY_RUN] 預覽安全區調整（未寫入正式檔）：{change_notes or ['維持現行最佳設定']}", flush=True)
    else:
        print("ℹ️ 本週現行設定表現良好，無須更動安全區參數。", flush=True)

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
  - 理財
  - fu日常
  - 每日理財報
  - 理財報/PDCA週報
  - 數據分析
date: {today_str}
total_views: {total_views}
total_likes: {total_likes}
total_comments: {total_comments}
---
# Metadata
up :: [[190 每日理財報/INDEX|fu日常每日理財報]]

# fu日常｜每日理財報每週 PDCA 自我優化週報（{today_str}）

## 一、本週關鍵儀表板

- **YouTube《每日理財報》追蹤影片數**：{len(videos)} 支（公開 {public_count} 支／草稿未公開 {private_count} 支）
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

## 三、本週安全區自動調優紀錄（`prompts/finance_pdca_overrides.json`）

{applied_lines}

```json
{json.dumps(new_overrides, ensure_ascii=False, indent=2)}
```
"""

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / f"weekly_pdca_{today_str}.md"
    if not dry_run:
        report_path.write_text(full_report, encoding="utf-8")
        print(f"✅ 已產出每日理財報每週 PDCA 報告：{report_path}", flush=True)
    else:
        print(f"[DRY_RUN] 週報預覽長度：{len(full_report)} 字", flush=True)

    line_msg = (
        f"📊 fu日常 · 每日理財報｜每週 PDCA 優化週報（{today_str}）\n\n"
        f"{line_summary}\n\n"
        f"📂 完整數據表與調整明細已存檔，開機將自動同步至 Obsidian《PDCA週報》。"
    )
    if dry_run:
        print("\n=== 理財週報摘要預覽 ===\n" + line_msg)
    elif env_bool("ENABLE_PDCA_LINE_PUSH", default=False):
        send_line_summary(line_msg)
    else:
        print("ℹ️ 已設定每週 PDCA 結果僅留檔至 finance_reports/ 與 Obsidian，不推播至 LINE。", flush=True)


if __name__ == "__main__":
    main()
