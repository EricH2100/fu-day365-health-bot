#!/usr/bin/env python3
"""fu日常｜每日理財報：100% 0 元全雲端可愛風圖文推播腳本（零本地模型）。

全雲端 0 元架構：
  1. 台灣與國際大眾財經科普 RSS / 公開 API + 台灣證交所 OpenAPI / 美聯儲 FRED 公開數據（0 元、免付費 Key）
  2. Cloudflare Workers AI 免費 70B 大模型（異常自動回退 Gemini）：
     - 單題深挖撰寫 LINE 版型 B（180～220 字，強制合規免責聲明 + 台灣財經用語自動糾偏）
     - 同步撰寫 Obsidian 專享深讀版（320～420 字，分三小節）
     - 提煉 3:4 圖卡大字重點與可愛小金豬／小金幣繪本英文場景
  3. Cloudflare Workers AI 免費 Flux（steps=6）+ 雲端 Playwright 排版 -> 1080x1440 (3:4) 大字圖卡
  4. LINE Messaging API -> 同一次請求發送 [3:4 可愛圖卡 + 文字日報]

支援執行模式：
  - --mode generate : 抓資料、生成文案／深讀版／3:4 圖卡，寫入 data/latest_finance_payload.json、finance_archive/ 與 data/finance_history.json
  - --mode send     : 讀取 data/latest_finance_payload.json，驗證圖卡外鏈 200 OK 後推播到 LINE
  - --mode all      : 一次執行 generate + send（適合本地 DRY_RUN 預覽）
"""

from __future__ import annotations

import argparse
import email.utils
import html
import json
import os
import re
import statistics
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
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

try:
    from google import genai
except ImportError:
    genai = None  # type: ignore[assignment]

try:
    from zoneinfo import ZoneInfo

    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from render_finance_card import render_cute_finance_card  # noqa: E402
from text_fit import clean_bullet_prefix, fit_complete_text  # noqa: E402

PROMPT_PATH = ROOT_DIR / "prompts" / "finance_skill.md"
PDCA_OVERRIDES_PATH = ROOT_DIR / "prompts" / "finance_pdca_overrides.json"
HISTORY_PATH = ROOT_DIR / "data" / "finance_history.json"
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_finance_payload.json"
ARCHIVE_DIR = ROOT_DIR / "finance_archive"
CARDS_DIR = ROOT_DIR / "finance_cards"
RAW_ART_PATH = ROOT_DIR / "data" / "latest_finance_raw_art.jpg"

BRAND_NAME = "fu日常 · 每日理財報"
DISCLAIMER_LINE = (
    "⚠️ 本內容僅供日常理財知識與財務教育參考，不構成任何投資建議、個股推薦或買賣邀約，投資前請審慎評估自身風險承受度。"
)
FOOTER_LINE = "💛 fu日常 · 每日理財報 · 陪家人一起安心累積每一天"

TEXT_MODEL = "gemini-4-hydrogen"
CF_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
CF_LIGHT_MODEL = "@cf/meta/llama-3.1-8b-instruct-fast"

WEEKDAY_NAMES = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

# 台灣財經用語自動糾偏表（程式碼層強制後處理）
TAIWAN_FINANCE_REPLACEMENTS: list[tuple[str, str]] = [
    ("通脹", "通膨"),
    ("市盈率", "本益比"),
    ("股息率", "殖利率"),
    ("國債", "公債"),
    ("質量", "品質"),
    ("通過", "透過"),
    ("小貼士", "小撇步"),
    ("視頻", "影片"),
    ("信息", "資訊"),
    ("點贊", "按讚"),
    ("賬戶", "帳戶"),
    ("賬單", "帳單"),
    ("資金水平", "資金水位"),
    ("美聯儲", "聯準會"),
    ("回報率", "報酬率"),
    ("收益率", "報酬率"),
    ("劃算", "划算"),
    ("計劃", "計畫"),
    ("房貸合同", "房貸合約"),
    ("貸款合同", "貸款合約"),
    ("合同", "合約"),
    ("理財產品", "理財商品"),
    ("金融產品", "金融商品"),
    ("養老金", "退休金"),
    ("工資", "薪資"),
    ("社保", "勞保"),
    ("銀行卡", "提款卡"),
    ("房產", "房地產"),
]

# 自動過濾名單：排除單一冷門個股短線喊盤、高槓桿、幣圈炒作與純數學公式論文
BLACKLIST_KEYWORDS = [
    "漲停",
    "跌停",
    "飆股",
    "主力",
    "籌碼",
    "當沖",
    "選擇權",
    "期貨",
    "權證",
    "融資融券",
    "比特幣",
    "加密貨幣",
    "虛擬貨幣",
    "狗狗幣",
    "迷因幣",
    "喊買",
    "喊進",
    "目標價",
    "法說會",
    "營收創新高",
    "操盤",
    "作帳",
    "抄底",
    "crypto",
    "bitcoin",
    "ethereum",
    "meme stock",
    "options trading",
    "day trading",
    "short squeeze",
    "econometric",
    "stochastic differential",
]

# 實測 200 OK 台灣與國際大眾理財科普源
FINANCE_RSS_FEEDS: list[tuple[str, str, str]] = [
    ("市場先生 Mr.Market", "https://rich01.com/feed/", "tw"),
    ("綠角財經筆記", "https://greenhornfinancefootnote.blogspot.com/feeds/posts/default", "tw"),
    ("CNBC Personal Finance", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=21324812", "intl"),
    ("CNBC Economy", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258", "intl"),
    ("A Wealth of Common Sense", "https://awealthofcommonsense.com/feed/", "intl"),
]

# 鉅亨網免 Key 公開 JSON API（實測 200 OK，含豐富摘要與數據）
CNYES_API_SOURCES: list[tuple[str, str]] = [
    ("鉅亨網 基金與ETF", "https://api.cnyes.com/media/api/v1/newslist/category/fund?limit=12"),
    ("鉅亨網 國際總經", "https://api.cnyes.com/media/api/v1/newslist/category/wd_macro?limit=10"),
]

# 每週 7 天主題輪換表與類別 Tag（家人一眼就懂的超白話版）
WEEKDAY_THEMES: dict[int, dict[str, Any]] = {
    0: {
        "tag": "📈 週一｜定期定額學ETF",
        "category": "定期定額學ETF",
        "focus": "用最白話講懂市值型／高股息 ETF 差異、內扣管理費、定期定額與長期複利紀律，不堆疊艱深術語。",
        "rss_keywords": ["ETF", "指數", "定期定額", "市值型", "高股息", "內扣", "費用率", "複利", "配息", "index fund", "etf", "dividend", "expense ratio"],
        "gnews_query": "ETF+OR+定期定額+OR+高股息+OR+內扣費用+when:5d",
        "default_scene": "an adorable chubby smiling golden piggy bank and a glowing gold coin sprite watering a tiny sprouting money tree beside a pastel wooden desk and steaming coffee cup",
    },
    1: {
        "tag": "⚖️ 週二｜錢怎麼分開放才穩",
        "category": "錢怎麼分開放才穩",
        "focus": "用雞蛋不放同個籃子的白話概念講股債平衡、家庭緊急預備金、定期檢視比例與抗通膨，讓資產遇震盪也睡得著覺。",
        "rss_keywords": ["資產配置", "股債", "債券", "公債", "緊急預備金", "再平衡", "避險", "分散風險", "通膨", "asset allocation", "bond", "rebalance", "emergency fund", "diversify"],
        "gnews_query": "資產配置+OR+股債平衡+OR+緊急預備金+OR+債券避險+when:7d",
        "default_scene": "a cute smiling golden piggy bank carefully balancing pastel golden coins and cozy shield blocks on a miniature wooden balance scale beside a little notebook and warm tea",
    },
    2: {
        "tag": "🏡 週三｜退休金怎麼領最穩",
        "category": "退休金怎麼領最穩",
        "focus": "勞保／勞退自提 6%、退休每年怎麼提領才花不完（4% 法則白話版）、退休免稅門檻與長輩穩健收息規劃。",
        "rss_keywords": ["退休", "勞退", "勞保", "自提", "現金流", "提領率", "4%", "長照", "安養", "retirement", "401(k)", "pension", "social security", "withdrawal"],
        "gnews_query": "勞退自提+OR+退休金+OR+勞保年金+when:7d",
        "default_scene": "a cheerful smiling golden piggy bank relaxing in a cozy sunlit porch rocking chair with a glowing gold coin sprite, a warm teacup, and a soft pastel knitted blanket",
    },
    3: {
        "tag": "🧠 週四｜理財心態不衝動",
        "category": "理財心態不衝動",
        "focus": "克服追高殺低、怕賠錢亂賣、看別人賺錢就心癢跟風的心理陷阱，建立不盯盤也能安心累積的好習慣。",
        "rss_keywords": ["心理", "行為財務", "紀律", "追高殺低", "恐慌", "貪婪", "賭博", "心態", "長期", "behavior", "psychology", "gambling", "bias", "discipline", "patience", "panic"],
        "gnews_query": "行為財務+OR+投資心態+OR+追高殺低+OR+定期定額紀律+when:7d",
        "default_scene": "a calm smiling golden piggy bank wearing cute round glasses reading a cozy picture book beside a glowing little lightbulb, a peaceful potted plant, and a warm coffee mug",
    },
    4: {
        "tag": "🛡️ 週五｜省錢節稅與防詐",
        "category": "省錢節稅與防詐",
        "focus": "報稅節稅技巧、保單與信用卡健檢、記帳省錢小撇步，以及台灣最新假名師／投資群組詐騙手法拆解。",
        "rss_keywords": ["防詐", "詐騙", "報稅", "節稅", "免稅", "信用卡", "保單", "省錢", "記帳", "紓困", "scam", "fraud", "tax", "budget", "saving", "credit card", "insurance"],
        "gnews_query": "投資詐騙+OR+節稅+OR+報稅+OR+信用卡健檢+when:7d",
        "default_scene": "a cute brave smiling golden piggy bank holding a soft pastel mint shield and a magnifying glass guarding a cozy piggy jar and notebook on a bright sunny table",
    },
    5: {
        "tag": "🌏 週末｜物價利率看荷包",
        "category": "物價利率看荷包",
        "focus": "把央行升降息、物價漲跌、日圓／台幣匯率新聞，翻成一般台灣家庭聽得懂的白話，說明對定存利息、房貸月付與出國換錢的真實影響。",
        "rss_keywords": ["升息", "降息", "央行", "通膨", "CPI", "匯率", "日圓", "日元", "房貸", "利率", "Fed", "聯準會", "inflation", "interest rate", "central bank", "mortgage", "economy"],
        "gnews_query": "央行升息+OR+通膨+OR+日圓匯率+OR+房貸利率+when:5d",
        "default_scene": "an adorable smiling golden piggy bank and a glowing gold coin sprite looking through a cute pastel magnifying glass at a miniature storybook globe beside a warm coffee cup",
    },
    6: {
        "tag": "📘 週末｜變有錢的小習慣",
        "category": "變有錢的小習慣",
        "focus": "把巴菲特、蒙格等經典理財智慧或長期歷史統計，轉化成台灣家庭與長輩每天都做得到的簡單好習慣。",
        "rss_keywords": ["巴菲特", "蒙格", "長期投資", "複利", "財商", "理財習慣", "價值", "時間", "指數", "buffett", "munger", "bogle", "compounding", "wealth", "long-term", "history"],
        "gnews_query": "複利+OR+巴菲特+OR+長期投資+OR+理財習慣+when:7d",
        "default_scene": "a gentle smiling golden piggy bank sitting beside a stack of pastel hardcover storybooks, a glowing gold coin sprite, a warm latte mug, and blooming morning flowers",
    },
}

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, application/json, text/xml, */*",
}


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def normalize_taiwan_finance_zh(text: str) -> str:
    """程式碼層強制執行台灣財經慣用語自動糾偏表。"""
    out = text
    for src, dst in TAIWAN_FINANCE_REPLACEMENTS:
        out = out.replace(src, dst)
    return out


def clean_html_text(raw: str, max_chars: int = 1000) -> str:
    if not raw:
        return ""
    s = html.unescape(raw)
    s = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_chars]


def is_blacklisted(title: str, summary: str) -> bool:
    combined = f"{title} {summary}".lower()
    return any(kw.lower() in combined for kw in BLACKLIST_KEYWORDS)


def parse_pub_datetime(raw_pub: str) -> datetime | None:
    if not raw_pub:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw_pub)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        clean = raw_pub.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_recent(pub_dt: datetime | None, max_age_days: int = 14) -> bool:
    if pub_dt is None:
        return True
    now_utc = datetime.now(timezone.utc)
    return (now_utc - pub_dt) <= timedelta(days=max_age_days)


def load_history() -> dict[str, Any]:
    if not HISTORY_PATH.exists():
        return {"entries": []}
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except Exception:
        pass
    return {"entries": []}


def save_history(history: dict[str, Any]) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_pdca_overrides() -> dict[str, Any]:
    if not PDCA_OVERRIDES_PATH.exists():
        return {}
    try:
        data = json.loads(PDCA_OVERRIDES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_recent_topics_text(history: dict[str, Any], limit: int = 30) -> str:
    entries = history.get("entries", [])[-limit:]
    if not entries:
        return "（尚無歷史紀錄）"
    return "\n".join(f"- {e.get('date', '')} [{e.get('category', '')}] {e.get('title', '')}" for e in entries)


def sanitize_xml_bytes(raw_bytes: bytes) -> bytes:
    """清理部分台灣部落格／媒體 RSS 中的非法控制字元與未跳脫 &，大幅提升解析成功率。"""
    text = raw_bytes.decode("utf-8", errors="ignore")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", text)
    return text.encode("utf-8")


def parse_rss_items(raw_bytes: bytes, source_name: str, region: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        root = ET.fromstring(sanitize_xml_bytes(raw_bytes))

    for item in root.findall(".//item")[:12]:
        title = clean_html_text(item.findtext("title") or "", max_chars=200)
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = item.findtext("description") or ""
        for child in item:
            if child.tag.endswith("encoded") and child.text and len(child.text) > len(desc):
                desc = child.text
        summary = clean_html_text(desc, max_chars=1000)
        pub_dt = parse_pub_datetime(pub_raw)
        if title and link and is_recent(pub_dt, max_age_days=14):
            items.append(
                {
                    "source": source_name,
                    "region": region,
                    "title": title,
                    "url": link,
                    "pubdate": pub_dt.strftime("%Y-%m-%d") if pub_dt else "",
                    "summary": summary,
                }
            )
    if items:
        return items

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns)[:12]:
        title = clean_html_text(entry.findtext("atom:title", default="", namespaces=ns) or "", max_chars=200)
        link_el = entry.find("atom:link[@rel='alternate']", ns) or entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        pub_raw = (
            entry.findtext("atom:published", default="", namespaces=ns)
            or entry.findtext("atom:updated", default="", namespaces=ns)
            or ""
        ).strip()
        desc = (
            entry.findtext("atom:content", default="", namespaces=ns)
            or entry.findtext("atom:summary", default="", namespaces=ns)
            or ""
        )
        summary = clean_html_text(desc, max_chars=1000)
        pub_dt = parse_pub_datetime(pub_raw)
        if title and link and is_recent(pub_dt, max_age_days=14):
            items.append(
                {
                    "source": source_name,
                    "region": region,
                    "title": title,
                    "url": link,
                    "pubdate": pub_dt.strftime("%Y-%m-%d") if pub_dt else "",
                    "summary": summary,
                }
            )
    return items


def fetch_cnyes_articles() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for source_name, url in CNYES_API_SOURCES:
        try:
            resp = requests.get(url, headers=HTTP_HEADERS, timeout=12)
            if not resp.ok:
                continue
            rows = resp.json().get("items", {}).get("data", [])
            for r in rows:
                title = clean_html_text(str(r.get("title") or ""), max_chars=200)
                body = str(r.get("content") or r.get("summary") or "")
                summary = clean_html_text(body, max_chars=1000)
                news_id = r.get("newsId")
                pub_ts = r.get("publishAt")
                pub_dt = datetime.fromtimestamp(pub_ts, tz=timezone.utc) if pub_ts else None
                if title and news_id and is_recent(pub_dt, max_age_days=14):
                    out.append(
                        {
                            "source": source_name,
                            "region": "tw",
                            "title": title,
                            "url": f"https://news.cnyes.com/news/id/{news_id}",
                            "pubdate": pub_dt.strftime("%Y-%m-%d") if pub_dt else "",
                            "summary": summary,
                        }
                    )
        except Exception as exc:
            print(f"⚠️ 抓取 {source_name} 略過：{exc}", file=sys.stderr)
    return out


def fetch_official_market_context() -> dict[str, Any]:
    """免 Key 抓取台灣證交所 OpenAPI 與美聯儲 FRED 公開總經數據（作真實數據背景佐證，失敗優雅降級）。"""
    context: dict[str, Any] = {}

    # 1. 台灣證交所 TWSE OpenAPI：全體上市公司估值與殖利率整體中位數（不報個股明牌）
    try:
        r = requests.get(
            "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL",
            headers=HTTP_HEADERS,
            timeout=10,
        )
        if r.ok:
            rows = r.json()
            if isinstance(rows, list) and rows:
                yields: list[float] = []
                pes: list[float] = []
                data_date = str(rows[0].get("Date") or "")
                for row in rows:
                    try:
                        y = float(row.get("DividendYield") or 0)
                        if 0 < y < 20:
                            yields.append(y)
                    except Exception:
                        pass
                    try:
                        pe = float(row.get("PEratio") or 0)
                        if 1 < pe < 100:
                            pes.append(pe)
                    except Exception:
                        pass
                if yields:
                    context["twse_market_overview"] = {
                        "source": "台灣證交所 OpenAPI (BWIBBU_ALL)",
                        "roc_date": data_date,
                        "sample_count": len(yields),
                        "median_dividend_yield_pct": round(statistics.median(yields), 2),
                        "median_pe_ratio": round(statistics.median(pes), 2) if pes else None,
                    }
    except Exception as exc:
        print(f"ℹ️ TWSE OpenAPI 佐證略過：{exc}", file=sys.stderr)

    # 2. FRED 公開 CSV（短超時 6 秒，避免本機偶發延遲阻塞）
    fred_series = [
        ("us_fed_funds_rate_pct", "FEDFUNDS", "美國聯邦基準利率(%)"),
        ("us_10y_treasury_yield_pct", "DGS10", "美國10年期公債殖利率(%)"),
    ]
    for key, sid, label in fred_series:
        try:
            r = requests.get(
                f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}",
                headers=HTTP_HEADERS,
                timeout=6,
            )
            if r.ok:
                lines = [
                    ln.strip()
                    for ln in r.text.splitlines()
                    if ln.strip() and "," in ln and not ln.endswith(",.")
                ]
                if len(lines) >= 2:
                    dt_s, val_s = lines[-1].split(",", 1)
                    context[key] = {"label": label, "date": dt_s, "value": val_s}
        except Exception:
            pass

    return context


def fetch_finance_candidates(
    theme: dict[str, Any],
    *,
    exclude_urls: set[str],
    pdca_extra_keywords: list[str],
    max_results: int = 3,
) -> list[dict[str, Any]]:
    """抓取台灣與國際理財科普文章，過濾黑名單與近 30 天已用網址，依當日主題與數據豐富度精選 Top N。"""
    raw_pool: list[dict[str, Any]] = []
    raw_pool.extend(fetch_cnyes_articles())

    feeds = list(FINANCE_RSS_FEEDS)
    gnews_q = str(theme.get("gnews_query") or "").strip()
    if gnews_q:
        feeds.append(
            (
                "Google News 台灣理財",
                f"https://news.google.com/rss/search?q={gnews_q}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
                "tw",
            )
        )

    for name, url, region in feeds:
        try:
            resp = requests.get(url, headers=HTTP_HEADERS, timeout=12)
            if not resp.ok:
                continue
            parsed = parse_rss_items(resp.content, name, region)
            raw_pool.extend(parsed)
        except Exception as exc:
            print(f"⚠️ 抓取 RSS {name} 略過：{exc}", file=sys.stderr)

    # 去重、黑名單過濾與評分
    theme_kws = [str(k).lower() for k in (theme.get("rss_keywords") or [])]
    extra_kws = [str(k).lower() for k in pdca_extra_keywords]
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    scored: list[tuple[float, dict[str, Any]]] = []

    for art in raw_pool:
        url = art["url"]
        title = art["title"]
        summary = art["summary"]
        if url in exclude_urls or url in seen_urls or title in seen_titles:
            continue
        if is_blacklisted(title, summary):
            continue
        seen_urls.add(url)
        seen_titles.add(title)

        blob = f"{title} {summary}".lower()
        score = 0.0
        # 1. 台灣在地科普優先加分
        if art["region"] == "tw":
            score += 3.0
        if art["source"] in {"鉅亨網 基金與ETF", "市場先生 Mr.Market", "綠角財經筆記"}:
            score += 3.5
        if art["source"] == "Google News 台灣理財":
            # Google News 摘要僅有標題，降權作為備援或輔助佐證
            score -= 2.5

        # 2. 當日星期主題關鍵字命中
        for kw in theme_kws:
            if kw in blob:
                score += 4.0 if kw in title.lower() else 2.0
        for kw in extra_kws:
            if kw in blob:
                score += 1.5

        # 3. 數據豐富度加分（含百分比、金額、倍數或年份數字）
        num_hits = len(re.findall(r"\d+(?:\.\d+)?\s*(?:%|％|萬|億|年|倍|基點)", f"{title} {summary}"))
        score += min(num_hits, 4) * 1.5

        # 4. 摘要完整度（越接近 1000 字元越有細節可深挖）
        if len(summary) >= 260:
            score += 3.0
        elif len(summary) >= 120:
            score += 1.5
        elif len(summary) < 40:
            score -= 2.0

        scored.append((score, art))

    scored.sort(key=lambda x: x[0], reverse=True)
    selected: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}
    for score, art in scored:
        src = art["source"]
        if source_counts.get(src, 0) >= 2:
            continue
        art_copy = dict(art)
        art_copy["match_score"] = round(score, 1)
        selected.append(art_copy)
        source_counts[src] = source_counts.get(src, 0) + 1
        if len(selected) >= max_results:
            break
    return selected


def call_cloudflare_free_llm(
    system_instruction: str,
    user_prompt: str,
    max_tokens: int = 1600,
    model: str = CF_TEXT_MODEL,
) -> str:
    account_id = os.getenv("CF_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CF_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise RuntimeError("未設定 CF_ACCOUNT_ID / CF_API_TOKEN。")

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


def call_groq_free_llm(system_instruction: str, user_prompt: str, max_tokens: int = 2400) -> str:
    """使用 Groq 免費層（0 元免綁卡，消耗 0 Cloudflare Neurons）優先撰寫理財文案與 JSON。"""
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
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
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


def call_free_text_llm(client: Any, system_instruction: str, user_prompt: str, max_tokens: int = 1600) -> str:
    """預設優先免費 Groq（把 Cloudflare 10,000 Neurons 專留給 Flux 插畫）→ 自動切換 Cloudflare → 最後回退 Gemini。"""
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


def _parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            return json.loads(m.group(0))
        raise


def enforce_line_format_b(raw_text: str, date_label: str) -> str:
    """強制校驗並修正 LINE 版型 B：去 Markdown、去日期星期括號、確保頂部免責聲明與底部落款。"""
    cleaned = normalize_taiwan_finance_zh(raw_text.strip())
    cleaned = re.sub(r"[*#`]", "", cleaned)
    # 去掉日期後誤加的星期括號，例如 2026年12月19日（週六） -> 2026年12月19日
    cleaned = re.sub(r"(今天是\s*\d{4}年\d{1,2}月\d{1,2}日)\s*[（(][^）)\n]{1,6}[）)]", r"\1", cleaned)

    # 擷取三大主段（支援有無換行皆精準切分，絕不重複）
    m_find = re.search(r"🔍\s*新發現[：:]\s*(.+?)(?=(?:\n|\s)*💡|\Z)", cleaned, flags=re.DOTALL)
    m_why = re.search(r"💡\s*為什麼[：:]\s*(.+?)(?=(?:\n|\s)*✅|\Z)", cleaned, flags=re.DOTALL)
    m_do = re.search(r"✅\s*這樣做[：:]\s*(.+?)(?=(?:\n|\s)*💛|\Z)", cleaned, flags=re.DOTALL)

    if m_find and m_why and m_do:
        p_find = re.sub(r"\s+", " ", m_find.group(1)).strip()
        p_why = re.sub(r"\s+", " ", m_why.group(1)).strip()
        p_do = re.sub(r"\s+", " ", m_do.group(1)).strip()
        return (
            f"{DISCLAIMER_LINE}\n\n"
            f"早安！這裡是 {BRAND_NAME} ☀️\n"
            f"今天是 {date_label}\n\n"
            f"🔍 新發現：{p_find}\n"
            f"💡 為什麼：{p_why}\n"
            f"✅ 這樣做：{p_do}\n\n"
            f"{FOOTER_LINE}"
        )

    if not cleaned.startswith("⚠️"):
        cleaned = f"{DISCLAIMER_LINE}\n\n{cleaned}"
    if FOOTER_LINE not in cleaned:
        cleaned = f"{cleaned}\n\n{FOOTER_LINE}"
    return cleaned


def build_refs_context(articles: list[dict[str, Any]], market_ctx: dict[str, Any]) -> str:
    blocks: list[str] = []
    for idx, art in enumerate(articles, start=1):
        role = "【主選核心素材（請鎖定此篇深挖，絕不與其他篇混拼）】" if idx == 1 else f"【次要佐證參考 {idx}】"
        blocks.append(
            f"{role}\n"
            f"來源：{art.get('source', '')}（{art.get('pubdate', '')}）\n"
            f"標題：{art.get('title', '')}\n"
            f"摘要：{art.get('summary', '')}\n"
            f"網址：{art.get('url', '')}"
        )
    if market_ctx:
        blocks.append(f"【官方公開總經／市場佐證數據（真實數據，可擇要引用）】\n{json.dumps(market_ctx, ensure_ascii=False)}")
    return "\n\n".join(blocks)


def generate_daily_finance_article(
    client: Any,
    now_tw: datetime,
    theme: dict[str, Any],
    recent_topics: str,
    articles: list[dict[str, Any]],
    market_ctx: dict[str, Any],
) -> tuple[str, str]:
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8") if PROMPT_PATH.exists() else ""
    overrides = load_pdca_overrides()
    extra_rules = overrides.get("extra_writing_rules") or []
    avoid_phrases = overrides.get("avoid_phrases") or []
    priority_topics = overrides.get("priority_topics_from_comments") or []

    pdca_note = ""
    if extra_rules:
        pdca_note += "\n【每週 PDCA 寫作規則】：\n" + "\n".join(f"- {r}" for r in extra_rules[:5])
    if priority_topics:
        pdca_note += "\n【近期觀眾許願點菜方向（若與今日素材相關優先融入）】：\n" + "\n".join(f"- {t}" for t in priority_topics[:4])
    if avoid_phrases:
        pdca_note += "\n【嚴格禁用詞】：" + "、".join(str(p) for p in avoid_phrases[:12])

    date_label = f"{now_tw.year}年{now_tw.month}月{now_tw.day}日"
    refs_context = build_refs_context(articles, market_ctx)

    user_prompt = f"""今天日期：{date_label}（{WEEKDAY_NAMES[now_tw.weekday()]}）
今日輪換主題：{theme['tag']}
主題焦點：{theme['focus']}{pdca_note}

近期 30 天已用過主題（請避免撞題）：
{recent_topics}

今日真實財經參考資料（請務必鎖定【主選核心素材】單題深挖，絕不把多篇混拼成空泛口號；若資料談的是全球央行或利率，請務必轉譯成對一般台灣家庭荷包、定存、房貸或換匯的影響）：
{refs_context[:4200]}

請嚴格只輸出一個純 JSON 物件（不要加 ```json 或任何解釋文字，禁止 Markdown 星號或井號）：
{{
  "title": "10～14 字以內、帶荷包痛點／具體數字／反差問句的台灣白話標題（嚴禁新聞腔如『全球股市溫和』『退休金新選擇』，不可報個股明牌；例：『100萬放定存，一年竟變薄這麼多？』）",
  "finding": "60～80 字，鎖定今天【主選核心素材】寫出具體數字或反常識亮點，像台灣人聊天一樣自然（不要重複寫『🔍 新發現：』前綴）",
  "why": "45～65 字，用生活化比喻白話講清楚背後的財務邏輯或風險原因（不要重複寫『💡 為什麼：』前綴）",
  "action": "55～75 字，給出 1～2 個一般台灣家庭與長輩做得到、可量化的檢查步驟或小行動（寫明比例、金額或頻率；嚴禁建議買賣個股、冷門海外公債或高槓桿商品；不要重複寫『✅ 這樣做：』前綴）"
}}
"""
    raw = call_free_text_llm(client, system_prompt, user_prompt, max_tokens=1400)
    data = _parse_json_object(raw)
    title = normalize_taiwan_finance_zh(str(data.get("title") or (articles[0]["title"] if articles else theme["category"])).strip())
    title = fit_complete_text(
        title,
        target_max=15,
        hard_max=24,
        kind_label="主標題",
        strip_brackets=True,
    )

    finding = re.sub(r"^(?:🔍\s*)?新發現[：:]\s*", "", str(data.get("finding") or "").strip())
    why = re.sub(r"^(?:💡\s*)?為什麼[：:]\s*", "", str(data.get("why") or "").strip())
    action = re.sub(r"^(?:✅\s*)?這樣做[：:]\s*", "", str(data.get("action") or "").strip())
    if finding and why and action:
        finding = normalize_taiwan_finance_zh(re.sub(r"[*#`\n]+", " ", finding).strip())
        why = normalize_taiwan_finance_zh(re.sub(r"[*#`\n]+", " ", why).strip())
        action = normalize_taiwan_finance_zh(re.sub(r"[*#`\n]+", " ", action).strip())
        line_text = (
            f"{DISCLAIMER_LINE}\n\n"
            f"早安！這裡是 {BRAND_NAME} ☀️\n"
            f"今天是 {date_label}\n\n"
            f"🔍 新發現：{finding}\n"
            f"💡 為什麼：{why}\n"
            f"✅ 這樣做：{action}\n\n"
            f"{FOOTER_LINE}"
        )
    else:
        line_text = enforce_line_format_b(str(data.get("line_text") or ""), date_label)
    return line_text, title


def generate_obsidian_deep_dive(
    client: Any,
    article_text: str,
    theme: dict[str, Any],
    articles: list[dict[str, Any]],
    market_ctx: dict[str, Any],
) -> str:
    refs_context = build_refs_context(articles, market_ctx)
    prompt = f"""你是台灣家庭穩健理財科普主編，請根據以下今日 LINE 早安報與原始資料，撰寫給 Obsidian 深度歸檔用的 **320～420 字台灣繁體中文深讀版**。

硬規範：
- 嚴格只使用 100% 道地台灣繁體財經與日常用語（通膨、本益比、殖利率、公債、合約、理財商品、退休金、薪資、品質、透過、資訊、帳戶、資金水位；絕不可出現合同、養老金、工資、理財產品等大陸用詞）。
- 嚴禁報個股明牌、喊進喊出或鼓勵高槓桿投機，絕不編造參考資料裡沒有的數字。
- 基本財經算術務必正確：升息代表利率變高（定存利息變多、房貸月付變重）；台灣與美國慣稱「1 碼 = 0.25%」、「半碼 = 0.125%」（例如 2% 升息 1 碼是 2.25%，絕不可算錯）。
- 嚴格依照以下 3 個小節輸出（總字數控制在 320～420 字）：

### 📖 數據背景與趨勢觀察
（110～140 字：交代這則財經趨勢或研究的來源機構、具體數據、歷史回測或官方指標背景）

### 🔬 理財原理白話解說
（100～140 字：用一般台灣家庭一聽就懂的生活比喻，白話拆解背後的金融邏輯、利率／通膨傳導機制或心理陷阱）

### 🛡️ 風險控管與防坑提醒
（110～140 字：點出一般上班族與長輩最容易踩的誤區、防詐或風控檢核步驟，提醒依自身風險承受度分批規劃）

今日主題：{theme['tag']}
今日 LINE 早安報（請鎖定同一篇核心主題延伸深挖）：
{article_text}

原始資料參考：
{refs_context[:3500]}
"""
    try:
        raw = call_free_text_llm(client, "", prompt, max_tokens=1400)
        return normalize_taiwan_finance_zh(raw.strip())
    except Exception as exc:
        print(f"⚠️ Obsidian 深讀版生成略過：{exc}", file=sys.stderr)
        return ""


def extract_card_metadata(
    client: Any,
    article_text: str,
    theme: dict[str, Any],
    fallback_title: str,
) -> dict[str, Any]:
    """提煉 3:4 可愛風大字圖卡標題、3 條順口台灣白話短句（發現→原因→做法）、底部行動條與無字繪本英文場景。"""
    prompt = f"""請根據以下「fu日常 · 每日理財報」文案，產出「3:4 可愛風大字圖卡」所需的 JSON（只輸出純 JSON 物件，不要加 ```json 或額外文字）：
{{
  "title": "10～14 字以內帶數字／痛點／反差問句的台灣繁中主標題（嚴禁平淡新聞標題，必須緊扣今天主題，不報個股明牌）",
  "bullets": [
    "11～16 字以內自然台灣白話短句（寫關鍵發現，用【】框出 1 個 2～5 字關鍵詞，前面不要寫『第1條』）",
    "11～16 字以內自然台灣白話短句（寫背後原因，用【】框出 1 個 2～5 字關鍵詞，前面不要寫『第2條』）",
    "11～16 字以內自然台灣白話短句（寫一般台灣家庭做得到的小行動，用【】框出 1 個 2～5 字關鍵詞，前面不要寫『第3條』）"
  ],
  "action_tip": "11～16 字以內、緊扣今日主題的一句具體小行動（一行顯示最美觀，嚴禁加【】括號，不可照抄其他主題）",
  "scene_prompt": "One cheerful English sentence describing a cute, warm Japanese picture-book illustration matching today's finance topic, featuring an adorable chubby smiling golden piggy bank or glowing little gold coin sprite with cozy daily props (like a piggy jar, small ledger notebook, coffee mug, or magnifying glass). Strictly NO text, NO numbers, NO currency symbols."
}}

【極重要：字數與順口度硬規範（務必遵守）】
- 每條 bullet 絕對不可超過 18 字！絕不可把整段 LINE 文案直接貼進來！
- ❌ 嚴禁機翻名詞堆疊：「通膨研究【利率影響】」、「債券配置【防禦效果】」
- ✅ 正確示範（12～17 字、有動詞、順口）：「物價年漲 3%，定存其實正【悄悄縮水】」、「日美利差縮小，【日圓貶勢】可能放緩」、「旅日換匯改採【分批換】不重押單日」

今日理財報內容：
{article_text[:2000]}
"""
    try:
        raw = call_free_text_llm(client, "", prompt, max_tokens=900)
        data = _parse_json_object(raw)
        bullets = [
            clean_bullet_prefix(normalize_taiwan_finance_zh(str(b).strip()))
            for b in data.get("bullets", [])
            if str(b).strip()
        ][:3]
        raw_tip = fit_complete_text(
            normalize_taiwan_finance_zh(str(data.get("action_tip") or "").strip()),
            target_max=18,
            hard_max=28,
            kind_label="今日小行動",
            strip_brackets=True,
        )
        raw_title = fit_complete_text(
            normalize_taiwan_finance_zh(str(data.get("title") or fallback_title).strip()),
            target_max=15,
            hard_max=24,
            kind_label="主標題",
            strip_brackets=True,
        )
        return {
            "title": raw_title or fit_complete_text(normalize_taiwan_finance_zh(fallback_title), target_max=15, hard_max=24),
            "bullets": bullets
            or [
                "先看懂市場數據，幫荷包【避開盲點】",
                "做好股債與預備金，【震盪也能安心】",
                "每月固定紀律檢視，【穩穩累積複利】",
            ],
            "action_tip": raw_tip or "今晚花五分鐘檢視緊急預備金是否足夠半年",
            "scene_prompt": str(data.get("scene_prompt") or theme["default_scene"]).strip(),
        }
    except Exception as exc:
        print(f"⚠️ 提煉圖卡摘要失敗，改用預設欄位：{exc}", file=sys.stderr)
        return {
            "title": fit_complete_text(normalize_taiwan_finance_zh(fallback_title), target_max=15, hard_max=24),
            "bullets": [
                "先看懂市場數據，幫荷包【避開盲點】",
                "做好股債與預備金，【震盪也能安心】",
                "每月固定紀律檢視，【穩穩累積複利】",
            ],
            "action_tip": "今晚花五分鐘檢視緊急預備金是否足夠半年",
            "scene_prompt": theme["default_scene"],
        }


def _strip_shorts_greeting(speech: str) -> str:
    s = (speech or "").strip()
    for _ in range(3):
        prev = s
        for pat in (
            r"^(?:哈囉|嗨|早安|大家好|各位家人|各位朋友)[！!，,、。\s]*",
            r"^(?:這裡是|歡迎來到|歡迎收看)[^！？。，,]{0,18}[！!，,、。\s]*",
            r"^(?:福日常|fu日常|每日理財報)[·・\s]*[^！？。，,]{0,10}[！!，,、。\s]*",
        ):
            s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()
        if s == prev:
            break
    return s or speech.strip()


def generate_daily_finance_bundle(
    client: Any,
    now_tw: datetime,
    theme: dict[str, Any],
    recent_topics: str,
    articles: list[dict[str, Any]],
    market_ctx: dict[str, Any],
) -> tuple[str, str, str, dict[str, Any], dict[str, Any]]:
    """單次 LLM 整包生成（節省 75% Cloudflare Neurons）：
    一次回傳 LINE 版型 B 早安報、Obsidian 深讀版、3:4 圖卡摘要與 v2 高完播 Shorts 4 幕腳本。
    """
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8") if PROMPT_PATH.exists() else ""
    overrides = load_pdca_overrides()
    extra_rules = overrides.get("extra_writing_rules") or []
    avoid_phrases = overrides.get("avoid_phrases") or []
    priority_topics = overrides.get("priority_topics_from_comments") or []
    hook_styles = overrides.get("preferred_hook_styles") or []
    char_cfg = overrides.get("shorts_target_chars") or {}
    min_chars = max(85, min(115, int(char_cfg.get("min", 95))))
    max_chars = max(min_chars + 15, min(135, int(char_cfg.get("max", 120))))

    pdca_note = ""
    if extra_rules:
        pdca_note += "\n【每週 PDCA 寫作規則】：\n" + "\n".join(f"- {r}" for r in extra_rules[:5])
    if hook_styles:
        pdca_note += "\n【Shorts 開頭與互動規則】：\n" + "\n".join(f"- {h}" for h in hook_styles[:3])
    if priority_topics:
        pdca_note += "\n【觀眾點菜方向】：\n" + "\n".join(f"- {t}" for t in priority_topics[:3])
    if avoid_phrases:
        pdca_note += "\n【嚴格禁用詞】：" + "、".join(str(p) for p in avoid_phrases[:14])

    date_label = f"{now_tw.year}年{now_tw.month}月{now_tw.day}日"
    refs_context = build_refs_context(articles, market_ctx)

    user_prompt = f"""今天日期：{date_label}（{WEEKDAY_NAMES[now_tw.weekday()]}）
今日輪換主題：{theme['tag']}
主題焦點：{theme['focus']}{pdca_note}

近期 30 天已用過主題（避開撞題）：
{recent_topics[:800]}

今日真實財經參考資料（務必鎖定【主選核心素材】單題深挖，絕不報個股明牌、不碰高槓桿，100% 道地台灣財經白話；升息＝定存利息變多且房貸月付變重，1 碼＝0.25%、半碼＝0.125%）：
{refs_context[:3600]}

請嚴格只回傳一個純 JSON 物件（不要加 ```json 或額外文字，禁止 Markdown 星號或井號），一次產出全部欄位：
{{
  "title": "嚴格 9～14 字以內、必須緊扣今日【主選核心素材】真實主題的台灣白話標題（帶荷包痛點／具體數字／反差問句；嚴禁照抄系統規則裡的示範標題如『100萬定存』，也禁新聞腔如『溫和環境』『投資新選擇』）",
  "finding": "60～80 字，鎖定主選素材寫出具體數字或反常識亮點（不要寫『🔍 新發現：』前綴）",
  "why": "45～65 字，用生活比喻白話講清楚背後財務邏輯（不要寫『💡 為什麼：』前綴）",
  "action": "55～75 字，給出 1～2 個台灣家庭與長輩做得到、可量化的檢查步驟或小行動（緊扣今日主題，不要寫『✅ 這樣做：』前綴）",
  "deep_dive_background": "100～135 字，交代來源機構、具體數據、回測或官方指標背景",
  "deep_dive_mechanism": "100～135 字，用台灣家庭秒懂的生活比喻拆解金融邏輯或心理陷阱",
  "deep_dive_safety": "105～140 字，點出常見誤區、防詐或風控檢核步驟",
  "bullets": [
    "11～16 字以內台灣白話短句（關鍵發現，用【】框 1 個 2～5 字關鍵詞，禁寫『第1條』）",
    "11～16 字以內台灣白話短句（背後原因，用【】框 1 個 2～5 字關鍵詞，禁寫『第2條』）",
    "11～16 字以內台灣白話短句（具體小行動，用【】框 1 個 2～5 字關鍵詞，禁寫『第3條』）"
  ],
  "action_tip": "10～16 字以內緊扣今日主題的一句具體小行動（嚴禁加【】括號）",
  "scene_prompt": "One cheerful English sentence describing a cute warm Japanese picture-book illustration matching today's finance topic, featuring a chubby smiling golden piggy bank or glowing gold coin sprite with cozy daily props. Strictly NO text, NO numbers, NO currency symbols.",
  "shorts_hook_badge": "4～8 字頂部衝擊標籤（帶 1 個 emoji 與數字／痛點，例：⚡ 4% 提領紅線）",
  "shorts_poll_cta": "12～18 字二選一留言投票條（例：💬 留言打 1 定存｜打 2 ETF）",
  "shorts_beats": [
    {{"subtitle": "10～15字痛點鉤子大字幕", "speech": "20～28字自然口語開場：直接拋痛點數字或荷包問句，嚴禁說早安、品牌名，也嚴禁寫出『第1幕』『第0.1秒』等標籤"}},
    {{"subtitle": "10～15字數據亮點大字幕", "speech": "24～32字自然口語：揭露真實數據細節或常見盲點（不重複上段數字，禁寫段號標籤）"}},
    {{"subtitle": "10～15字白話比喻大字幕", "speech": "24～32字自然口語：用一句台灣人秒懂的生活比喻講清原理（禁寫段號標籤）"}},
    {{"subtitle": "10～15字行動與投票大字幕", "speech": "24～32字自然口語：給出1個具體小行動＋1秒二選一數字投票（留言打1或2，禁寫段號標籤）"}}
  ]
}}

提醒：shorts_beats 4 段 speech 合計嚴格控制在 {min_chars}～{max_chars} 字（約 18～23 秒），且絕不跨段重複數字。
"""
    raw = call_free_text_llm(client, system_prompt, user_prompt, max_tokens=2100)
    data = _parse_json_object(raw)

    finding = re.sub(r"^(?:🔍\s*)?新發現[：:]\s*", "", str(data.get("finding") or "").strip())
    why = re.sub(r"^(?:💡\s*)?為什麼[：:]\s*", "", str(data.get("why") or "").strip())
    action = re.sub(r"^(?:✅\s*)?這樣做[：:]\s*", "", str(data.get("action") or "").strip())
    if not (finding and why and action):
        raise ValueError("單次整包 JSON 缺少 finding/why/action")

    finding = normalize_taiwan_finance_zh(re.sub(r"[*#`\n]+", " ", finding).strip())
    why = normalize_taiwan_finance_zh(re.sub(r"[*#`\n]+", " ", why).strip())
    action = normalize_taiwan_finance_zh(re.sub(r"[*#`\n]+", " ", action).strip())
    article_text = (
        f"{DISCLAIMER_LINE}\n\n"
        f"早安！這裡是 {BRAND_NAME} ☀️\n"
        f"今天是 {date_label}\n\n"
        f"🔍 新發現：{finding}\n"
        f"💡 為什麼：{why}\n"
        f"✅ 這樣做：{action}\n\n"
        f"{FOOTER_LINE}"
    )

    bg = normalize_taiwan_finance_zh(str(data.get("deep_dive_background") or "").strip())
    mech = normalize_taiwan_finance_zh(str(data.get("deep_dive_mechanism") or "").strip())
    safe = normalize_taiwan_finance_zh(str(data.get("deep_dive_safety") or "").strip())
    deep_parts = []
    if bg:
        deep_parts.append(f"### 📖 數據背景與趨勢觀察\n{bg}")
    if mech:
        deep_parts.append(f"### 🔬 理財原理白話解說\n{mech}")
    if safe:
        deep_parts.append(f"### 🛡️ 風險控管與防坑提醒\n{safe}")
    deep_dive_text = "\n\n".join(deep_parts)

    fallback_t = articles[0]["title"] if articles else theme["category"]
    title = fit_complete_text(
        normalize_taiwan_finance_zh(str(data.get("title") or fallback_t).strip()),
        target_max=15,
        hard_max=24,
        kind_label="主標題",
        strip_brackets=True,
    ) or theme["category"]

    bullets = [
        clean_bullet_prefix(normalize_taiwan_finance_zh(str(b).strip()))
        for b in (data.get("bullets") or [])
        if str(b).strip()
    ][:3]
    if len(bullets) < 3:
        bullets = [
            "先看懂市場數據，幫荷包【避開盲點】",
            "做好股債與預備金，【震盪也能安心】",
            "每月固定紀律檢視，【穩穩累積複利】",
        ]

    action_tip = fit_complete_text(
        normalize_taiwan_finance_zh(str(data.get("action_tip") or "").strip()),
        target_max=18,
        hard_max=28,
        kind_label="今日小行動",
        strip_brackets=True,
    ) or "今晚花五分鐘檢視緊急預備金是否足夠半年"

    raw_scene = str(data.get("scene_prompt") or "").strip()
    if not raw_scene or re.search(r"[\u4e00-\u9fff]", raw_scene):
        raw_scene = theme["default_scene"]

    card_meta = {
        "title": title,
        "bullets": bullets,
        "action_tip": action_tip,
        "scene_prompt": raw_scene,
    }

    shorts_script: dict[str, Any] = {}
    raw_beats = data.get("shorts_beats")
    if isinstance(raw_beats, list) and len(raw_beats) == 4:
        cleaned_beats = []
        for idx, item in enumerate(raw_beats):
            if not isinstance(item, dict):
                continue
            sub = normalize_taiwan_finance_zh(str(item.get("subtitle") or "").strip())
            sp = normalize_taiwan_finance_zh(str(item.get("speech") or "").strip())
            sp = re.sub(r"^(?:第\s*[\d\.一二三四]+\s*[幕秒段節步]\s*[：:、，,\-\s]*)+", "", sp).strip()
            if idx == 0:
                sp = _strip_shorts_greeting(sp)
            sub = fit_complete_text(re.sub(r"[【】*#]", "", sub), target_max=18, hard_max=22, kind_label="短片字幕")
            if len(sp) >= 10:
                cleaned_beats.append({"subtitle": sub or title, "speech": sp})
        if len(cleaned_beats) == 4:
            hook_badge = fit_complete_text(
                normalize_taiwan_finance_zh(str(data.get("shorts_hook_badge") or "⚡ 荷包必看重點").strip()),
                target_max=12,
                hard_max=16,
                kind_label="衝擊徽章",
            ) or "⚡ 荷包必看重點"
            poll_cta = fit_complete_text(
                normalize_taiwan_finance_zh(str(data.get("shorts_poll_cta") or "💬 留言打 1 定存｜打 2 ETF").strip()),
                target_max=20,
                hard_max=26,
                kind_label="留言投票條",
            ) or "💬 留言打 1 定存｜打 2 ETF"
            shorts_script = {
                "hook_badge": hook_badge,
                "poll_cta": poll_cta,
                "scene_prompts": [],
                "beats": cleaned_beats,
            }

    return article_text, title, deep_dive_text, card_meta, shorts_script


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
            print(f"[等待理財圖卡生效 {attempt}/{max_attempts}] status={resp.status_code}, type={content_type}")
        except requests.RequestException as exc:
            print(f"[等待理財圖卡生效 {attempt}/{max_attempts}] 請求異常: {exc}")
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
            messages=[{"type": "text", "text": f"⚠️ fu日常每日理財報自動發送異常通知：\n{error_message[:800]}"}],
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
    dry_run = env_bool("DRY_RUN", default=False)
    already_sent = any(e.get("date") == today_str for e in history.get("entries", []))
    if already_sent and not force_run:
        print(f"今日（{today_str}）已產生過每日理財報，略過重複生成。若需強制重發請設 FORCE_RUN=true。")
        PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
        PAYLOAD_PATH.write_text(
            json.dumps({"date": today_str, "skipped": True}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    cf_ready = bool(os.getenv("CF_ACCOUNT_ID", "").strip() and os.getenv("CF_API_TOKEN", "").strip())
    groq_ready = bool(os.getenv("GROQ_API_KEY", "").strip())
    if not api_key and not cf_ready and not groq_ready:
        raise RuntimeError("請至少設定 Cloudflare Workers AI、GROQ_API_KEY 或 GEMINI_API_KEY。")

    used_urls = {
        url
        for entry in history.get("entries", [])[-30:]
        for url in entry.get("urls", [])
    }

    print(f"[{today_str}] 1/4 抓取台灣／國際大眾財經科普 RSS 與官方公開數據（{theme['tag']}）...", flush=True)
    pdca_extra_kw = [str(k).strip() for k in (load_pdca_overrides().get("extra_rss_keywords") or []) if str(k).strip()]
    source_articles = fetch_finance_candidates(
        theme,
        exclude_urls=used_urls,
        pdca_extra_keywords=pdca_extra_kw,
        max_results=3,
    )
    market_ctx = fetch_official_market_context()
    print(
        f"共篩選出 {len(source_articles)} 篇真實理財科普素材"
        + (f"（主選：《{source_articles[0]['title'][:36]}》／{source_articles[0]['source']}）" if source_articles else "")
        + f"，官方佐證指標 {len(market_ctx)} 項。",
        flush=True,
    )

    client = genai.Client(api_key=api_key) if (api_key and genai is not None) else None
    recent_topics = get_recent_topics_text(history, limit=30)

    print(f"[{today_str}] 2/3 使用免費雲端文字模型「單次整包」生成早安報＋深讀版＋圖卡重點＋Shorts腳本（省 75% 算力）...", flush=True)
    shorts_script: dict[str, Any] = {}
    card_meta: dict[str, Any] = {}
    try:
        article_text, title, deep_dive_text, card_meta, shorts_script = generate_daily_finance_bundle(
            client, now_tw, theme, recent_topics, source_articles, market_ctx
        )
        print(
            f"✅ 單次整包生成完成：《{title}》（早安報 {len(article_text)} 字｜深讀版 {len(deep_dive_text)} 字｜Shorts 腳本 {'已含' if shorts_script else '待補'}）",
            flush=True,
        )
    except Exception as bundle_exc:
        print(f"⚠️ 單次整包解析失敗，優雅回退分步模式：{bundle_exc}", file=sys.stderr)
        article_text, title = generate_daily_finance_article(
            client, now_tw, theme, recent_topics, source_articles, market_ctx
        )
        deep_dive_text = generate_obsidian_deep_dive(client, article_text, theme, source_articles, market_ctx)

    card_rel_path = ""
    if env_bool("ENABLE_IMAGE", default=True):
        try:
            print(f"[{today_str}] 3/3 雲端合成 0 元可愛風 3:4 理財大字圖卡 ...", flush=True)
            if not card_meta:
                card_meta = extract_card_metadata(client, article_text, theme, fallback_title=title)
            title = card_meta["title"]
            card_file = CARDS_DIR / f"{today_str}.png"
            _, art_source = render_cute_finance_card(
                date_str=today_str,
                weekday_idx=now_tw.weekday(),
                header=theme["tag"],
                title=card_meta["title"],
                bullets=card_meta["bullets"],
                action_tip=card_meta["action_tip"],
                scene_prompt=card_meta["scene_prompt"],
                output_path=card_file,
                save_raw_art_path=RAW_ART_PATH,
            )
            card_rel_path = f"finance_cards/{today_str}.png"
            print(f"圖卡渲染完成：{card_rel_path}（插畫來源：{art_source}）", flush=True)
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
        "shorts_script": shorts_script,
        "source_articles": source_articles,
        "market_context": market_ctx,
        "urls": [a["url"] for a in source_articles[:1]],
    }
    PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
    PAYLOAD_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not dry_run:
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        archive_file = ARCHIVE_DIR / f"{today_str}.json"
        archive_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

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
        history["entries"] = entries[-60:]
        save_history(history)
        print(f"已更新 data/finance_history.json、data/latest_finance_payload.json 與 {archive_file.relative_to(ROOT_DIR)}。")
    else:
        print("[DRY_RUN] 僅寫入 data/latest_finance_payload.json 與預覽圖卡，不污染正式歷史與存檔。")


def run_send() -> None:
    if not PAYLOAD_PATH.exists():
        raise RuntimeError("找不到 data/latest_finance_payload.json，請先執行 --mode generate。")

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
            print(f"[DRY_RUN] 已產出理財圖卡：{card_rel_path}（上線後外鏈：{image_url or '自動使用 GitHub Raw URL'}）")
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
        print("\n========== [DRY_RUN] fu日常 · 每日理財報 LINE 圖文預覽 ==========\n")
        print(article_text)
        print("\n=================================================================\n")
        return

    target_id = (os.getenv("LINE_FINANCE_TARGET_ID") or os.getenv("LINE_TARGET_ID") or "").strip() or None
    mode_label = f"Push ({target_id[:6]}...)" if target_id else "Broadcast（所有已加好友的家人）"
    print(f"正在透過 LINE Messaging API 發送每日理財報（{mode_label}，共 {len(messages)} 則氣泡）...")
    send_line_messages(messages=messages, target_id=target_id)
    print("✅ fu日常 · 每日理財報（0 元可愛圖文版）發送成功！")


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    parser = argparse.ArgumentParser(description="fu日常｜每日理財報全自動生成與 LINE 推播腳本（100% 0 元全雲端）")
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
        print(f"❌ 每日理財報執行失敗：{exc}", file=sys.stderr)
        if not env_bool("DRY_RUN", default=False):
            notify_admin_error(str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
