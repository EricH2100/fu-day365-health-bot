#!/usr/bin/env python3
"""fu日常｜Mac 本機自動同步腳本（零金鑰、開機／定時靜默執行）。

功能：
  自動檢查 GitHub 公開倉庫 EricH2100/fu-day365-health-bot 的 archive/ 目錄，
  將雲端每日自動生成的 3:4 可愛風健康圖卡與極簡早安報增量下載回本機，並同時歸檔至：
    1. Obsidian：200健康/210 fu日常每日健康報/<當日標題>/（標題命名不帶日期＋類別 Tag＋自動更新 INDEX.md）
    2. 桌面資料夾：Desktop/短片/fu日常/<當日標題>/（圖卡＋文案素材）
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

REPO = "EricH2100/fu-day365-health-bot"
BRANCH = "main"


def download_repo_bytes(rel_path: str, timeout: int = 35) -> bytes:
    """下載 GitHub 公開倉庫檔案：優先 jsDelivr 高速 CDN，失敗自動切換 raw.githubusercontent.com 並重試。"""
    clean_rel = rel_path.lstrip("/")
    urls = [
        f"https://cdn.jsdelivr.net/gh/{REPO}@{BRANCH}/{clean_rel}",
        f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{clean_rel}",
    ]
    last_err: Exception | None = None
    for attempt in range(2):
        for u in urls:
            try:
                r = requests.get(u, timeout=timeout)
                if r.ok and len(r.content) > 0:
                    return r.content
            except Exception as exc:
                last_err = exc
        if attempt == 0:
            time.sleep(2)
    raise RuntimeError(f"下載 {clean_rel} 失敗：{last_err}")

ROOT_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT_DIR / "data" / "local_synced_dates.json"
INDEX_CACHE_FILE = ROOT_DIR / "data" / "obsidian_index_cache.md"
OBSIDIAN_BASE = Path(
    "/Users/eric.h/Library/Mobile Documents/iCloud~md~obsidian/Documents/EH/200健康/210 fu日常每日健康報"
)
DESKTOP_BASE = Path("/Users/eric.h/Desktop/短片/fu日常")

# 高一食品加工每日小知識（同步目標，零暫存殘留）
FOOD_STATE_FILE = ROOT_DIR / "data" / "local_food_synced_dates.json"
FOOD_OBSIDIAN_BASE = Path(
    "/Users/eric.h/Library/Mobile Documents/iCloud~md~obsidian/Documents/EH/100學習/170 食品加工每日小知識"
)
FOOD_DESKTOP_BASE = Path("/Users/eric.h/Desktop/短片/fu日常/食品加工小知識")

# 國一（七年級）各科每日小知識（同步目標，零暫存殘留）
JUNIOR_STATE_FILE = ROOT_DIR / "data" / "local_junior_synced_dates.json"
JUNIOR_OBSIDIAN_BASE = Path(
    "/Users/eric.h/Library/Mobile Documents/iCloud~md~obsidian/Documents/EH/100學習/180 國一各科每日小知識"
)
JUNIOR_DESKTOP_BASE = Path("/Users/eric.h/Desktop/短片/fu日常/國一各科小知識")

# fu日常｜每日理財報（Obsidian 歸檔 + 桌面圖卡與 9:16 短片同步目標）
FINANCE_STATE_FILE = ROOT_DIR / "data" / "local_finance_synced_dates.json"
FINANCE_INDEX_CACHE_FILE = ROOT_DIR / "data" / "obsidian_finance_index_cache.md"
FINANCE_OBSIDIAN_BASE = Path(
    "/Users/eric.h/Library/Mobile Documents/iCloud~md~obsidian/Documents/EH/100學習/190 每日理財報"
)
FINANCE_DESKTOP_BASE = Path("/Users/eric.h/Desktop/短片/fu日常/每日理財報")


def sanitize_title(title: str, fallback: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|！!？?。，,\n\r\t]+', "", title).strip()
    return cleaned[:40] or fallback


def load_synced_dates() -> set[str]:
    if not STATE_FILE.exists():
        return set()
    try:
        return set(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("synced_dates", []))
    except Exception:
        return set()


def save_synced_dates(dates: set[str]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps({"synced_dates": sorted(dates)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fetch_remote_archive_list() -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{REPO}/contents/archive?ref={BRANCH}"
    resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    return sorted(
        [x for x in items if isinstance(x, dict) and str(x.get("name", "")).endswith(".json")],
        key=lambda x: x["name"],
    )


def fetch_remote_reports_list() -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{REPO}/contents/reports?ref={BRANCH}"
    resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    return sorted(
        [x for x in items if isinstance(x, dict) and str(x.get("name", "")).endswith(".md")],
        key=lambda x: x["name"],
    )


def sync_weekly_pdca_reports() -> int:
    """將雲端 reports/weekly_pdca_YYYY-MM-DD.md 同步至 Obsidian《PDCA週報》資料夾。"""
    try:
        remote_reports = fetch_remote_reports_list()
    except Exception as exc:
        print(f"⚠️ 檢查雲端 PDCA 週報失敗：{exc}", file=sys.stderr)
        return 0
    if not remote_reports:
        return 0
    pdca_dir = OBSIDIAN_BASE / "PDCA週報"
    pdca_dir.mkdir(parents=True, exist_ok=True)
    synced_cnt = 0
    for item in remote_reports:
        fname = str(item.get("name") or "")
        date_m = re.search(r"(\d{4}-\d{2}-\d{2})", fname)
        out_name = f"PDCA週報_{date_m.group(1)}.md" if date_m else fname
        out_path = pdca_dir / out_name
        if out_path.exists():
            continue
        try:
            md_bytes = download_repo_bytes(f"reports/{fname}", timeout=25)
            out_path.write_bytes(md_bytes)
            synced_cnt += 1
            print(f"✅ 已同步 PDCA 週報：{out_path}")
        except Exception as exc:
            print(f"⚠️ 同步 PDCA 週報 {fname} 失敗：{exc}", file=sys.stderr)
    return synced_cnt


def update_obsidian_index(title_clean: str, category: str, date_str: str) -> None:
    try:
        index_path = OBSIDIAN_BASE / "INDEX.md"
        content: str | None = None
        if index_path.exists():
            try:
                content = index_path.read_text(encoding="utf-8")
            except PermissionError:
                content = None
        if content is None and INDEX_CACHE_FILE.exists():
            content = INDEX_CACHE_FILE.read_text(encoding="utf-8")
        if not content:
            return

        wiki_target = f"[[{title_clean}/{title_clean}\\|檢視圖卡與早安報]]"
        if f"[[{title_clean}/{title_clean}" in content:
            INDEX_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            INDEX_CACHE_FILE.write_text(content, encoding="utf-8")
            return

        new_row = f"| {title_clean} | `#健康報/{category}` | **fu日常・雲端全自動可愛風** | {date_str} | {wiki_target} |"
        marker = "| :--- | :--- | :--- | :---: | :--- |"
        if marker in content:
            content = content.replace(marker, f"{marker}\n{new_row}", 1)
            INDEX_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            INDEX_CACHE_FILE.write_text(content, encoding="utf-8")
            # 使用新建暫存檔＋原子替換，避免 macOS 背後 launchd 因舊檔 iCloud 權限無法覆寫 INDEX.md
            tmp_path = OBSIDIAN_BASE / ".INDEX.md.tmp"
            tmp_path.write_text(content, encoding="utf-8")
            tmp_path.replace(index_path)
    except Exception as exc:
        print(f"⚠️ INDEX.md 更新略過（不影響主筆記寫入）：{exc}", file=sys.stderr)


def write_obsidian_note(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path:
    date_str = data.get("date", "")
    weekday = data.get("weekday", "")
    category = data.get("category") or "每日健康"
    theme_tag = data.get("tag") or category
    article_text = (data.get("article_text") or "").strip()
    card_meta = data.get("card_meta") or {}
    bullets = card_meta.get("bullets") or []
    action_tip = card_meta.get("action_tip") or ""
    pubmed = data.get("pubmed_articles") or []
    deep_dive = str(data.get("deep_dive_text") or "").strip()
    yt_url = str(data.get("youtube_shorts_url") or "").strip()
    yt_line = f"\n- **🎬 YouTube Shorts**：{yt_url}（{data.get('youtube_privacy', 'private')}）\n" if yt_url else ""
    deep_dive_block = (
        f"\n## 四、完整深度解析（Obsidian 專享詳版）\n\n{deep_dive}\n\n## 五、當日參考資料來源（ScienceDaily / Heho 健康 / PubMed 人類研究）"
        if deep_dive
        else "\n## 四、當日參考資料來源（ScienceDaily / Heho 健康 / PubMed 人類研究）"
    )

    note_dir = OBSIDIAN_BASE / title_clean
    note_dir.mkdir(parents=True, exist_ok=True)

    img_embed = ""
    if img_bytes:
        img_path = note_dir / f"{title_clean}.png"
        img_path.write_bytes(img_bytes)
        img_embed = f"![[{title_clean}.png]]\n"

    bullets_md = "\n".join(f"{i}. {b}" for i, b in enumerate(bullets, start=1)) if bullets else "（詳見圖卡）"
    refs_md = (
        "\n".join(
            f"{i}. {a.get('title', '')}（{a.get('journal', '')}, {a.get('pubdate', '')}）\n   - {a.get('url', '')}"
            for i, a in enumerate(pubmed, start=1)
        )
        if pubmed
        else "（無外部文獻紀錄）"
    )

    md_content = f"""---
tags:
  - 健康
  - 每日健康報
  - fu日常
  - {category}
  - 健康報/{category}
date: {date_str}
weekday: {weekday}
category: {category}
theme: {theme_tag}
source: 雲端全自動同步
---
# Metadata
up :: [[210 fu日常每日健康報/INDEX|fu日常每日健康報]]
same :: [[粒線體補充]] [[超慢跑]]

# {title_clean}

## 一、3:4 可愛風健康圖卡

{img_embed}
## 二、LINE 早安推播文案

```text
{article_text}
```

## 三、圖卡重點與今日小行動

{bullets_md}

- **💛 今日小行動**：{action_tip or '詳見圖卡'}{yt_line}
{deep_dive_block}

{refs_md}
"""
    md_path = note_dir / f"{title_clean}.md"
    md_path.write_text(md_content, encoding="utf-8")
    update_obsidian_index(title_clean, category, date_str)
    return md_path


def write_desktop_archive(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path | None:
    try:
        dest_dir = DESKTOP_BASE / title_clean
        dest_dir.mkdir(parents=True, exist_ok=True)
        if img_bytes:
            (dest_dir / f"圖卡_3比4_{title_clean}.png").write_bytes(img_bytes)

        # 若雲端有掛載當日 Shorts MP4 中轉連結，自動下載並直接移入桌面短片資料夾（完成後清掉暫存檔）
        shorts_url = str(data.get("shorts_download_url") or "").strip()
        mp4_dest = dest_dir / f"短片_9比16_{title_clean}.mp4"
        if shorts_url and not mp4_dest.exists():
            tmp_mp4 = dest_dir / f".tmp_{title_clean}.mp4"
            try:
                with requests.get(shorts_url, stream=True, timeout=90, allow_redirects=True) as sr:
                    sr.raise_for_status()
                    with tmp_mp4.open("wb") as f:
                        for chunk in sr.iter_content(chunk_size=1024 * 256):
                            if chunk:
                                f.write(chunk)
                if tmp_mp4.exists() and tmp_mp4.stat().st_size > 50_000:
                    tmp_mp4.replace(mp4_dest)
                    print(f"   - 🎬 短片已移入桌面：{mp4_dest}")
                else:
                    tmp_mp4.unlink(missing_ok=True)
            except Exception as exc:
                tmp_mp4.unlink(missing_ok=True)
                print(f"⚠️ 桌面短片下載略過：{exc}", file=sys.stderr)

        card_meta = data.get("card_meta") or {}
        bullets = card_meta.get("bullets") or []
        action_tip = card_meta.get("action_tip") or ""
        meta_md = [
            f"# {title_clean}（fu日常｜{data.get('date', '')}）",
            "",
            f"- **類別**：{data.get('category', '')}",
            f"- **主題**：{data.get('tag', '')}",
            f"- **💛 今日小行動**：{action_tip}",
            "",
            "## 圖卡重點",
            *[f"{i}. {b}" for i, b in enumerate(bullets, start=1)],
            "",
            "## LINE 推播文案",
            "```text",
            (data.get("article_text") or "").strip(),
            "```",
            "",
        ]
        deep_dive = str(data.get("deep_dive_text") or "").strip()
        if deep_dive:
            meta_md.extend(["## 完整深度解析", deep_dive, ""])
        (dest_dir / "文案與重點紀錄.md").write_text("\n".join(meta_md), encoding="utf-8")
        return dest_dir
    except Exception as exc:
        print(f"⚠️ 桌面寫入略過：{exc}", file=sys.stderr)
        return None


def load_food_synced_dates() -> set[str]:
    if not FOOD_STATE_FILE.exists():
        return set()
    try:
        return set(json.loads(FOOD_STATE_FILE.read_text(encoding="utf-8")).get("synced_dates", []))
    except Exception:
        return set()


def save_food_synced_dates(dates: set[str]) -> None:
    FOOD_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    FOOD_STATE_FILE.write_text(
        json.dumps({"synced_dates": sorted(dates)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fetch_remote_food_archive_list() -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{REPO}/contents/food_archive?ref={BRANCH}"
    resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    return sorted(
        [x for x in items if isinstance(x, dict) and str(x.get("name", "")).endswith(".json")],
        key=lambda x: x["name"],
    )


def update_food_obsidian_index(title_clean: str, theme_tag: str, unit: str, date_str: str) -> None:
    try:
        index_path = FOOD_OBSIDIAN_BASE / "INDEX.md"
        if not index_path.exists():
            return
        content = index_path.read_text(encoding="utf-8")
        if f"[[{title_clean}/{title_clean}" in content:
            return
        wiki_target = f"[[{title_clean}/{title_clean}\\|{title_clean}]]"
        new_row = f"| 雲端同步 | {date_str} | {theme_tag} | {wiki_target} | {unit or '高一核心單元'} |"
        marker = "| :--- | :--- | :--- | :--- | :--- |"
        if marker in content:
            content = content.replace(marker, f"{marker}\n{new_row}", 1)
            tmp_path = FOOD_OBSIDIAN_BASE / ".INDEX.md.tmp"
            try:
                tmp_path.write_text(content, encoding="utf-8")
                tmp_path.replace(index_path)
            finally:
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        print(f"⚠️ 食品加工 INDEX.md 更新略過：{exc}", file=sys.stderr)


def write_food_obsidian_note(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path:
    date_str = str(data.get("date") or "")
    weekday = str(data.get("weekday") or "")
    category = str(data.get("category") or "食品概論")
    theme_tag = str(data.get("tag") or category)
    unit = str(data.get("unit") or category)
    line_text = str(data.get("line_text") or "").strip()
    card_meta = data.get("card_meta") or {}
    bullets = card_meta.get("bullets") or []
    exam_tip = str(card_meta.get("exam_tip") or "").strip()
    concept_cmp = str(data.get("concept_comparison") or "").strip()
    quiz_q = str(data.get("quiz_question") or "").strip()
    quiz_a = str(data.get("quiz_answer") or "").strip()
    quiz_exp = str(data.get("quiz_explanation") or "").strip()
    deep_dive = str(data.get("deep_dive_text") or "").strip()

    note_dir = FOOD_OBSIDIAN_BASE / title_clean
    note_dir.mkdir(parents=True, exist_ok=True)

    img_embed = ""
    if img_bytes:
        (note_dir / f"{title_clean}.png").write_bytes(img_bytes)
        img_embed = f"![[{title_clean}.png]]\n"

    bullets_md = "\n".join(f"{i}. {b}" for i, b in enumerate(bullets, start=1)) if bullets else "（詳見圖卡）"
    md_content = f"""---
tags:
  - 學習
  - 食品加工科
  - 每日小知識
  - 高一
  - {category}
date: {date_str}
weekday: {weekday}
category: {category}
theme: {theme_tag}
unit: {unit}
source: 雲端全自動同步
---
# Metadata
up :: [[170 食品加工每日小知識/INDEX|食品加工每日小知識]]

# {title_clean}

## 一、3:4 食品加工知識圖卡

{img_embed}
## 二、LINE 中午推播文案

```text
{line_text}
```

## 三、圖卡重點與觀念對照

{bullets_md}

- **⚖️ 觀念對照**：{concept_cmp or '詳見內文'}
- **📌 考點速記**：{exam_tip or '詳見圖卡'}
- **⚡ 當日快答題目**：{quiz_q or '無'}
- **✅ 解答（隔日公布）**：{quiz_a}（{quiz_exp}）

## 四、高一課本深度解析與考題精練

{deep_dive or '（詳見推播重點）'}
"""
    md_path = note_dir / f"{title_clean}.md"
    md_path.write_text(md_content, encoding="utf-8")
    update_food_obsidian_index(title_clean, theme_tag, unit, date_str)
    return md_path


def write_food_desktop_archive(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path | None:
    try:
        dest_dir = FOOD_DESKTOP_BASE / title_clean
        dest_dir.mkdir(parents=True, exist_ok=True)
        if img_bytes:
            (dest_dir / f"圖卡_3比4_{title_clean}.png").write_bytes(img_bytes)

        card_meta = data.get("card_meta") or {}
        bullets = card_meta.get("bullets") or []
        exam_tip = str(card_meta.get("exam_tip") or "").strip()
        meta_md = [
            f"# {title_clean}（食品加工每日小知識｜{data.get('date', '')}）",
            "",
            f"- **類別**：{data.get('category', '')}",
            f"- **主題**：{data.get('tag', '')}",
            f"- **對應單元**：{data.get('unit', '')}",
            f"- **⚖️ 觀念對照**：{data.get('concept_comparison', '')}",
            f"- **📌 考點速記**：{exam_tip}",
            "",
            "## 圖卡重點",
            *[f"{i}. {b}" for i, b in enumerate(bullets, start=1)],
            "",
            "## LINE 推播文案",
            "```text",
            str(data.get("line_text") or "").strip(),
            "```",
            "",
            "## 當日快問快答解答（隔日公布）",
            f"- **題目**：{data.get('quiz_question', '')}",
            f"- **答案**：{data.get('quiz_answer', '')} — {data.get('quiz_explanation', '')}",
            "",
        ]
        deep_dive = str(data.get("deep_dive_text") or "").strip()
        if deep_dive:
            meta_md.extend(["## 高一課本深度解析與常見考題", deep_dive, ""])
        (dest_dir / "文案與重點紀錄.md").write_text("\n".join(meta_md), encoding="utf-8")
        return dest_dir
    except Exception as exc:
        print(f"⚠️ 食品加工桌面寫入略過：{exc}", file=sys.stderr)
        return None


def sync_food_study_once() -> int:
    synced = load_food_synced_dates()
    try:
        remote_files = fetch_remote_food_archive_list()
    except Exception as exc:
        print(f"⚠️ 檢查雲端食品加工存檔失敗：{exc}", file=sys.stderr)
        return 0
    if not remote_files:
        return 0

    new_count = 0
    for item in remote_files:
        fname = item["name"]
        date_key = fname.replace(".json", "")
        if date_key in synced:
            continue

        data = json.loads(download_repo_bytes(f"food_archive/{fname}", timeout=25).decode("utf-8"))
        if data.get("skipped"):
            synced.add(date_key)
            continue

        title_clean = sanitize_title(str(data.get("title") or ""), fallback=date_key)
        img_bytes: bytes | None = None
        card_rel = str(data.get("card_rel_path") or "").strip()
        if card_rel:
            try:
                raw_img = download_repo_bytes(card_rel, timeout=40)
                if len(raw_img) > 1000:
                    img_bytes = raw_img
            except Exception as exc:
                print(f"⚠️ 食品圖卡下載失敗（先寫入文字筆記）：{exc}", file=sys.stderr)

        obs_path = write_food_obsidian_note(data, title_clean, img_bytes)
        desk_path = write_food_desktop_archive(data, title_clean, img_bytes)
        if img_bytes or not card_rel:
            synced.add(date_key)
        new_count += 1
        print(f"✅ 已同步食品加工小知識 [{date_key}] 《{title_clean}》")
        print(f"   - Obsidian：{obs_path}")
        if desk_path:
            print(f"   - 桌面歸檔：{desk_path}")

    save_food_synced_dates(synced)
    return new_count


def load_junior_synced_dates() -> set[str]:
    if not JUNIOR_STATE_FILE.exists():
        return set()
    try:
        return set(json.loads(JUNIOR_STATE_FILE.read_text(encoding="utf-8")).get("synced_dates", []))
    except Exception:
        return set()


def save_junior_synced_dates(dates: set[str]) -> None:
    JUNIOR_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    JUNIOR_STATE_FILE.write_text(
        json.dumps({"synced_dates": sorted(dates)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fetch_remote_junior_archive_list() -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{REPO}/contents/junior_archive?ref={BRANCH}"
    resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    return sorted(
        [x for x in items if isinstance(x, dict) and str(x.get("name", "")).endswith(".json")],
        key=lambda x: x["name"],
    )


def update_junior_obsidian_index(title_clean: str, theme_tag: str, unit: str, date_str: str) -> None:
    try:
        index_path = JUNIOR_OBSIDIAN_BASE / "INDEX.md"
        if not index_path.exists():
            return
        content = index_path.read_text(encoding="utf-8")
        if f"[[{title_clean}/{title_clean}" in content:
            return
        wiki_target = f"[[{title_clean}/{title_clean}\\|{title_clean}]]"
        new_row = f"| 雲端同步 | {date_str} | {theme_tag} | {wiki_target} | {unit or '國一核心單元'} |"
        marker = "| :--- | :--- | :--- | :--- | :--- |"
        if marker in content:
            content = content.replace(marker, f"{marker}\n{new_row}", 1)
            tmp_path = JUNIOR_OBSIDIAN_BASE / ".INDEX.md.tmp"
            try:
                tmp_path.write_text(content, encoding="utf-8")
                tmp_path.replace(index_path)
            finally:
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        print(f"⚠️ 國一 INDEX.md 更新略過：{exc}", file=sys.stderr)


def write_junior_obsidian_note(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path:
    date_str = str(data.get("date") or "")
    weekday = str(data.get("weekday") or "")
    category = str(data.get("category") or "國一全科")
    theme_tag = str(data.get("tag") or category)
    unit = str(data.get("unit") or category)
    line_text = str(data.get("line_text") or "").strip()
    card_meta = data.get("card_meta") or {}
    bullets = card_meta.get("bullets") or []
    exam_tip = str(card_meta.get("exam_tip") or "").strip()
    concept_cmp = str(data.get("concept_comparison") or "").strip()
    quiz_q = str(data.get("quiz_question") or "").strip()
    quiz_a = str(data.get("quiz_answer") or "").strip()
    quiz_exp = str(data.get("quiz_explanation") or "").strip()
    deep_dive = str(data.get("deep_dive_text") or "").strip()

    note_dir = JUNIOR_OBSIDIAN_BASE / title_clean
    note_dir.mkdir(parents=True, exist_ok=True)

    img_embed = ""
    if img_bytes:
        (note_dir / f"{title_clean}.png").write_bytes(img_bytes)
        img_embed = f"![[{title_clean}.png]]\n"

    bullets_md = "\n".join(f"{i}. {b}" for i, b in enumerate(bullets, start=1)) if bullets else "（詳見圖卡）"
    md_content = f"""---
tags:
  - 學習
  - 國一
  - 每日小知識
  - {category}
date: {date_str}
weekday: {weekday}
category: {category}
theme: {theme_tag}
unit: {unit}
source: 雲端全自動同步
---
# Metadata
up :: [[180 國一各科每日小知識/INDEX|國一各科每日小知識]]

# {title_clean}

## 一、3:4 國一知識圖卡

{img_embed}
## 二、LINE 中午推播文案

```text
{line_text}
```

## 三、圖卡重點與觀念對照

{bullets_md}

- **⚖️ 觀念對照**：{concept_cmp or '詳見內文'}
- **📌 段考必背口訣**：{exam_tip or '詳見圖卡'}
- **⚡ 當日快答題目**：{quiz_q or '無'}
- **✅ 解答（隔日公布）**：{quiz_a}（{quiz_exp}）

## 四、國一課本深度解析與模擬考題

{deep_dive or '（詳見推播重點）'}
"""
    md_path = note_dir / f"{title_clean}.md"
    md_path.write_text(md_content, encoding="utf-8")
    update_junior_obsidian_index(title_clean, theme_tag, unit, date_str)
    return md_path


def write_junior_desktop_archive(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path | None:
    try:
        dest_dir = JUNIOR_DESKTOP_BASE / title_clean
        dest_dir.mkdir(parents=True, exist_ok=True)
        if img_bytes:
            (dest_dir / f"圖卡_3比4_{title_clean}.png").write_bytes(img_bytes)

        card_meta = data.get("card_meta") or {}
        bullets = card_meta.get("bullets") or []
        exam_tip = str(card_meta.get("exam_tip") or "").strip()
        meta_md = [
            f"# {title_clean}（國一各科每日小知識｜{data.get('date', '')}）",
            "",
            f"- **科目**：{data.get('category', '')}",
            f"- **主題**：{data.get('tag', '')}",
            f"- **對應單元**：{data.get('unit', '')}",
            f"- **⚖️ 觀念對照**：{data.get('concept_comparison', '')}",
            f"- **📌 段考必背口訣**：{exam_tip}",
            "",
            "## 圖卡重點",
            *[f"{i}. {b}" for i, b in enumerate(bullets, start=1)],
            "",
            "## LINE 推播文案",
            "```text",
            str(data.get("line_text") or "").strip(),
            "```",
            "",
            "## 當日快問快答解答（隔日公布）",
            f"- **題目**：{data.get('quiz_question', '')}",
            f"- **答案**：{data.get('quiz_answer', '')} — {data.get('quiz_explanation', '')}",
            "",
        ]
        deep_dive = str(data.get("deep_dive_text") or "").strip()
        if deep_dive:
            meta_md.extend(["## 國一課本深度解析與常見考題", deep_dive, ""])
        (dest_dir / "文案與重點紀錄.md").write_text("\n".join(meta_md), encoding="utf-8")
        return dest_dir
    except Exception as exc:
        print(f"⚠️ 國一桌面寫入略過：{exc}", file=sys.stderr)
        return None


def sync_junior_study_once() -> int:
    synced = load_junior_synced_dates()
    try:
        remote_files = fetch_remote_junior_archive_list()
    except Exception as exc:
        print(f"⚠️ 檢查雲端國一小知識存檔失敗：{exc}", file=sys.stderr)
        return 0
    if not remote_files:
        return 0

    new_count = 0
    for item in remote_files:
        fname = item["name"]
        date_key = fname.replace(".json", "")
        if date_key in synced:
            continue

        data = json.loads(download_repo_bytes(f"junior_archive/{fname}", timeout=25).decode("utf-8"))
        if data.get("skipped"):
            synced.add(date_key)
            continue

        title_clean = sanitize_title(str(data.get("title") or ""), fallback=date_key)
        img_bytes: bytes | None = None
        card_rel = str(data.get("card_rel_path") or "").strip()
        if card_rel:
            try:
                raw_img = download_repo_bytes(card_rel, timeout=40)
                if len(raw_img) > 1000:
                    img_bytes = raw_img
            except Exception as exc:
                print(f"⚠️ 國一圖卡下載失敗（先寫入文字筆記）：{exc}", file=sys.stderr)

        obs_path = write_junior_obsidian_note(data, title_clean, img_bytes)
        desk_path = write_junior_desktop_archive(data, title_clean, img_bytes)
        if img_bytes or not card_rel:
            synced.add(date_key)
        new_count += 1
        print(f"✅ 已同步國一各科小知識 [{date_key}] 《{title_clean}》")
        print(f"   - Obsidian：{obs_path}")
        if desk_path:
            print(f"   - 桌面歸檔：{desk_path}")

    save_junior_synced_dates(synced)
    return new_count


def load_finance_synced_dates() -> set[str]:
    if not FINANCE_STATE_FILE.exists():
        return set()
    try:
        return set(json.loads(FINANCE_STATE_FILE.read_text(encoding="utf-8")).get("synced_dates", []))
    except Exception:
        return set()


def save_finance_synced_dates(dates: set[str]) -> None:
    FINANCE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    FINANCE_STATE_FILE.write_text(
        json.dumps({"synced_dates": sorted(dates)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fetch_remote_finance_archive_list() -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{REPO}/contents/finance_archive?ref={BRANCH}"
    resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    return sorted(
        [x for x in items if isinstance(x, dict) and str(x.get("name", "")).endswith(".json")],
        key=lambda x: x["name"],
    )


def fetch_remote_finance_reports_list() -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{REPO}/contents/finance_reports?ref={BRANCH}"
    resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return []
    return sorted(
        [x for x in items if isinstance(x, dict) and str(x.get("name", "")).endswith(".md")],
        key=lambda x: x["name"],
    )


def sync_finance_weekly_pdca_reports() -> int:
    """將雲端 finance_reports/weekly_pdca_YYYY-MM-DD.md 同步至 Obsidian《190 每日理財報/PDCA週報》。"""
    try:
        remote_reports = fetch_remote_finance_reports_list()
    except Exception as exc:
        print(f"⚠️ 檢查雲端每日理財報 PDCA 週報失敗：{exc}", file=sys.stderr)
        return 0
    if not remote_reports:
        return 0
    pdca_dir = FINANCE_OBSIDIAN_BASE / "PDCA週報"
    pdca_dir.mkdir(parents=True, exist_ok=True)
    synced_cnt = 0
    for item in remote_reports:
        fname = str(item.get("name") or "")
        date_m = re.search(r"(\d{4}-\d{2}-\d{2})", fname)
        out_name = f"PDCA週報_{date_m.group(1)}.md" if date_m else fname
        out_path = pdca_dir / out_name
        if out_path.exists():
            continue
        try:
            md_bytes = download_repo_bytes(f"finance_reports/{fname}", timeout=25)
            out_path.write_bytes(md_bytes)
            synced_cnt += 1
            print(f"✅ 已同步每日理財報 PDCA 週報：{out_path}")
        except Exception as exc:
            print(f"⚠️ 同步每日理財報 PDCA 週報 {fname} 失敗：{exc}", file=sys.stderr)
    return synced_cnt


def update_finance_obsidian_index(title_clean: str, category: str, date_str: str) -> None:
    try:
        FINANCE_OBSIDIAN_BASE.mkdir(parents=True, exist_ok=True)
        index_path = FINANCE_OBSIDIAN_BASE / "INDEX.md"
        default_header = (
            "---\n"
            "tags:\n"
            "  - 理財\n"
            "  - 每日理財報\n"
            "  - fu日常\n"
            "  - MOC\n"
            "---\n"
            "# fu日常｜每日理財報 總目錄\n\n"
            "| 標題 | 類別 Tag | 系列 | 日期 | 筆記連結 |\n"
            "| :--- | :--- | :--- | :---: | :--- |\n"
        )
        content: str | None = None
        if index_path.exists():
            try:
                content = index_path.read_text(encoding="utf-8")
            except PermissionError:
                content = None
        if content is None and FINANCE_INDEX_CACHE_FILE.exists():
            content = FINANCE_INDEX_CACHE_FILE.read_text(encoding="utf-8")
        if not content:
            content = default_header

        wiki_target = f"[[{title_clean}/{title_clean}\\|檢視圖卡與理財報]]"
        if f"[[{title_clean}/{title_clean}" in content:
            FINANCE_INDEX_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            FINANCE_INDEX_CACHE_FILE.write_text(content, encoding="utf-8")
            return

        new_row = f"| {title_clean} | `#理財報/{category}` | **fu日常・每日理財報** | {date_str} | {wiki_target} |"
        marker = "| :--- | :--- | :--- | :---: | :--- |"
        if marker in content:
            content = content.replace(marker, f"{marker}\n{new_row}", 1)
            FINANCE_INDEX_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            FINANCE_INDEX_CACHE_FILE.write_text(content, encoding="utf-8")
            tmp_path = FINANCE_OBSIDIAN_BASE / ".INDEX.md.tmp"
            tmp_path.write_text(content, encoding="utf-8")
            tmp_path.replace(index_path)
    except Exception as exc:
        print(f"⚠️ 每日理財報 INDEX.md 更新略過（不影響主筆記寫入）：{exc}", file=sys.stderr)


def write_finance_obsidian_note(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path:
    date_str = str(data.get("date") or "")
    weekday = str(data.get("weekday") or "")
    category = str(data.get("category") or "每日理財")
    theme_tag = str(data.get("tag") or category)
    article_text = str(data.get("article_text") or "").strip()
    card_meta = data.get("card_meta") or {}
    bullets = card_meta.get("bullets") or []
    action_tip = str(card_meta.get("action_tip") or "")
    sources = data.get("source_articles") or []
    deep_dive = str(data.get("deep_dive_text") or "").strip()
    yt_url = str(data.get("youtube_shorts_url") or "").strip()
    yt_line = f"\n- **🎬 YouTube Shorts（每日理財報）**：{yt_url}（{data.get('youtube_privacy', 'private')}）\n" if yt_url else ""

    note_dir = FINANCE_OBSIDIAN_BASE / title_clean
    note_dir.mkdir(parents=True, exist_ok=True)

    img_embed = ""
    if img_bytes:
        img_path = note_dir / f"{title_clean}.png"
        img_path.write_bytes(img_bytes)
        img_embed = f"![[{title_clean}.png]]\n"

    bullets_md = "\n".join(f"{i}. {b}" for i, b in enumerate(bullets, start=1)) if bullets else "（詳見圖卡）"
    refs_md = (
        "\n".join(
            f"{i}. {a.get('title', '')}（{a.get('source', '')}, {a.get('pubdate', '')}）\n   - {a.get('url', '')}"
            for i, a in enumerate(sources, start=1)
        )
        if sources
        else "（無外部文獻紀錄）"
    )
    deep_dive_section = (
        f"\n## 四、完整深度解析（Obsidian 專享詳版）\n\n{deep_dive}\n\n## 五、當日參考資料來源"
        if deep_dive
        else "\n## 四、當日參考資料來源"
    )

    md_content = f"""---
tags:
  - 理財
  - 每日理財報
  - fu日常
  - {category}
  - 理財報/{category}
date: {date_str}
weekday: {weekday}
category: {category}
theme: {theme_tag}
source: 雲端全自動同步
---
# Metadata
up :: [[190 每日理財報/INDEX|fu日常每日理財報]]

# {title_clean}

## 一、3:4 可愛風理財大字圖卡

{img_embed}
## 二、LINE 早安推播文案

```text
{article_text}
```

## 三、圖卡重點與今日小行動

{bullets_md}

- **💛 今日小行動**：{action_tip or '詳見圖卡'}{yt_line}
{deep_dive_section}

{refs_md}
"""
    md_path = note_dir / f"{title_clean}.md"
    md_path.write_text(md_content, encoding="utf-8")
    update_finance_obsidian_index(title_clean, category, date_str)
    return md_path


def write_finance_desktop_archive(data: dict[str, Any], title_clean: str, img_bytes: bytes | None) -> Path | None:
    try:
        dest_dir = FINANCE_DESKTOP_BASE / title_clean
        dest_dir.mkdir(parents=True, exist_ok=True)
        if img_bytes:
            (dest_dir / f"圖卡_3比4_{title_clean}.png").write_bytes(img_bytes)

        shorts_url = str(data.get("shorts_download_url") or "").strip()
        mp4_dest = dest_dir / f"短片_9比16_{title_clean}.mp4"
        if shorts_url and not mp4_dest.exists():
            tmp_mp4 = dest_dir / f".tmp_{title_clean}.mp4"
            try:
                with requests.get(shorts_url, stream=True, timeout=90, allow_redirects=True) as sr:
                    sr.raise_for_status()
                    with tmp_mp4.open("wb") as f:
                        for chunk in sr.iter_content(chunk_size=1024 * 256):
                            if chunk:
                                f.write(chunk)
                if tmp_mp4.exists() and tmp_mp4.stat().st_size > 50_000:
                    tmp_mp4.replace(mp4_dest)
                    print(f"   - 🎬 理財短片已移入桌面：{mp4_dest}")
                else:
                    tmp_mp4.unlink(missing_ok=True)
            except Exception as exc:
                tmp_mp4.unlink(missing_ok=True)
                print(f"⚠️ 每日理財報桌面短片下載略過：{exc}", file=sys.stderr)

        card_meta = data.get("card_meta") or {}
        bullets = card_meta.get("bullets") or []
        action_tip = str(card_meta.get("action_tip") or "")
        meta_md = [
            f"# {title_clean}（fu日常・每日理財報｜{data.get('date', '')}）",
            "",
            f"- **類別**：{data.get('category', '')}",
            f"- **主題**：{data.get('tag', '')}",
            f"- **💛 今日小行動**：{action_tip}",
            "",
            "## 圖卡重點",
            *[f"{i}. {b}" for i, b in enumerate(bullets, start=1)],
            "",
            "## LINE 推播文案",
            "```text",
            str(data.get("article_text") or "").strip(),
            "```",
            "",
        ]
        deep_dive = str(data.get("deep_dive_text") or "").strip()
        if deep_dive:
            meta_md.extend(["## 完整深度解析", deep_dive, ""])
        (dest_dir / "文案與重點紀錄.md").write_text("\n".join(meta_md), encoding="utf-8")
        return dest_dir
    except Exception as exc:
        print(f"⚠️ 每日理財報桌面寫入略過：{exc}", file=sys.stderr)
        return None


def sync_finance_once() -> int:
    synced = load_finance_synced_dates()
    try:
        remote_files = fetch_remote_finance_archive_list()
    except Exception as exc:
        print(f"⚠️ 檢查雲端每日理財報存檔失敗：{exc}", file=sys.stderr)
        return 0
    if not remote_files:
        return 0

    new_count = 0
    for item in remote_files:
        fname = item["name"]
        date_key = fname.replace(".json", "")
        if date_key in synced:
            continue

        data = json.loads(download_repo_bytes(f"finance_archive/{fname}", timeout=25).decode("utf-8"))
        if data.get("skipped"):
            synced.add(date_key)
            continue

        title_clean = sanitize_title(str(data.get("title") or ""), fallback=date_key)
        img_bytes: bytes | None = None
        card_rel = str(data.get("card_rel_path") or "").strip()
        if card_rel:
            try:
                raw_img = download_repo_bytes(card_rel, timeout=40)
                if len(raw_img) > 1000:
                    img_bytes = raw_img
            except Exception as exc:
                print(f"⚠️ 每日理財報圖卡下載失敗（先寫入文字筆記）：{exc}", file=sys.stderr)

        obs_path = write_finance_obsidian_note(data, title_clean, img_bytes)
        desk_path = write_finance_desktop_archive(data, title_clean, img_bytes)
        if img_bytes or not card_rel:
            synced.add(date_key)
        new_count += 1
        print(f"✅ 已同步每日理財報 [{date_key}] 《{title_clean}》")
        print(f"   - Obsidian：{obs_path}")
        if desk_path:
            print(f"   - 桌面歸檔：{desk_path}")

    save_finance_synced_dates(synced)
    return new_count


def sync_once() -> int:
    synced = load_synced_dates()
    remote_files = fetch_remote_archive_list()
    new_count = 0
    if not remote_files:
        print("雲端目前尚無新健康報存檔（archive/ 為空）。")
    else:
        for item in remote_files:
            fname = item["name"]  # e.g. 2026-12-09.json
            date_key = fname.replace(".json", "")
            if date_key in synced:
                continue

            data = json.loads(download_repo_bytes(f"archive/{fname}", timeout=25).decode("utf-8"))
            if data.get("skipped"):
                synced.add(date_key)
                continue

            title_clean = sanitize_title(str(data.get("title") or ""), fallback=date_key)
            img_bytes: bytes | None = None
            card_rel = str(data.get("card_rel_path") or "").strip()
            if card_rel:
                try:
                    raw_img = download_repo_bytes(card_rel, timeout=40)
                    if len(raw_img) > 1000:
                        img_bytes = raw_img
                except Exception as exc:
                    print(f"⚠️ 圖卡下載失敗（先寫入文字筆記）：{exc}", file=sys.stderr)

            obs_path = write_obsidian_note(data, title_clean, img_bytes)
            desk_path = write_desktop_archive(data, title_clean, img_bytes)
            if img_bytes:
                synced.add(date_key)
            new_count += 1
            print(f"✅ 已同步 [{date_key}] 《{title_clean}》")
            print(f"   - Obsidian：{obs_path}")
            if desk_path:
                print(f"   - 桌面歸檔：{desk_path}")

        save_synced_dates(synced)

    pdca_count = sync_weekly_pdca_reports()
    food_count = sync_food_study_once()
    junior_count = sync_junior_study_once()
    finance_count = sync_finance_once()
    finance_pdca_count = sync_finance_weekly_pdca_reports()
    # 同步完清掉專案本機暫存檔（成品只留指定目錄，零暫存殘留）
    for tmp_local in (
        ROOT_DIR / "data" / "latest_shorts.mp4",
        ROOT_DIR / "data" / "latest_raw_art.jpg",
        ROOT_DIR / "data" / "latest_food_payload.json",
        ROOT_DIR / "data" / "latest_junior_payload.json",
        ROOT_DIR / "data" / "latest_finance_shorts.mp4",
        ROOT_DIR / "data" / "latest_finance_raw_art.jpg",
        ROOT_DIR / "data" / "latest_finance_payload.json",
    ):
        tmp_local.unlink(missing_ok=True)
    total_synced = new_count + pdca_count + food_count + junior_count + finance_count + finance_pdca_count
    if total_synced == 0:
        print("本機 Obsidian 與桌面已是最新狀態，無新增期數。")
    return total_synced


if __name__ == "__main__":
    sync_once()
