#!/usr/bin/env python3
"""fu日常｜每日粒線體與健康知識報：100% 0 元全雲端可愛風圖文推播腳本（零本地模型）。

全雲端 0 元架構：
  1. PubMed 官方免費 API      -> 每日即時抓取最新真實醫學文獻與網址（0 元、免 Key）
  2. Gemini 4 Hydrogen 免費層 -> 撰寫長輩友善健康日報 + 提煉圖卡重點與可愛風插圖場景（0 元）
  3. Cloudflare Workers AI    -> 免費雲端 Flux 每天畫一張全新「可愛風無字繪本插畫」（0 元）
     + 雲端 Playwright 排版   -> 合成 1080x1440 (3:4) 可愛日曆健康卡（100% 繁體零錯字、無印章）
  4. LINE Messaging API       -> 同一次請求發送 [3:4 可愛圖卡 + 文字日報]（6 位家人內每月免費）

支援執行模式：
  - --mode generate : 生成文章與 3:4 可愛風圖卡，寫入 data/latest_payload.json 與 data/history.json
  - --mode send     : 讀取 data/latest_payload.json，驗證圖卡外鏈 200 OK 後推播到 LINE
  - --mode all      : 一次執行 generate + send（適合本地 DRY_RUN 預覽）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from google import genai

try:
    from zoneinfo import ZoneInfo

    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from render_health_card import render_cute_health_card  # noqa: E402

PROMPT_PATH = ROOT_DIR / "prompts" / "health_skill.md"
PDCA_OVERRIDES_PATH = ROOT_DIR / "prompts" / "pdca_overrides.json"
HISTORY_PATH = ROOT_DIR / "data" / "history.json"
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_payload.json"
ARCHIVE_DIR = ROOT_DIR / "archive"
CARDS_DIR = ROOT_DIR / "cards"

TEXT_MODEL = "gemini-4-hydrogen"
CF_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
CF_LIGHT_MODEL = "@cf/meta/llama-3.1-8b-instruct-fast"


def call_cloudflare_free_llm(
    system_instruction: str,
    user_prompt: str,
    *,
    max_tokens: int = 1600,
    model: str = CF_TEXT_MODEL,
) -> str:
    """使用 Cloudflare Workers AI 免費層大模型（0 元免綁卡）撰寫繁體文案與 JSON。"""
    account_id = os.getenv("CF_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CF_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise RuntimeError("未設定 CF_ACCOUNT_ID / CF_API_TOKEN，無法切換 Cloudflare 免費文字模型。")

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": user_prompt})

    resp = requests.post(url, headers=headers, json={"messages": messages, "max_tokens": max_tokens}, timeout=75)
    resp.raise_for_status()
    result = resp.json().get("result", {})
    if isinstance(result, dict):
        choices = result.get("choices")
        if isinstance(choices, list) and choices:
            text = choices[0].get("message", {}).get("content", "")
            if text:
                return str(text).strip()
        if result.get("response"):
            return str(result["response"]).strip()
    raise RuntimeError(f"Cloudflare 文字模型回傳異常：{str(result)[:200]}")


def call_groq_free_llm(
    system_instruction: str,
    user_prompt: str,
    *,
    max_tokens: int = 2400,
) -> str:
    """使用 Groq 免費層（0 元免綁卡，消耗 0 Cloudflare Neurons）優先撰寫文案與 JSON。"""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未設定 GROQ_API_KEY。")
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": user_prompt})
    effective_max = max(max_tokens, 3200)
    last_err: Exception | None = None
    model_specs: list[tuple[str, dict[str, Any]]] = [
        ("openai/gpt-oss-120b", {"reasoning_effort": "low"}),
        ("qwen/qwen3.8-27b", {}),
        ("openai/gpt-oss-20b", {"reasoning_effort": "low"}),
    ]
    for model_id, extra in model_specs:
        try:
            body: dict[str, Any] = {
                "model": model_id,
                "messages": messages,
                "max_tokens": effective_max,
                **extra,
            }
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=body,
                timeout=75,
            )
            resp.raise_for_status()
            choices = resp.json().get("choices") or []
            if choices:
                raw_txt = str(choices[0].get("message", {}).get("content") or "")
                text = re.sub(r"<think>[\s\S]*?</think>", "", raw_txt).strip()
                if text:
                    print(f"✅ 已透過免費 Groq ({model_id}) 完成文案生成（消耗 0 Cloudflare Neurons）！", flush=True)
                    return text
        except Exception as exc:
            last_err = exc
            print(f"⚠️ Groq ({model_id}) 暫時不可用：{exc}", file=sys.stderr)
    raise RuntimeError(f"Groq 呼叫失敗：{last_err}")


def call_free_text_llm(
    client: genai.Client | None,
    system_instruction: str,
    user_prompt: str,
    *,
    max_tokens: int = 1600,
) -> str:
    """預設優先免費 Groq（把 Cloudflare 10,000 Neurons 專留給每日 Flux 插畫）→ 自動切換 Cloudflare → 最後回退 Gemini。"""
    groq_err: Exception | None = None
    if os.getenv("GROQ_API_KEY", "").strip():
        try:
            return call_groq_free_llm(system_instruction, user_prompt, max_tokens=max_tokens)
        except Exception as exc:
            groq_err = exc
            print(f"⚠️ Groq 免費通道暫時異常，自動切換 Cloudflare：{exc}", file=sys.stderr)

    cf_ready = bool(os.getenv("CF_ACCOUNT_ID", "").strip() and os.getenv("CF_API_TOKEN", "").strip())
    cf_err: Exception | None = None
    if cf_ready:
        for cf_model in (CF_TEXT_MODEL, CF_LIGHT_MODEL):
            try:
                return call_cloudflare_free_llm(system_instruction, user_prompt, max_tokens=max_tokens, model=cf_model)
            except Exception as exc:
                cf_err = exc
                print(f"⚠️ Cloudflare 模型 {cf_model} 暫時不可用：{exc}", file=sys.stderr)
                if "429" in str(exc) or "10,000 neurons" in str(exc).lower() or "4006" in str(exc):
                    break

    if client is not None:
        kwargs: dict[str, Any] = {"model": TEXT_MODEL, "input": user_prompt}
        if system_instruction:
            kwargs["system_instruction"] = system_instruction
        interaction = client.interactions.create(**kwargs)
        text = (interaction.output_text or "").strip()
        if text:
            return text

    raise RuntimeError(f"雲端文字模型皆無法呼叫（Groq: {groq_err}; Cloudflare: {cf_err}）。")

WEEKDAY_NAMES = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

HEALTH_RSS_FEEDS = [
    ("ScienceDaily 抗老長壽", "https://www.sciencedaily.com/rss/health_medicine/healthy_aging.xml"),
    ("ScienceDaily 健康醫學", "https://www.sciencedaily.com/rss/health_medicine.xml"),
    ("Heho 台灣健康", "https://heho.com.tw/feed"),
]

WEEKDAY_THEMES = {
    0: {
        "tag": "週一｜飲食與斷食",
        "category": "飲食與斷食",
        "focus": "粒線體能量代謝、溫和 12-14 小時隔夜輕斷食、均衡原型食物飲食（優質蛋白如魚蛋豆肉搭蔬果、少精緻糖）、餐後血糖平穩與代謝保養。",
        "pubmed_query": '("intermittent fasting"[Title/Abstract] OR "time-restricted eating"[Title/Abstract] OR "mediterranean diet"[Title/Abstract] OR "balanced diet"[Title/Abstract]) AND (glucose[Title/Abstract] OR metabolism[Title/Abstract] OR mitochondria[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["fasting", "diet", "protein", "blood sugar", "glucose", "diabetes", "nutrition", "gut", "飲食", "斷食", "血糖", "蛋白質", "營養", "代謝"],
        "default_scene": "an adorable chubby glowing golden mitochondrion mascot smiling happily beside a cute wooden bowl of colorful fresh veggies and wholesome food, a smiling steaming warm teacup, and a cute round pastel wooden clock",
    },
    1: {
        "tag": "週二｜運動與肌肉",
        "category": "運動與肌肉",
        "focus": "超慢跑（Zone 2 低強度有氧）、肌少症預防、骨骼肌粒線體新生與日常柔和律動。",
        "pubmed_query": '("aerobic exercise"[Title/Abstract] OR walking[Title/Abstract] OR jogging[Title/Abstract] OR sarcopenia[Title/Abstract]) AND (muscle[Title/Abstract] OR mitochondria[Title/Abstract] OR "older adults"[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["exercise", "walking", "muscle", "fitness", "sarcopenia", "aerobic", "heart", "運動", "超慢跑", "肌少", "肌肉", "散步", "關節"],
        "default_scene": "a cute chubby glowing golden mitochondrion wearing a pastel mint headband joyfully doing slow jogging on a sunlit wooden park path with sprouting little green leaves and a cheering smiling warm teacup",
    },
    2: {
        "tag": "週三｜睡眠與壓力",
        "category": "睡眠與壓力",
        "focus": "晝夜節律、自律神經平衡、深層睡眠對細胞粒線體修復的幫助、睡前溫和放鬆習慣。",
        "pubmed_query": '("sleep quality"[Title/Abstract] OR "circadian rhythm"[Title/Abstract] OR insomnia[Title/Abstract]) AND (aging[Title/Abstract] OR metabolism[Title/Abstract] OR cognitive[Title/Abstract] OR mitochondria[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["sleep", "insomnia", "circadian", "relax", "anxiety", "rest", "melatonin", "睡眠", "失眠", "壓力", "自律神經", "放鬆", "作息"],
        "default_scene": "an adorable chubby glowing golden mitochondrion peacefully napping on a fluffy pastel cloud under a friendly crescent moon and tiny stars beside a cozy warm herbal teacup",
    },
    3: {
        "tag": "週四｜大腦與神經",
        "category": "大腦與神經",
        "focus": "腦部粒線體能量代謝、記憶力與專注力保養、神經抗發炎、優質好油脂與 Omega-3（如深海魚、核桃、橄欖油、亞麻仁油）。",
        "pubmed_query": '("cognitive health"[Title/Abstract] OR "brain aging"[Title/Abstract] OR memory[Title/Abstract] OR dementia[Title/Abstract]) AND (nutrition[Title/Abstract] OR lifestyle[Title/Abstract] OR mitochondria[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["brain", "memory", "cognitive", "alzheimer", "dementia", "neuro", "omega", "大腦", "記憶", "失智", "神經", "專注", "認知"],
        "default_scene": "a cute chubby glowing golden mitochondrion wearing tiny round glasses cheerfully holding a glowing warm lightbulb surrounded by cute happy walnuts and pastel ginkgo leaves",
    },
    4: {
        "tag": "週五｜皮膚與抗老化",
        "category": "皮膚與抗老化",
        "focus": "細胞粒線體抗老化機制、抗氧化防禦、蔬果多酚與優質蛋白保養、溫和防曬與內外平衡。",
        "pubmed_query": '(resveratrol[Title/Abstract] OR "skin aging"[Title/Abstract] OR polyphenols[Title/Abstract] OR antioxidant[Title/Abstract]) AND (aging[Title/Abstract] OR mitochondria[Title/Abstract] OR inflammation[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["aging", "longevity", "skin", "antioxidant", "polyphenol", "resveratrol", "cell", "抗老", "皮膚", "抗氧化", "老化", "植萃", "膠原"],
        "default_scene": "a cute glowing rosy-cheeked golden mitochondrion happily hugging fresh colorful berries and botanical leaves beside a smiling warm teacup in soft morning light",
    },
    5: {
        "tag": "週末｜前沿科學與特殊保養",
        "category": "前沿科學與特殊保養",
        "focus": "近期最新發表的粒線體基礎醫學或長壽前沿研究，並以日常親證視角強調基礎生活勝過昂貴黑科技。",
        "pubmed_query": '("healthy aging"[Title/Abstract] OR longevity[Title/Abstract] OR "cellular senescence"[Title/Abstract]) AND (mitochondria[Title/Abstract] OR lifestyle[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["aging", "longevity", "senescence", "mitochondria", "lifespan", "healthspan", "長壽", "抗老", "細胞", "粒線體", "養生", "保健"],
        "default_scene": "a cute chubby glowing golden mitochondrion wearing a tiny straw hat happily exploring a sunny pastel herb garden with a cute magnifying glass and smiling teacup",
    },
    6: {
        "tag": "週末｜前沿科學與特殊保養",
        "category": "前沿科學與特殊保養",
        "focus": "近期最新發表的粒線體基礎醫學、營養保健或細胞自噬前沿研究，轉化為長輩在家就能安心實踐的小習慣。",
        "pubmed_query": '("healthy aging"[Title/Abstract] OR autophagy[Title/Abstract] OR "preventive medicine"[Title/Abstract]) AND (diet[Title/Abstract] OR exercise[Title/Abstract] OR longevity[Title/Abstract]) AND Humans[MeSH]',
        "rss_keywords": ["aging", "longevity", "autophagy", "wellness", "prevention", "diet", "長壽", "健康", "預防", "保養", "生活", "飲食"],
        "default_scene": "a cute chubby glowing golden mitochondrion sitting happily on a cozy sunny garden bench with a warm smiling teacup, tiny butterflies, and fresh green sprouts",
    },
}


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


# 台灣醫療與日常慣用語自動糾偏表（避免 70B 偶爾夾雜大陸書面語）
TAIWAN_ZH_REPLACEMENTS = [
    ("氧化應激", "氧化壓力"),
    ("炎症反應", "發炎反應"),
    ("抗炎", "抗發炎"),
    ("炎症", "發炎"),
    ("通過", "透過"),
    ("質量", "品質"),
    ("小貼士", "小撇步"),
    ("視頻", "影片"),
    ("信息", "資訊"),
    ("補充劑", "保健品"),
    ("血糖水平", "血糖數值"),
    ("發炎水平", "發炎指數"),
    ("荷爾蒙水平", "荷爾蒙濃度"),
    ("點贊", "按讚"),
    ("睡眠質量", "睡眠品質"),
]

# 排除對一般長輩過於晦澀的純植物化學成分綜述與實驗計畫書
OBSCURE_PAPER_KEYWORDS = (
    "phytochemistry",
    "metabolomics",
    "pharmacognosy",
    "abstract supplement",
    "comprehensive review of radix",
    "chemical compounds",
    "protocol for an open-label",
    "study protocol",
    "in vitro",
)


def normalize_taiwan_zh(text: str) -> str:
    out = text
    for src, dst in TAIWAN_ZH_REPLACEMENTS:
        out = out.replace(src, dst)
    return out


def load_pdca_overrides() -> dict[str, Any]:
    if not PDCA_OVERRIDES_PATH.exists():
        return {}
    try:
        data = json.loads(PDCA_OVERRIDES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_history() -> dict[str, Any]:
    if not HISTORY_PATH.exists():
        return {"entries": []}
    try:
        return json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"entries": []}


def save_history(history: dict[str, Any]) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    history["entries"] = history.get("entries", [])[-180:]
    HISTORY_PATH.write_text(
        json.dumps(history, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def get_recent_topics_text(history: dict[str, Any], limit: int = 30) -> str:
    entries = history.get("entries", [])[-limit:]
    if not entries:
        return "（目前尚無歷史紀錄，這是第一期發刊。）"
    return "\n".join(
        f"- {item.get('date')}｜{item.get('tag', '')}：{item.get('title', '')}"
        for item in entries
    )


def strip_html_tags(raw: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw or "")).strip()


def fetch_health_rss_articles(
    keywords: list[str], exclude_urls: set[str], max_results: int = 2
) -> list[dict[str, str]]:
    """從權威大眾健康 RSS（ScienceDaily 抗老/醫學、台灣 Heho 健康）依今日主題關鍵字挑出最貼合的人類健康新知（0 元）。"""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; FuDailyHealthBot/1.0)"}
    scored_items: list[tuple[int, dict[str, str]]] = []
    kw_lower = [k.lower() for k in keywords]

    for source_name, feed_url in HEALTH_RSS_FEEDS:
        try:
            resp = requests.get(feed_url, headers=headers, timeout=15)
            if not resp.ok:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:20]:
                url = (item.findtext("link") or "").strip()
                if not url or url in exclude_urls:
                    continue
                title = strip_html_tags(item.findtext("title") or "")
                desc = strip_html_tags(item.findtext("description") or "")[:1000]
                pubdate = (item.findtext("pubDate") or "").strip()[:22]
                if not title:
                    continue
                haystack = f"{title} {desc}".lower()
                score = sum(2 if kw in title.lower() else 1 for kw in kw_lower if kw in haystack)
                scored_items.append(
                    (
                        score,
                        {
                            "title": title,
                            "journal": source_name,
                            "pubdate": pubdate,
                            "abstract": desc,
                            "url": url,
                        },
                    )
                )
        except Exception as exc:
            print(f"⚠️ RSS 來源 {source_name} 暫時無法連線：{exc}", file=sys.stderr)

    # 依主題相關度由高到低排序，優先選真正命中今日主題的新知
    scored_items.sort(key=lambda x: x[0], reverse=True)
    picked: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for score, art in scored_items:
        if art["url"] in seen_urls:
            continue
        if score == 0 and picked:
            break
        seen_urls.add(art["url"])
        picked.append(art)
        if len(picked) >= max_results:
            break
    return picked


def fetch_pubmed_articles(query: str, exclude_urls: set[str], max_results: int = 2) -> list[dict[str, str]]:
    """使用美國國家醫學圖書館 PubMed 官方免費 API 抓取『人類研究』最新真實論文與摘要（0 元、免 Key）。"""
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    try:
        search_resp = requests.get(
            f"{base}/esearch.fcgi",
            params={
                "db": "pubmed",
                "term": query,
                "retmode": "json",
                "sort": "pub+date",
                "retmax": 12,
            },
            timeout=15,
        )
        search_resp.raise_for_status()
        id_list = [
            pmid
            for pmid in search_resp.json().get("esearchresult", {}).get("idlist", [])
            if f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" not in exclude_urls
        ][:6]
        if not id_list:
            return []

        fetch_resp = requests.get(
            f"{base}/efetch.fcgi",
            params={"db": "pubmed", "id": ",".join(id_list), "retmode": "xml"},
            timeout=20,
        )
        fetch_resp.raise_for_status()
        root = ET.fromstring(fetch_resp.content)

        articles: list[dict[str, str]] = []
        for art in root.findall(".//PubmedArticle"):
            pmid_el = art.find(".//MedlineCitation/PMID")
            title_el = art.find(".//ArticleTitle")
            if pmid_el is None or title_el is None:
                continue
            pmid = (pmid_el.text or "").strip()
            title = "".join(title_el.itertext()).strip().rstrip(".")
            if not pmid or not title:
                continue
            journal_el = art.find(".//Journal/Title")
            journal = (journal_el.text or "PubMed 人類研究").strip() if journal_el is not None else "PubMed 人類研究"
            ab_els = art.findall(".//Abstract/AbstractText")
            abstract = " ".join("".join(e.itertext()).strip() for e in ab_els)[:1000]
            if not abstract:
                continue
            low_blob = f"{title} {journal} {abstract[:300]}".lower()
            if "molecules (basel" in journal.lower() or any(bad in low_blob for bad in OBSCURE_PAPER_KEYWORDS):
                continue
            year_el = art.find(".//JournalIssue/PubDate/Year")
            month_el = art.find(".//JournalIssue/PubDate/Month")
            pubdate = " ".join(
                x for x in [(year_el.text or "").strip() if year_el is not None else "", (month_el.text or "").strip() if month_el is not None else ""] if x
            )
            articles.append(
                {
                    "pmid": pmid,
                    "title": title,
                    "journal": f"PubMed・{journal}",
                    "pubdate": pubdate,
                    "abstract": abstract,
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                }
            )
            if len(articles) >= max_results:
                break
        return articles
    except Exception as exc:
        print(f"⚠️ PubMed 人類文獻抓取暫時失敗：{exc}", file=sys.stderr)
        return []


def clean_markdown_for_line(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1\n🔗 \2", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"(?m)^#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def extract_title(article_text: str, fallback: str) -> str:
    for line in article_text.splitlines():
        s = line.strip()
        if "】" in s and any(k in s for k in ["週一", "週二", "週三", "週四", "週五", "週末"]):
            after = s.split("】", 1)[1].strip()
            if after:
                return after[:60]
    return fallback


def append_verified_citations(article_text: str, citations: list[dict[str, str]]) -> str:
    if not citations:
        return article_text
    marker = "📖 今日參考文獻與資料來源"
    base_text = article_text.split(marker, 1)[0].rstrip() if marker in article_text else article_text.rstrip()
    ref_lines = ["", "", marker]
    for idx, cite in enumerate(citations, start=1):
        meta = f"（{cite['journal']}, {cite['pubdate']}）" if cite.get("journal") else ""
        ref_lines.append(f"{idx}. {cite['title']}{meta}")
        ref_lines.append(f"🔗 {cite['url']}")
    return base_text + "\n" + "\n".join(ref_lines)


def generate_daily_article(
    client: genai.Client | None,
    now_tw: datetime,
    theme: dict[str, str],
    recent_topics: str,
    pubmed_articles: list[dict[str, str]],
) -> tuple[str, str]:
    """使用 Gemini 4 Hydrogen Free Tier（0 元）生成今日 fu日常家庭健康知識報。"""
    system_instruction = PROMPT_PATH.read_text(encoding="utf-8")
    date_label = f"{now_tw.year}年{now_tw.month}月{now_tw.day}日"

    if pubmed_articles:
        refs_context = "\n".join(
            f"- {'【首選大眾科普】' if 'ScienceDaily' in a['journal'] or 'Heho' in a['journal'] else '【備選醫學論文】'}來源：{a['journal']}（{a.get('pubdate', '')}）｜標題：{a['title']}\n  摘要：{a.get('abstract', '（無摘要）')}\n  網址：{a['url']}"
            for a in pubmed_articles
        )
    else:
        refs_context = "（今日未取得外部文獻清單，請以穩健、已被醫學界廣泛證實的基礎衛教知識撰寫，切勿編造網址。）"

    overrides = load_pdca_overrides()
    extra_rules = overrides.get("extra_writing_rules") or []
    avoid_phrases = overrides.get("avoid_phrases") or []
    comment_topics = overrides.get("priority_topics_from_comments") or []
    pdca_lines: list[str] = []
    if extra_rules:
        pdca_lines.append("【每週 PDCA 實戰優化規則（務必參考）】\n" + "\n".join(f"- {r}" for r in extra_rules[:6]))
    if comment_topics:
        pdca_lines.append("【YouTube 觀眾留言許願／關注方向（若今日文獻有相關可優先切入）】\n" + "\n".join(f"- {t}" for t in comment_topics[:5]))
    if avoid_phrases:
        pdca_lines.append("【禁用詞彙】：" + "、".join(str(p) for p in avoid_phrases[:12]))
    pdca_block = ("\n\n" + "\n".join(pdca_lines)) if pdca_lines else ""

    user_prompt = f"""今天是 {date_label}。
今日星期主題標籤：{theme['tag']}
今日撰寫焦點：{theme['focus']}

以下是系統今天抓回來的真實人類健康資料。請**務必優先從標註「【首選大眾科普】」的 ScienceDaily 或 Heho 台灣健康中挑選 1 篇最貼近台灣家庭日常的研究**深入轉譯（只有當首選科普完全不合適時才改選備選論文；嚴禁挑選冷門中藥化學成分清單或堆疊專業化學分子名詞與拉丁學名）：
{refs_context}

以下是最近 30 天已經發過的主題，請務必避開重複的切入角度：
{recent_topics}{pdca_block}

重要提醒（務必逐條遵守）：
1. 全程使用道地台灣口語繁體中文（用「透過」非「通過」、「發炎」非「炎症」、「氧化壓力」非「氧化應激」、「品質」非「質量」、「小撇步」非「小貼士」、「保健品」非「補充劑」），嚴禁 Markdown 星號 `**` 或井號 `#`。
2. 頻道名稱為「fu日常」，請勿提及舊名稱（如 fo.lab 或 只做一件事）。
3. 對象是一般非素食台灣家庭與長輩，不要預設吃素或五辛禁忌。
4. 開頭第一行固定為：`⚠️ 本建議僅供日常衛教與健康參考，不具備醫療診斷或治療效力，身體不適請務必諮詢專業醫師。`
5. 不要寫 `【星期主題】標題`，嚴格採用「版型 B」結構，總正文約 **180～220 字**：
   - 免責聲明
   - 空行
   - `早安！這裡是 fu日常 ☀️`
   - `今天是 {date_label}`
   - 空行
   - `🔍 新發現：`（60～80 字，明確點出該篇研究的具體發現、數據或反常識亮點，唸起來自然像聊天）
   - `💡 為什麼：`（45～65 字，用生活化比喻白話講清楚身體原理，絕不照抄英文化學專有名詞）
   - `✅ 這樣做：`（55～75 字，給出 1～2 個具體可量化的做法或提醒，寫明時間、份量、頻率或留意族群）
   - 空行
   - `💛 fu日常 · 陪家人一起輕鬆保養每一天`
6. 嚴禁寫出「健康很重要、要多運動、多休息、均衡飲食」等無資訊量的套話；切勿自行編造網址。
"""

    raw_text = call_free_text_llm(client, system_instruction, user_prompt)
    if not raw_text:
        raise RuntimeError("文字模型回傳空內容。")

    cleaned = normalize_taiwan_zh(clean_markdown_for_line(raw_text))
    # 若未特別設定 APPEND_CITATIONS=true，保持極簡 LINE 版面不附長網址清單（文獻仍留存於 history.json 備查）
    final_article = (
        append_verified_citations(cleaned, pubmed_articles)
        if env_bool("APPEND_CITATIONS", default=False)
        else cleaned
    )
    title = extract_title(final_article, fallback=theme["tag"])
    return final_article, title


def generate_obsidian_deep_dive(
    client: genai.Client | None,
    article_text: str,
    theme: dict[str, str],
    pubmed_articles: list[dict[str, str]],
) -> str:
    """為 Obsidian 與 30 秒短影音產出 300～420 字完整深讀版（含研究背景、關鍵數據、白話機制與安全就醫提醒）。"""
    refs_context = "\n".join(
        f"- 來源：{a['journal']}（{a.get('pubdate', '')}）｜標題：{a['title']}\n  摘要：{a.get('abstract', '')}"
        for a in pubmed_articles
    ) or "（無額外外部摘要）"

    prompt = f"""你是台灣家庭健康頻道「fu日常」的主編。我們剛完成今天的 LINE 精簡版早安報，現在請為收藏在 Obsidian 的完整筆記，撰寫一段 **320～420 字** 的深度白話解析（道地台灣繁體中文，適合一般非素食家庭長輩與家屬收藏閱讀）。

請嚴格依照以下 3 個小節輸出（可使用 ### 小標，內容務必緊扣 LINE 早安報選中的那篇核心研究，補充更多真實數據、對象與安全提醒，絕不編造不存在的數字）：

### 📖 研究背景與關鍵數據
（100～140 字：交代這項研究的來源機構/期刊、觀察對象、具體數據或對照結果）

### 🔬 身體機制白話解說
（100～130 字：用長輩一聽就懂的生活比喻，把為什麼會這樣講清楚）

### 🛡️ 實用指南與安全提醒
（110～150 字：給出具體可執行的日常調整、常見誤區，以及有慢性病或服藥長輩的就醫/諮詢提醒）

今日主題：{theme['tag']}
今日 LINE 早安報（請以此篇選中的核心觀點延伸深挖）：
{article_text}

原始文獻摘要參考：
{refs_context[:3500]}
"""
    try:
        raw = call_free_text_llm(client, "", prompt)
        return normalize_taiwan_zh(raw.strip())
    except Exception as exc:
        print(f"⚠️ Obsidian 深讀版生成略過：{exc}", file=sys.stderr)
        return ""


def _parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            return json.loads(m.group(0))
        raise


def strip_bullet_prefix(text: str) -> str:
    """移除模型偶爾誤抄的「第 1 條」「1.」「①」「•」等冗餘前綴（圖卡已有圓形編號）。"""
    s = text.strip()
    s = re.sub(r"^(?:第\s*[1-3一二三]\s*[條點項]\s*[:：\-－、]?\s*|[1-3①②③][\.\、:：\)\s]+|[•・\-–—]\s*)", "", s)
    return s.strip()


def smart_fit_sentence(
    client: genai.Client | None,
    text: str,
    *,
    max_len: int,
    label: str,
) -> str:
    """絕不盲目硬截字元！超長時優先請雲端模型改寫成完整精煉短句，其次才按標點完整截斷。"""
    s = normalize_taiwan_zh(re.sub(r"\s+", " ", text or "").strip())
    if len(s) <= max_len:
        return s

    # 1. 優先請免費 70B 改寫為不超字數的完整自然台灣短句
    try:
        shorten_prompt = (
            f"請把下面這句「{label}」精簡改寫成 **不超過 {max_len} 個字** 的完整、自然、有吸引力的台灣繁體中文短句"
            f"（保留原本最重要的關鍵字或數字，絕不可斷詞或只留半句，只輸出改寫後的純文字，不要加引號或任何解釋）：\n{s}"
        )
        rewritten = normalize_taiwan_zh(call_free_text_llm(client, "", shorten_prompt)).strip().strip("「」『』\"'")
        rewritten = re.sub(r"\s+", " ", rewritten).strip()
        if label == "今日小行動":
            rewritten = re.sub(r"[【】]", "", rewritten).strip()
        if 4 <= len(rewritten) <= max_len:
            return rewritten
        if len(rewritten) < len(s) and len(rewritten) >= 4:
            s = rewritten
    except Exception:
        pass

    # 2. 若仍略長，僅在完整子句標點處截斷（絕不切在詞彙中間或留逗號尾巴）
    if len(s) > max_len:
        for sep in ("！", "？", "。", "，", "、", "：", " "):
            idx = s.rfind(sep, 0, max_len + 1)
            if idx >= max(6, max_len // 2):
                candidate = s[: idx + (1 if sep in {"！", "？"} else 0)].rstrip("，、：: ")
                if len(candidate) <= max_len:
                    return candidate
    return s


def generate_daily_bundle_single_call(
    client: genai.Client | None,
    now_tw: datetime,
    theme: dict[str, str],
    recent_topics: str,
    pubmed_articles: list[dict[str, str]],
) -> dict[str, Any]:
    """省額核心：單次 70B 呼叫一次產出『版型 B 早安報＋Obsidian 400 字深讀＋圖卡重點＋4 段 30 秒 Shorts 旁白』，節省 ~70% Cloudflare Neurons。"""
    date_label = f"{now_tw.year}年{now_tw.month}月{now_tw.day}日"
    overrides = load_pdca_overrides()
    extra_rules = overrides.get("extra_writing_rules") or []
    avoid_phrases = overrides.get("avoid_phrases") or []
    comment_topics = overrides.get("priority_topics_from_comments") or []
    hook_styles = overrides.get("preferred_hook_styles") or []
    char_cfg = overrides.get("shorts_target_chars") or {}
    min_chars = max(120, min(160, int(char_cfg.get("min", 135))))
    max_chars = max(min_chars + 15, min(180, int(char_cfg.get("max", 155))))

    if pubmed_articles:
        refs_context = "\n".join(
            f"- {'【首選大眾科普】' if 'ScienceDaily' in a['journal'] or 'Heho' in a['journal'] else '【備選醫學論文】'}來源：{a['journal']}（{a.get('pubdate', '')}）｜標題：{a['title']}\n  摘要：{a.get('abstract', '')[:800]}"
            for a in pubmed_articles
        )
    else:
        refs_context = "（今日未取得外部文獻清單，請以穩健、已被醫學界廣泛證實的基礎衛教知識撰寫，切勿編造數據。）"

    pdca_hints: list[str] = []
    if extra_rules:
        pdca_hints.append("寫作規則：" + "；".join(str(r) for r in extra_rules[:4]))
    if comment_topics:
        pdca_hints.append("觀眾關注方向：" + "、".join(str(t) for t in comment_topics[:4]))
    if hook_styles:
        pdca_hints.append("Shorts 鉤子規則：" + "；".join(str(h) for h in hook_styles[:3]))
    if avoid_phrases:
        pdca_hints.append("禁用詞：" + "、".join(str(p) for p in avoid_phrases[:10]))
    pdca_text = ("\n【PDCA 優化指引】\n" + "\n".join(f"- {x}" for x in pdca_hints)) if pdca_hints else ""

    prompt = f"""你是台灣家庭健康頻道「fu日常」的主編與短影音編劇。對象是一般非素食台灣家庭與長輩（不要預設吃素或五辛禁忌，全程道地台灣口語繁體中文，嚴禁 Markdown 星號 `**`、冷門化學分子名詞或拉丁學名）。
今天是 {date_label}（{theme['tag']}），焦點：{theme['focus']}。

請從以下資料中**優先挑選 1 篇標註【首選大眾科普】且最貼近台灣長輩日常的研究**深入講透（避開近 30 天已發主題）：
{refs_context}

近期已發主題（避開重複）：
{recent_topics[:800]}{pdca_text}

請嚴格只回傳一個純 JSON 物件（不要加 ```json 或額外文字），一次產出全部欄位：
{{
  "title": "嚴格 9～14 字以內高點擊、帶反差／具體物件／數字或警示的台灣繁中主標題（絕不超過 14 字，例如『感恩竟讓死亡率直降9%！』）",
  "line_discovery": "60～80 字，鎖定今日 1 篇真實研究的具體發現、數字或反常識亮點（唸起來自然像聊天）",
  "line_why": "45～65 字，用生活化比喻白話講清楚身體原理或原因",
  "line_action": "55～75 字，給出 1～2 個具體可量化的做法或提醒（寫明時間、份量、頻率或留意族群）",
  "deep_dive_background": "100～135 字，交代研究來源機構/期刊、觀察對象與具體數據",
  "deep_dive_mechanism": "100～130 字，用長輩一聽就懂的生活比喻解釋身體運作機制",
  "deep_dive_safety": "110～145 字，具體日常指南、常見誤區，以及慢性病或服藥長輩的就醫諮詢提醒",
  "bullets": [
    "11～16 字以內自然台灣白話短句（關鍵發現，用【】框 1 個關鍵詞，嚴禁寫『第1條』）",
    "11～16 字以內自然台灣白話短句（背後原因，用【】框 1 個關鍵詞，嚴禁寫『第2條』）",
    "11～16 字以內自然台灣白話短句（生活做法，用【】框 1 個關鍵詞，嚴禁寫『第3條』）"
  ],
  "action_tip": "嚴格 10～16 字以內親切自然的一句具體行動（不要加【】括號）",
  "scene_prompt": "One cheerful English sentence describing a cute, warm Japanese picture-book illustration matching today's specific health topic, featuring an adorable chubby glowing golden mitochondrion character with happy smiling eyes and cute daily-life props. Strictly NO text.",
  "shorts_beats": [
    {{"subtitle": "14字內反常識鉤子大字幕", "speech": "第1段（32～38字）：第1秒直接拋出反常識痛點、警示或數字，嚴禁開場先說『早安』或『這裡是福日常』"}},
    {{"subtitle": "重點①14字內發現大字幕", "speech": "第2段（32～40字）：承接上段（不重複數字），補充研究觀察對象或生活關聯"}},
    {{"subtitle": "重點②14字內原理大字幕", "speech": "第3段（34～40字）：用一個簡單生活比喻講清楚身體為什麼會這樣運作"}},
    {{"subtitle": "留言1〇〇、2〇〇（14字內）", "speech": "第4段（34～40字）：給出1個具體做法後接『你平常會〇〇嗎？留言 1 會、2 不會！我是福日常，明天見！』"}}
  ]
}}

提醒：4 段 shorts_beats 的 speech 總字數請精準控制在 {min_chars}～{max_chars} 字之間（約 28～33 秒），且每段絕不重複同一句話。
"""
    raw = call_free_text_llm(client, "", prompt, max_tokens=2200)
    data = _parse_json_object(raw)

    disc = normalize_taiwan_zh(clean_markdown_for_line(str(data.get("line_discovery") or ""))).lstrip("🔍新發現：: ")
    why = normalize_taiwan_zh(clean_markdown_for_line(str(data.get("line_why") or ""))).lstrip("💡為什麼：: ")
    act = normalize_taiwan_zh(clean_markdown_for_line(str(data.get("line_action") or ""))).lstrip("✅這樣做：: ")
    if not (disc and why and act):
        raise ValueError("單次整包 JSON 缺少 line_discovery/line_why/line_action")

    article_text = (
        "⚠️ 本建議僅供日常衛教與健康參考，不具備醫療診斷或治療效力，身體不適請務必諮詢專業醫師。\n\n"
        "早安！這裡是 fu日常 ☀️\n"
        f"今天是 {date_label}\n\n"
        f"🔍 新發現：{disc}\n"
        f"💡 為什麼：{why}\n"
        f"✅ 這樣做：{act}\n\n"
        "💛 fu日常 · 陪家人一起輕鬆保養每一天"
    )

    bg = normalize_taiwan_zh(str(data.get("deep_dive_background") or "").strip())
    mech = normalize_taiwan_zh(str(data.get("deep_dive_mechanism") or "").strip())
    safe = normalize_taiwan_zh(str(data.get("deep_dive_safety") or "").strip())
    deep_parts = []
    if bg:
        deep_parts.append(f"### 📖 研究背景與關鍵數據\n{bg}")
    if mech:
        deep_parts.append(f"### 🔬 身體機制白話解說\n{mech}")
    if safe:
        deep_parts.append(f"### 🛡️ 實用指南與安全提醒\n{safe}")
    deep_dive_text = "\n\n".join(deep_parts)

    # 使用不額外燒 LLM 的標點優雅精簡，徹底防切字又零額外 Neurons
    raw_title = normalize_taiwan_zh(str(data.get("title") or theme["tag"]).strip())
    clean_title = smart_fit_sentence(None, raw_title, max_len=15, label="圖卡主標題")
    raw_bullets = [
        strip_bullet_prefix(normalize_taiwan_zh(str(b).strip()))
        for b in (data.get("bullets") or [])
        if str(b).strip()
    ][:3]
    clean_bullets = [smart_fit_sentence(None, b, max_len=20, label="圖卡重點") for b in raw_bullets if b]
    if len(clean_bullets) < 3:
        clean_bullets = [
            "跟著今日新知，幫細胞【充飽好元氣】",
            "三餐多吃【原型食物】營養均衡少負擔",
            "飯後起身【溫和散步】維持代謝好體力",
        ]
    raw_tip = normalize_taiwan_zh(re.sub(r"[【】]", "", str(data.get("action_tip") or "")).strip())
    clean_tip = smart_fit_sentence(None, raw_tip or "今天飯後輕鬆散步 15 分鐘幫助代謝", max_len=18, label="今日小行動")
    scene_prompt = str(data.get("scene_prompt") or theme["default_scene"]).strip()

    shorts_beats: list[dict[str, str]] = []
    raw_beats = data.get("shorts_beats") or []
    if isinstance(raw_beats, list) and len(raw_beats) == 4:
        for item in raw_beats:
            if not isinstance(item, dict):
                continue
            sub = normalize_taiwan_zh(str(item.get("subtitle") or "").strip())
            sp = normalize_taiwan_zh(str(item.get("speech") or "").strip())
            if len(sub) > 22:
                sub = smart_fit_sentence(None, sub, max_len=22, label="短片字幕")
            if sub and len(sp) >= 16:
                shorts_beats.append({"subtitle": sub, "speech": sp})
    if len(shorts_beats) != 4:
        shorts_beats = []

    return {
        "title": clean_title,
        "article_text": article_text,
        "deep_dive_text": deep_dive_text,
        "card_meta": {
            "title": clean_title,
            "bullets": clean_bullets,
            "action_tip": clean_tip,
            "scene_prompt": scene_prompt,
        },
        "shorts_beats": shorts_beats,
    }


def extract_card_metadata(
    client: genai.Client | None,
    article_text: str,
    theme: dict[str, str],
    fallback_title: str,
) -> dict[str, Any]:
    """提煉可愛圖卡的大字標題、3 條自然順口的台灣白話重點（發現→原因→做法）、今日小行動與繪本英文場景。"""
    prompt = f"""請根據以下「fu日常」今日健康日報，產出「3:4 可愛風健康圖卡」所需的 JSON（只輸出純 JSON 物件，不要加任何說明或 ```json）：
{{
  "title": "嚴格控制在 9～14 字以內的完整高點擊台灣繁中主標題（一行就能排滿不換行、必須帶反差／具體物件／數字或警示，例如『感恩竟能降9%死亡率』『別用熱水洗臉！好菌正流失』；絕不可超過 14 字，也不要用平淡口號）",
  "bullets": [
    "11～16 字以內自然台灣白話短句（寫關鍵發現，用【】框出 1 個關鍵詞，前面絕對不要寫『第1條』）",
    "11～16 字以內自然台灣白話短句（寫背後原因，用【】框出 1 個關鍵詞，前面絕對不要寫『第2條』）",
    "11～16 字以內自然台灣白話短句（寫生活做法，用【】框出 1 個關鍵詞，前面絕對不要寫『第3條』）"
  ],
  "action_tip": "嚴格控制在 10～16 字以內的完整一句具體行動（不要加【】括號，例如：今晚睡前寫下一件感恩小事）",
  "scene_prompt": "One cheerful English sentence describing a cute, warm Japanese picture-book illustration matching today's specific health topic, featuring an adorable chubby glowing golden mitochondrion character with happy smiling eyes and cute daily-life props. Strictly NO text."
}}

【極重要：字數上限與順口度正反例（務必遵守）】
- ❌ 嚴禁超長會被切斷的標題：「感恩降低9%死亡率！心血管疾病不再恐懼」（19字太長）、「老化腸道細菌竟干擾大腦通訊？記憶力受損」（20字太長）
- ✅ 滿分精煉標題（10～14字）：「感恩竟讓死亡率直降9%！」、「老化腸道菌正偷走記憶力！」、「養狗竟讓心血管風險大降」
- ❌ 嚴禁在 bullets 開頭寫「第 1 條」「第 2 條」「第 3 條」或超過 18 字長句
- ✅ 滿分順口重點（11～16字）：「每天懷抱【感恩】能降低心血管風險」、「減少體內【發炎反應】血壓更平穩」、「睡前寫下【一件好事】放鬆自律神經」

今日健康日報：
{article_text[:2500]}
"""
    try:
        raw = call_free_text_llm(client, "", prompt)
        data = _parse_json_object(raw)
        raw_bullets = [
            strip_bullet_prefix(normalize_taiwan_zh(str(b).strip()))
            for b in data.get("bullets", [])
            if str(b).strip()
        ][:3]
        bullets = [
            smart_fit_sentence(client, b, max_len=20, label="圖卡重點")
            for b in raw_bullets
            if b
        ]
        raw_tip = normalize_taiwan_zh(re.sub(r"[【】]", "", str(data.get("action_tip") or "")).strip())
        clean_tip = smart_fit_sentence(client, raw_tip or "今天飯後輕鬆散步 15 分鐘幫助代謝", max_len=18, label="今日小行動")
        raw_title = normalize_taiwan_zh(str(data.get("title") or fallback_title).strip())
        clean_title = smart_fit_sentence(client, raw_title, max_len=15, label="圖卡主標題")
        return {
            "title": clean_title,
            "bullets": bullets or [
                "跟著今日新知，幫細胞【充飽好元氣】",
                "三餐多吃【原型食物】營養均衡少負擔",
                "飯後起身【溫和散步】維持代謝好體力",
            ],
            "action_tip": clean_tip,
            "scene_prompt": str(data.get("scene_prompt") or theme["default_scene"]).strip(),
        }
    except Exception as exc:
        print(f"⚠️ 提煉圖卡摘要失敗，改用預設欄位：{exc}", file=sys.stderr)
        return {
            "title": smart_fit_sentence(None, normalize_taiwan_zh(fallback_title), max_len=15, label="圖卡主標題"),
            "bullets": [
                "跟著今日新知，幫細胞【充飽好元氣】",
                "三餐多吃【原型食物】營養均衡少負擔",
                "飯後起身【溫和散步】維持代謝好體力",
            ],
            "action_tip": "今天飯後輕鬆散步 15 分鐘幫助代謝",
            "scene_prompt": theme["default_scene"],
        }


def build_public_image_url(relative_card_path: str) -> str:
    custom_base = os.getenv("IMAGE_BASE_URL", "").strip().rstrip("/")
    if custom_base:
        return f"{custom_base}/{relative_card_path.lstrip('/')}"
    github_repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    github_ref = os.getenv("GITHUB_REF_NAME", "main").strip() or "main"
    if github_repo:
        encoded_path = urllib.parse.quote(relative_card_path.lstrip("/"))
        return f"https://raw.githubusercontent.com/{github_repo}/{github_ref}/{encoded_path}"
    return ""


def wait_for_image_url_ready(url: str, max_attempts: int = 8, delay_seconds: int = 3) -> bool:
    if not url.startswith("https://"):
        return False
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.head(url, timeout=10, allow_redirects=True)
            content_type = resp.headers.get("Content-Type", "")
            if resp.status_code == 200 and ("image" in content_type or "octet-stream" in content_type):
                return True
            print(f"[等待圖卡生效 {attempt}/{max_attempts}] status={resp.status_code}, type={content_type}")
        except requests.RequestException as exc:
            print(f"[等待圖卡生效 {attempt}/{max_attempts}] 請求異常: {exc}")
        time.sleep(delay_seconds)
    return False


def split_text_for_line(text: str, max_len: int = 4500) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= max_len:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = paragraph[:max_len]
    if current:
        chunks.append(current)
    return chunks[:4]


def send_line_messages(messages: list[dict[str, Any]], target_id: str | None = None) -> None:
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("缺少環境變數 LINE_CHANNEL_ACCESS_TOKEN。")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    if target_id:
        endpoint = "https://api.line.me/v2/bot/message/push"
        payload: dict[str, Any] = {"to": target_id, "messages": messages[:5]}
    else:
        endpoint = "https://api.line.me/v2/bot/message/broadcast"
        payload = {"messages": messages[:5]}

    resp = requests.post(endpoint, headers=headers, json=payload, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"LINE API 回傳錯誤 {resp.status_code}: {resp.text}")


def notify_admin_error(error_message: str) -> None:
    admin_id = os.getenv("LINE_ADMIN_USER_ID", "").strip()
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not admin_id or not token:
        return
    try:
        send_line_messages(
            messages=[{"type": "text", "text": f"⚠️ fu日常每日健康報自動發送異常通知：\n{error_message[:800]}"}],
            target_id=admin_id,
        )
    except Exception as exc:
        print(f"發送管理員錯誤通知失敗: {exc}", file=sys.stderr)


def run_generate() -> None:
    now_tw = datetime.now(TAIPEI_TZ)
    today_str = now_tw.strftime("%Y-%m-%d")
    theme = WEEKDAY_THEMES[now_tw.weekday()]

    history = load_history()
    force_run = env_bool("FORCE_RUN", default=False)
    already_sent = any(e.get("date") == today_str for e in history.get("entries", []))
    if already_sent and not force_run:
        print(f"今日（{today_str}）已產生過日報，略過重複生成。若需強制重發請設 FORCE_RUN=true。")
        PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
        PAYLOAD_PATH.write_text(
            json.dumps({"date": today_str, "skipped": True}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    cf_ready = bool(os.getenv("CF_ACCOUNT_ID", "").strip() and os.getenv("CF_API_TOKEN", "").strip())
    if not api_key and not cf_ready:
        raise RuntimeError("請至少設定 GEMINI_API_KEY 或 Cloudflare Workers AI（CF_ACCOUNT_ID / CF_API_TOKEN）。")

    used_urls = {
        url
        for entry in history.get("entries", [])[-30:]
        for url in entry.get("urls", [])
    }

    print(f"[{today_str}] 1/4 抓取權威人類健康 RSS（ScienceDaily／Heho）與 PubMed 人類臨床研究摘要（{theme['tag']}）...")
    pdca_extra_kw = [str(k).strip() for k in (load_pdca_overrides().get("extra_rss_keywords") or []) if str(k).strip()]
    rss_keywords = list(theme.get("rss_keywords", [])) + pdca_extra_kw
    rss_articles = fetch_health_rss_articles(rss_keywords, exclude_urls=used_urls, max_results=2)
    pubmed_only = fetch_pubmed_articles(theme["pubmed_query"], exclude_urls=used_urls, max_results=2)
    pubmed_articles = rss_articles + pubmed_only
    print(f"共取得 {len(pubmed_articles)} 筆真實人類健康資料（RSS {len(rss_articles)} 篇 ＋ PubMed 人類研究 {len(pubmed_only)} 篇）。")

    client = genai.Client(api_key=api_key) if api_key else None
    recent_topics = get_recent_topics_text(history, limit=30)

    print(f"[{today_str}] 2/3 使用單次整包 70B 呼叫（省 ~70% Neurons）生成早安報＋深讀版＋圖卡重點＋30 秒 Shorts 旁白 ...")
    shorts_beats: list[dict[str, str]] = []
    card_meta: dict[str, Any] = {}
    try:
        bundle = generate_daily_bundle_single_call(client, now_tw, theme, recent_topics, pubmed_articles)
        article_text = bundle["article_text"]
        title = bundle["title"]
        deep_dive_text = bundle["deep_dive_text"]
        card_meta = bundle["card_meta"]
        shorts_beats = bundle["shorts_beats"]
        print(f"✅ 單次整包生成完成！標題：《{title}》（LINE {len(article_text)} 字／深讀 {len(deep_dive_text)} 字／Shorts {len(shorts_beats)} 段）")
    except Exception as bundle_exc:
        print(f"⚠️ 單次整包 JSON 解析回退分步生成：{bundle_exc}", file=sys.stderr)
        article_text, title = generate_daily_article(client, now_tw, theme, recent_topics, pubmed_articles)
        deep_dive_text = generate_obsidian_deep_dive(client, article_text, theme, pubmed_articles)

    card_rel_path = ""
    if env_bool("ENABLE_IMAGE", default=True):
        try:
            print(f"[{today_str}] 3/3 雲端合成 0 元可愛風 3:4 健康圖卡 ...")
            if not card_meta:
                card_meta = extract_card_metadata(client, article_text, theme, fallback_title=title)
            title = card_meta["title"]
            card_file = CARDS_DIR / f"{today_str}.png"
            raw_art_file = ROOT_DIR / "data" / "latest_raw_art.jpg"
            _, art_source = render_cute_health_card(
                date_str=today_str,
                weekday_idx=now_tw.weekday(),
                header=theme["tag"],
                title=card_meta["title"],
                bullets=card_meta["bullets"],
                action_tip=card_meta["action_tip"],
                scene_prompt=card_meta["scene_prompt"],
                output_path=card_file,
                save_raw_art_path=raw_art_file,
            )
            card_rel_path = f"cards/{today_str}.png"
            print(f"圖卡渲染完成：{card_rel_path}（插畫來源：{art_source}）")
        except Exception as exc:
            print(f"⚠️ 圖卡製作失敗，自動降級為純文字推播：{exc}", file=sys.stderr)

    payload = {
        "date": today_str,
        "weekday": WEEKDAY_NAMES[now_tw.weekday()],
        "category": theme["category"],
        "skipped": False,
        "tag": theme["tag"],
        "title": title,
        "article_text": article_text,
        "deep_dive_text": deep_dive_text,
        "card_rel_path": card_rel_path,
        "card_meta": card_meta,
        "shorts_beats": shorts_beats,
        "pubmed_articles": pubmed_articles,
        "urls": [a["url"] for a in pubmed_articles],
    }
    PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
    PAYLOAD_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 同步寫入 archive/YYYY-MM-DD.json（供 Mac 本機開機自動同步至 Obsidian 與桌面）
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    archive_file = ARCHIVE_DIR / f"{today_str}.json"
    archive_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    entries = [e for e in history.get("entries", []) if e.get("date") != today_str]
    entries.append(
        {
            "date": today_str,
            "tag": theme["tag"],
            "category": theme["category"],
            "title": title,
            "urls": payload["urls"],
        }
    )
    history["entries"] = entries
    save_history(history)
    print(f"已更新 data/history.json、data/latest_payload.json 與 {archive_file.relative_to(ROOT_DIR)}。")


def run_send() -> None:
    if not PAYLOAD_PATH.exists():
        raise RuntimeError("找不到 data/latest_payload.json，請先執行 --mode generate。")

    payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
    if payload.get("skipped"):
        print(f"今日（{payload.get('date')}）標記為略過，不重複推播。")
        return

    article_text: str = payload["article_text"]
    card_rel_path: str = payload.get("card_rel_path", "")
    dry_run = env_bool("DRY_RUN", default=False)

    messages: list[dict[str, Any]] = []
    if card_rel_path and env_bool("ENABLE_IMAGE", default=True):
        image_url = build_public_image_url(card_rel_path)
        if dry_run:
            print(f"[DRY_RUN] 已產出圖卡：{card_rel_path}（上線後外鏈：{image_url or '自動使用 GitHub Raw URL'}）")
        elif image_url and wait_for_image_url_ready(image_url):
            messages.append(
                {
                    "type": "image",
                    "originalContentUrl": image_url,
                    "previewImageUrl": image_url,
                }
            )
            print(f"圖卡外鏈驗證通過：{image_url}")
        else:
            print(f"⚠️ 圖卡外鏈尚未公開可存取（{image_url}），自動降級為純文字推播。")

    for chunk in split_text_for_line(article_text):
        messages.append({"type": "text", "text": chunk})

    if dry_run:
        print("\n========== [DRY_RUN] fu日常 LINE 免費圖文版預覽 ==========\n")
        print(article_text)
        print("\n==========================================================\n")
        return

    target_id = os.getenv("LINE_TARGET_ID", "").strip() or None
    mode_label = f"Push ({target_id[:6]}...)" if target_id else "Broadcast（所有已加好友的家人）"
    print(f"正在透過 LINE Messaging API 發送（{mode_label}，共 {len(messages)} 則氣泡）...")
    send_line_messages(messages=messages, target_id=target_id)
    print("✅ fu日常 LINE 每日健康知識報（0 元可愛圖文版）發送成功！")


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    parser = argparse.ArgumentParser(description="fu日常｜每日粒線體與健康知識報自動發送腳本（100% 0 元全雲端可愛圖文版）")
    parser.add_argument(
        "--mode",
        choices=["generate", "send", "all"],
        default="all",
        help="執行模式：generate（僅生成）、send（僅推播）、all（生成並推播）",
    )
    args = parser.parse_args()

    try:
        if args.mode in {"generate", "all"}:
            run_generate()
        if args.mode in {"send", "all"}:
            run_send()
    except Exception as exc:
        print(f"❌ 執行失敗：{exc}", file=sys.stderr)
        if not env_bool("DRY_RUN", default=False):
            notify_admin_error(str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
