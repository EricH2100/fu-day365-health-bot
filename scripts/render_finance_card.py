#!/usr/bin/env python3
"""fu日常｜每日理財報 0 元雲端可愛風 3:4 大字圖卡渲染引擎（零本地模型）。

全雲端 0 元架構：
  1. Cloudflare Workers AI 免費 Flux（@cf/black-forest-labs/flux-1-schnell，steps=6）：
     依 7 天馬卡龍理財色盤 × 4 種可愛繪本畫風 × 12 月季節光影，每日生成不重樣無字繪本插畫
     （主角：圓滾滾微笑小金豬／發光小金幣精靈，搭配存錢筒、小帳本、咖啡杯、放大鏡等生活道具）。
  2. 雲端 Playwright（HTML/CSS + Google Fonts Noto Sans TC）排版輸出 1080x1440 (3:4) PNG：
     翻頁日曆徽章＋主標＋3 條長輩友善超大字（44px，【關鍵詞】高亮膠囊）＋底部暖框今日小行動（46px）。
  3. 雲端異常優雅兜底：自動渲染內建可愛「微笑小金豬＋發光小金幣」繪本風 SVG，365 天絕不開天窗。
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

ROOT_DIR = Path(__file__).resolve().parent.parent

# 7 天專屬「溫暖療癒馬卡龍」理財色盤
FINANCE_WEEKDAY_STYLES: dict[int, dict[str, str]] = {
    0: {  # 週一｜定期定額學ETF
        "bg_top": "#FFFBF0",
        "bg_bottom": "#F1F8F3",
        "accent": "#3E8768",
        "accent_soft": "#E1F3EA",
        "highlight_bg": "#D9F2E4",
        "highlight_text": "#236347",
        "cal_header": "#529E7D",
        "emoji": "📈",
        "weekday_zh": "週一",
    },
    1: {  # 週二｜錢怎麼分開放才穩
        "bg_top": "#F5F8FF",
        "bg_bottom": "#EDF2FA",
        "accent": "#4E70A8",
        "accent_soft": "#E3ECFA",
        "highlight_bg": "#DCE8FA",
        "highlight_text": "#304E82",
        "cal_header": "#6285BD",
        "emoji": "⚖️",
        "weekday_zh": "週二",
    },
    2: {  # 週三｜退休金怎麼領最穩
        "bg_top": "#FFF9EE",
        "bg_bottom": "#FFF0E2",
        "accent": "#D47542",
        "accent_soft": "#FDECE0",
        "highlight_bg": "#FFE5D2",
        "highlight_text": "#AC5020",
        "cal_header": "#E38754",
        "emoji": "🏡",
        "weekday_zh": "週三",
    },
    3: {  # 週四｜理財心態不衝動
        "bg_top": "#FAF6FF",
        "bg_bottom": "#F2EEF9",
        "accent": "#7F64A6",
        "accent_soft": "#EDE6F8",
        "highlight_bg": "#E7DDF7",
        "highlight_text": "#593E80",
        "cal_header": "#9378B8",
        "emoji": "🧠",
        "weekday_zh": "週四",
    },
    4: {  # 週五｜省錢節稅與防詐
        "bg_top": "#FFF7F7",
        "bg_bottom": "#F7F5EE",
        "accent": "#C2606C",
        "accent_soft": "#FCE8EB",
        "highlight_bg": "#FADEE3",
        "highlight_text": "#983F4B",
        "cal_header": "#D57480",
        "emoji": "🛡️",
        "weekday_zh": "週五",
    },
    5: {  # 週六｜物價利率看荷包
        "bg_top": "#F4FAFA",
        "bg_bottom": "#EEF5F4",
        "accent": "#3E8285",
        "accent_soft": "#DFF1F1",
        "highlight_bg": "#D5ECEC",
        "highlight_text": "#256063",
        "cal_header": "#52989B",
        "emoji": "🌏",
        "weekday_zh": "週六",
    },
    6: {  # 週日｜變有錢的小習慣
        "bg_top": "#FFFBF1",
        "bg_bottom": "#F9F1E2",
        "accent": "#B58034",
        "accent_soft": "#F8EDD8",
        "highlight_bg": "#F8E7C8",
        "highlight_text": "#875A18",
        "cal_header": "#C99344",
        "emoji": "📘",
        "weekday_zh": "週日",
    },
}

# 4 種可愛繪本畫風輪換
CUTE_ART_STYLES = [
    "Japanese healing picture-book pastel watercolor illustration with soft hand-drawn pencil outlines",
    "Warm Studio Ghibli cozy gouache storybook illustration with soft rounded shapes and gentle morning glow",
    "Adorable pastel colored-pencil and creamy chalk children's book illustration with tender lighting",
    "Charming modern Japanese lifestyle magazine cute kawaii watercolor illustration with cozy textures",
]

# 12 月季節光影
SEASON_MOODS = {
    12: "cozy winter morning golden sunlight, warm honey glow, comforting indoor desk warmth",
    1: "crisp sunny winter morning, warm golden rays, cozy knit warmth and gentle steam",
    2: "early spring soft morning light, tiny budding sprouts, warm pastel sunshine",
    3: "fresh spring breeze, blooming pastel petals, bright gentle morning glow",
    4: "clear spring daylight, fresh tender green leaves, soft joyful sunshine",
    5: "warm late-spring sunlight, lush fresh greenery, airy pastel atmosphere",
    6: "fresh early summer morning dew, bright mint and cream light, breezy vibe",
    7: "cheerful summer morning shade, cool soft botanical greens, sparkling light",
    8: "warm late-summer golden morning, refreshing leafy breeze, bright pastel sky",
    9: "crisp early autumn sunshine, soft amber leaves, gentle warm breeze",
    10: "cozy autumn golden hour, warm honey tones, peaceful natural light",
    11: "mild late-autumn morning sun, warm comforting cream and wood tones",
}


def visual_char_len(text: str) -> float:
    """估算視覺全形字寬（全形中文字 1.0、半形英數符號 0.55），避免含百分比或 ETF 時誤判字級。"""
    return sum(0.55 if ord(ch) < 128 else 1.0 for ch in (text or "").strip())


def format_bullet_with_highlight(bullet: str) -> str:
    """將【關鍵詞】轉換為柔和圓角膠囊高亮，並清除多餘編號前綴。"""
    cleaned = re.sub(
        r"^(?:第\s*[1-3一二三]\s*[條點項]\s*[:：\-－、]?\s*|[1-3①②③][\.\、:：\)\s]+|[•・\-–—]\s*)",
        "",
        bullet.strip(),
    )
    escaped = html.escape(cleaned.replace("・", " · ").strip())
    return re.sub(r"【([^】]+)】", r'<span class="hl">\1</span>', escaped)


def generate_cloudflare_finance_art(scene_prompt: str, date_str: str) -> str | None:
    """呼叫 Cloudflare Workers AI 免費 Flux（嚴格 payload: prompt + steps=6）生成無字可愛繪本插畫。"""
    account_id = os.getenv("CF_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CF_API_TOKEN", "").strip()
    if not account_id or not api_token or requests is None:
        return None

    dt = datetime.strptime(date_str, "%Y-%m-%d")
    seed = int(hashlib.sha256(f"finance-{date_str}".encode("utf-8")).hexdigest()[:8], 16)
    art_style = CUTE_ART_STYLES[seed % len(CUTE_ART_STYLES)]
    season_mood = SEASON_MOODS.get(dt.month, "soft warm morning sunlight")

    full_prompt = (
        f"{art_style}. "
        f"{scene_prompt}. "
        f"Atmosphere: {season_mood}, creamy warm pastel color palette, heartwarming and reassuring for families. "
        f"Strictly NO text, NO letters, NO Chinese characters, NO numbers, NO currency symbols, NO stamps, NO watermarks, NO speech bubbles."
    )

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "prompt": full_prompt,
        "steps": 4,
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "")
        if "application/json" in content_type:
            b64_img = resp.json().get("result", {}).get("image")
            if not b64_img:
                return None
            mime = "image/jpeg" if str(b64_img).startswith("/9j/") else "image/png"
            return f"data:{mime};base64,{b64_img}"
        b64_img = base64.b64encode(resp.content).decode("ascii")
        mime = "image/jpeg" if "jpeg" in content_type else "image/png"
        return f"data:{mime};base64,{b64_img}"
    except Exception as exc:
        print(f"⚠️ Cloudflare 免費雲端生圖暫時不可用，改用內建微笑小金豬繪本 SVG：{exc}", file=sys.stderr)
        return None


def build_finance_fallback_svg(weekday_idx: int, style: dict[str, str]) -> str:
    """內建可愛『圓滾滾微笑小金豬＋發光小金幣精靈＋咖啡杯』繪本風 SVG 兜底插圖（絕不開天窗、無印章）。"""
    accent = style["accent"]
    if weekday_idx == 4:
        # 週五防詐：可愛小盾牌徽章
        prop_svg = """
        <g transform="translate(650, 150)">
          <path d="M 50 10 L 96 28 L 90 80 Q 50 112 10 80 L 4 28 Z" fill="#9ED6B5" stroke="#4D8A68" stroke-width="5"/>
          <path d="M 30 58 L 46 74 L 74 42" fill="none" stroke="#FFFFFF" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
        </g>
        """
    elif weekday_idx == 5:
        # 週六總經：可愛放大鏡
        prop_svg = """
        <g transform="translate(655, 160)">
          <circle cx="48" cy="48" r="36" fill="#E3F5F8" stroke="#52989B" stroke-width="6"/>
          <line x1="74" y1="74" x2="104" y2="104" stroke="#9A6F4A" stroke-width="11" stroke-linecap="round"/>
        </g>
        """
    else:
        # 其他天：發光微笑小金幣精靈與嫩綠幼苗
        prop_svg = """
        <g transform="translate(642, 146)">
          <circle cx="56" cy="56" r="46" fill="#FFE07D" stroke="#D2952E" stroke-width="5"/>
          <circle cx="56" cy="56" r="34" fill="#FFF2B8" stroke="#E5AA3F" stroke-width="3" stroke-dasharray="8 6"/>
          <path d="M 42 52 Q 48 44 54 52" fill="none" stroke="#6B4423" stroke-width="4" stroke-linecap="round"/>
          <path d="M 58 52 Q 64 44 70 52" fill="none" stroke="#6B4423" stroke-width="4" stroke-linecap="round"/>
          <path d="M 48 64 Q 56 72 64 64" fill="none" stroke="#6B4423" stroke-width="3.5" stroke-linecap="round"/>
        </g>
        """

    return f"""
    <svg viewBox="0 0 900 540" xmlns="http://www.w3.org/2000/svg" style="width:100%;height:100%;display:block;">
      <defs>
        <radialGradient id="goldGlow" cx="50%" cy="48%" r="52%">
          <stop offset="0%" stop-color="#FFF2BD" stop-opacity="0.95"/>
          <stop offset="55%" stop-color="#FFE7BC" stop-opacity="0.45"/>
          <stop offset="100%" stop-color="#FFFBF2" stop-opacity="0"/>
        </radialGradient>
        <linearGradient id="deskBg" x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stop-color="{style['bg_top']}"/>
          <stop offset="70%" stop-color="#FFF4E4"/>
          <stop offset="100%" stop-color="#F2DFC6"/>
        </linearGradient>
        <linearGradient id="pigBody" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#FFD8CE"/>
          <stop offset="100%" stop-color="#F7B3A6"/>
        </linearGradient>
      </defs>

      <rect width="900" height="540" fill="url(#deskBg)"/>
      <circle cx="450" cy="250" r="250" fill="url(#goldGlow)"/>

      <!-- 溫暖木質桌面 -->
      <ellipse cx="450" cy="480" rx="500" ry="118" fill="#E8D7BE"/>
      <ellipse cx="450" cy="422" rx="158" ry="20" fill="#CFAF86" opacity="0.42"/>

      <!-- 遠景軟雲 -->
      <g fill="#FFFFFF" opacity="0.82">
        <circle cx="150" cy="110" r="30"/><circle cx="185" cy="102" r="38"/><circle cx="222" cy="112" r="26"/>
        <circle cx="710" cy="96" r="26"/><circle cx="742" cy="90" r="34"/><circle cx="776" cy="98" r="24"/>
      </g>

      <!-- 左側小帳本與幼苗盆栽 -->
      <g transform="translate(135, 325)">
        <rect x="0" y="34" width="110" height="74" rx="14" fill="#FFFDF8" stroke="{accent}" stroke-width="4.5"/>
        <line x1="22" y1="56" x2="88" y2="56" stroke="{style['cal_header']}" stroke-width="5" stroke-linecap="round"/>
        <line x1="22" y1="76" x2="72" y2="76" stroke="{style['cal_header']}" stroke-width="5" stroke-linecap="round"/>
        <line x1="22" y1="94" x2="82" y2="94" stroke="#E2C7A3" stroke-width="5" stroke-linecap="round"/>
        <!-- 成長小綠芽 -->
        <path d="M 55 34 Q 55 4 38 -8" fill="none" stroke="#4D8C66" stroke-width="4.5" stroke-linecap="round"/>
        <path d="M 55 34 Q 55 6 74 -4" fill="none" stroke="#4D8C66" stroke-width="4.5" stroke-linecap="round"/>
        <ellipse cx="30" cy="-10" rx="20" ry="11" transform="rotate(-20 30 -10)" fill="#88C998" stroke="#47825E" stroke-width="3"/>
        <ellipse cx="80" cy="-6" rx="19" ry="10" transform="rotate(20 80 -6)" fill="#A1D8A5" stroke="#47825E" stroke-width="3"/>
      </g>

      <!-- 主角：圓滾滾微笑小金豬存錢筒 -->
      <g>
        <!-- 小腳 -->
        <rect x="372" y="368" width="38" height="44" rx="16" fill="#F2A496" stroke="#B66B5E" stroke-width="5"/>
        <rect x="490" y="368" width="38" height="44" rx="16" fill="#F2A496" stroke="#B66B5E" stroke-width="5"/>
        <!-- 小耳朵 -->
        <ellipse cx="366" cy="184" rx="28" ry="36" transform="rotate(-24 366 184)" fill="#F9BEB2" stroke="#B66B5E" stroke-width="5"/>
        <ellipse cx="534" cy="184" rx="28" ry="36" transform="rotate(24 534 184)" fill="#F9BEB2" stroke="#B66B5E" stroke-width="5"/>
        <!-- 圓滾滾身體 -->
        <ellipse cx="450" cy="285" rx="138" ry="116" fill="url(#pigBody)" stroke="#B66B5E" stroke-width="6"/>
        <!-- 頂部投幣口與一枚正在滑入的發光金幣 -->
        <rect x="424" y="182" width="52" height="10" rx="5" fill="#9D584B"/>
        <circle cx="450" cy="148" r="28" fill="#FFE078" stroke="#CF9129" stroke-width="4.5"/>
        <circle cx="450" cy="148" r="18" fill="#FFF3BD" stroke="#E5A83B" stroke-width="2.5"/>
        <!-- 溫柔彎彎笑眼＋紅撲撲臉頰＋可愛豬鼻子 -->
        <path d="M 388 264 Q 402 248 416 264" fill="none" stroke="#5A392C" stroke-width="5.5" stroke-linecap="round"/>
        <path d="M 484 264 Q 498 248 512 264" fill="none" stroke="#5A392C" stroke-width="5.5" stroke-linecap="round"/>
        <ellipse cx="370" cy="288" rx="18" ry="11" fill="#F48F84" opacity="0.62"/>
        <ellipse cx="530" cy="288" rx="18" ry="11" fill="#F48F84" opacity="0.62"/>
        <ellipse cx="450" cy="296" rx="34" ry="24" fill="#F8A89A" stroke="#B66B5E" stroke-width="4"/>
        <ellipse cx="438" cy="296" rx="5.5" ry="8" fill="#8B4B3E"/>
        <ellipse cx="462" cy="296" rx="5.5" ry="8" fill="#8B4B3E"/>
        <path d="M 432 330 Q 450 346 468 330" fill="none" stroke="#5A392C" stroke-width="4.5" stroke-linecap="round"/>
      </g>

      {prop_svg}

      <!-- 右下：暖心晨間咖啡杯 -->
      <g transform="translate(658, 314)">
        <path d="M 38 -10 Q 28 -28 40 -42" fill="none" stroke="#D9A875" stroke-width="4" stroke-linecap="round" opacity="0.72"/>
        <path d="M 68 -6 Q 78 -24 66 -38" fill="none" stroke="#D9A875" stroke-width="4" stroke-linecap="round" opacity="0.72"/>
        <path d="M 96 30 C 124 30 124 80 92 80" fill="none" stroke="#9B7757" stroke-width="7.5" stroke-linecap="round"/>
        <path d="M 12 16 L 98 16 L 90 88 Q 86 106 55 106 Q 24 106 20 88 Z" fill="#FFFDF7" stroke="#9B7757" stroke-width="4.5"/>
        <ellipse cx="55" cy="18" rx="41" ry="8" fill="#C99667"/>
        <path d="M 42 54 Q 48 48 54 54" fill="none" stroke="#6E4E34" stroke-width="3.5" stroke-linecap="round"/>
        <path d="M 60 54 Q 66 48 72 54" fill="none" stroke="#6E4E34" stroke-width="3.5" stroke-linecap="round"/>
      </g>
    </svg>
    """


def build_finance_card_html(
    *,
    date_str: str,
    weekday_idx: int,
    header: str,
    title: str,
    bullets: list[str],
    action_tip: str,
    art_data_uri: str | None,
) -> str:
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    style = FINANCE_WEEKDAY_STYLES.get(weekday_idx, FINANCE_WEEKDAY_STYLES[0])
    month_label = f"{dt.month}月"
    day_label = f"{dt.day:02d}"

    # 清除 header 前方可能已帶的 emoji，避免重複
    clean_header = re.sub(r"^[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f\s]+", "", header).strip()
    clean_title = title.replace("・", " · ").strip()
    # 自動清除底部行動條多餘【】括號
    clean_tip = re.sub(r"[【】]", "", action_tip).replace("・", " · ").strip()
    safe_header = html.escape(clean_header.replace("・", " · "))
    safe_title = html.escape(clean_title)
    safe_tip = html.escape(clean_tip)

    # 依實際視覺字寬動態微調字級＋均衡換行，確保標題與重點絕不切字、不掉孤字、不壓扁插畫
    t_vlen = visual_char_len(clean_title)
    title_font_px = 50 if t_vlen <= 14.0 else (44 if t_vlen <= 16.5 else (39 if t_vlen <= 20.0 else 35))
    max_b_vlen = max((visual_char_len(re.sub(r"[【】]", "", b)) for b in bullets[:3]), default=14.0)
    bullet_font_px = 44 if max_b_vlen <= 16.5 else (38 if max_b_vlen <= 22.0 else 33)
    tip_vlen = visual_char_len(clean_tip)
    tip_font_px = 46 if tip_vlen <= 16.0 else (40 if tip_vlen <= 21.0 else 34)

    bullet_items_html = []
    for idx, b in enumerate(bullets[:3], start=1):
        formatted = format_bullet_with_highlight(b)
        bullet_items_html.append(
            f'<div class="bullet-row"><div class="bullet-num">{idx}</div><div class="bullet-text">{formatted}</div></div>'
        )

    if art_data_uri:
        art_block = f'<img class="art-img" src="{art_data_uri}" alt="每日理財報插畫" />'
    else:
        art_block = build_finance_fallback_svg(weekday_idx, style)

    return f"""<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
  <meta charset="UTF-8" />
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@500;700;900&display=swap');
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px; height: 1440px; overflow: hidden;
      font-family: "Noto Sans TC", "PingFang TC", "SF Pro Rounded", "Heiti TC", sans-serif;
      -webkit-font-smoothing: antialiased;
    }}
    .canvas {{
      width: 1080px; height: 1440px;
      padding: 40px 48px 34px 48px;
      background: linear-gradient(166deg, {style['bg_top']} 0%, {style['bg_bottom']} 100%);
      position: relative;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .bg-blob-1 {{
      position: absolute; top: -85px; right: -85px; width: 340px; height: 340px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.72; z-index: 0;
    }}
    .bg-blob-2 {{
      position: absolute; bottom: -95px; left: -90px; width: 360px; height: 360px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.56; z-index: 0;
    }}

    .top-bar {{
      display: flex; align-items: center; justify-content: space-between;
      position: relative; z-index: 2; height: 156px;
    }}
    .calendar-badge {{
      width: 140px; background: #FFFFFF; border-radius: 26px; overflow: hidden;
      box-shadow: 0 12px 26px rgba(95, 75, 50, 0.11);
      border: 3px solid rgba(255, 255, 255, 0.96); text-align: center;
    }}
    .cal-top {{
      background: {style['cal_header']}; color: #FFFFFF;
      font-size: 22px; font-weight: 700; padding: 8px 0 7px; letter-spacing: 2px;
    }}
    .cal-day {{
      font-size: 56px; font-weight: 900; color: #362E28; line-height: 1.05; padding: 6px 0 2px;
    }}
    .cal-wk {{
      font-size: 20px; font-weight: 700; color: {style['accent']}; padding-bottom: 9px; letter-spacing: 2px;
    }}

    .brand-col {{
      flex: 1; padding-left: 26px;
      display: flex; flex-direction: column; align-items: flex-end; gap: 14px;
    }}
    .brand-pill {{
      display: inline-flex; align-items: center; gap: 11px;
      background: rgba(255, 255, 255, 0.95); color: #473C33;
      padding: 12px 26px; border-radius: 999px;
      font-size: 28px; font-weight: 900; letter-spacing: 1.5px;
      box-shadow: 0 6px 18px rgba(95, 75, 50, 0.08);
    }}
    .brand-dot {{
      width: 14px; height: 14px; border-radius: 50%; background: {style['accent']}; display: inline-block;
    }}
    .theme-pill {{
      display: inline-flex; align-items: center; gap: 10px;
      background: {style['accent_soft']}; color: {style['highlight_text']};
      padding: 11px 28px; border-radius: 999px;
      font-size: 29px; font-weight: 800; letter-spacing: 1px;
    }}

    .art-frame {{
      position: relative; z-index: 2; flex-shrink: 0;
      width: 100%; height: 430px;
      border-radius: 38px; overflow: hidden;
      background: #FFF9EE;
      border: 6px solid rgba(255, 255, 255, 0.96);
      box-shadow: 0 18px 40px rgba(105, 82, 54, 0.13);
      margin: 14px 0 18px;
    }}
    .art-img {{
      width: 100%; height: 100%; object-fit: cover; display: block;
    }}

    .info-card {{
      position: relative; z-index: 2;
      background: rgba(255, 255, 255, 0.96);
      border-radius: 38px;
      padding: 28px 34px 26px;
      box-shadow: 0 16px 36px rgba(105, 82, 54, 0.09);
      display: flex; flex-direction: column; gap: 18px;
    }}
    .card-title {{
      font-size: {title_font_px}px; font-weight: 900; color: #241E1A;
      line-height: 1.24; letter-spacing: 0.5px; text-align: center; text-wrap: balance;
      padding-bottom: 12px; border-bottom: 3px dashed {style['accent_soft']};
    }}
    .bullets {{
      display: flex; flex-direction: column; gap: 15px;
    }}
    .bullet-row {{
      display: flex; align-items: center; gap: 18px;
    }}
    .bullet-num {{
      flex-shrink: 0; width: 56px; height: 56px; border-radius: 50%;
      background: {style['accent']}; color: #FFFFFF;
      font-size: 31px; font-weight: 900;
      display: flex; align-items: center; justify-content: center;
      box-shadow: 0 6px 14px rgba(0, 0, 0, 0.10);
    }}
    .bullet-text {{
      font-size: {bullet_font_px}px; font-weight: 800; color: #241E1A; line-height: 1.3;
    }}
    .hl {{
      display: inline-block;
      background: {style['highlight_bg']}; color: {style['highlight_text']};
      padding: 2px 12px; border-radius: 14px; font-weight: 900; margin: 0 2px;
    }}

    .action-bar {{
      background: {style['highlight_bg']};
      border: 4px solid {style['cal_header']};
      border-radius: 28px;
      padding: 18px 24px 20px;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      gap: 6px; text-align: center;
    }}
    .action-label {{
      font-size: 29px; font-weight: 900; color: {style['accent']}; letter-spacing: 2px;
    }}
    .action-main {{
      font-size: {tip_font_px}px; font-weight: 900; color: #241E1A; line-height: 1.26; text-wrap: balance;
    }}

    .footer {{
      position: relative; z-index: 2; text-align: center;
      font-size: 23px; font-weight: 700; color: #8A7E73;
      letter-spacing: 1.5px; padding-top: 8px;
    }}
  </style>
</head>
<body>
  <div class="canvas">
    <div class="bg-blob-1"></div>
    <div class="bg-blob-2"></div>

    <div class="top-bar">
      <div class="calendar-badge">
        <div class="cal-top">{month_label}</div>
        <div class="cal-day">{day_label}</div>
        <div class="cal-wk">{style['weekday_zh']}</div>
      </div>
      <div class="brand-col">
        <div class="brand-pill">
          <span class="brand-dot"></span>
          <span>fu日常 · 每日理財報</span>
        </div>
        <div class="theme-pill">{style['emoji']} {safe_header}</div>
      </div>
    </div>

    <div class="art-frame">
      {art_block}
    </div>

    <div class="info-card">
      <div class="card-title">{safe_title}</div>
      <div class="bullets">
        {''.join(bullet_items_html)}
      </div>
      <div class="action-bar">
        <div class="action-label">💛 今日小行動</div>
        <div class="action-main">{safe_tip}</div>
      </div>
    </div>

    <div class="footer">fu日常 · 每日理財報 · 僅供理財知識參考，非投資建議</div>
  </div>
</body>
</html>
"""


def render_html_to_png(html_content: str, output_path: Path) -> None:
    """優先使用 Playwright（GitHub Actions 雲端），其次呼叫本機無頭 Chrome 輸出 1080x1440 高清 PNG。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tmp:
        tmp.write(html_content)
        tmp_html_path = Path(tmp.name)

    try:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1080, "height": 1440}, device_scale_factor=1)
                page.goto(tmp_html_path.as_uri(), wait_until="networkidle")
                page.evaluate("() => document.fonts.ready")
                page.wait_for_timeout(400)
                page.screenshot(path=str(output_path), full_page=False)
                browser.close()
            return
        except ImportError:
            pass

        chrome_candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            shutil.which("google-chrome") or "",
            shutil.which("chromium") or "",
            shutil.which("chromium-browser") or "",
        ]
        chrome_bin = next((c for c in chrome_candidates if c and Path(c).exists()), None)
        if not chrome_bin:
            raise RuntimeError("找不到 Playwright 或 Chromium/Chrome，無法渲染 HTML 圖卡。")

        cmd = [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--window-size=1080,1440",
            "--force-device-scale-factor=1",
            f"--screenshot={output_path}",
            tmp_html_path.as_uri(),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    finally:
        tmp_html_path.unlink(missing_ok=True)


def render_cute_finance_card(
    *,
    date_str: str,
    weekday_idx: int,
    header: str,
    title: str,
    bullets: list[str],
    action_tip: str,
    scene_prompt: str,
    output_path: Path,
    external_art_path: Path | None = None,
    save_raw_art_path: Path | None = None,
) -> tuple[Path, str]:
    """合成最終 1080x1440 (3:4) fu日常每日理財報可愛風圖卡，回傳 (輸出路徑, 插畫來源)。"""
    art_data_uri: str | None = None
    art_source = "cute_piggy_svg_fallback"

    if external_art_path and external_art_path.exists():
        ext = external_art_path.suffix.lower()
        mime = "image/jpeg" if ext in {".jpg", ".jpeg"} else "image/png"
        raw_bytes = external_art_path.read_bytes()
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        art_data_uri = f"data:{mime};base64,{b64}"
        art_source = "external_art"
        if save_raw_art_path:
            save_raw_art_path.parent.mkdir(parents=True, exist_ok=True)
            save_raw_art_path.write_bytes(raw_bytes)
    else:
        art_data_uri = generate_cloudflare_finance_art(scene_prompt, date_str)
        if art_data_uri:
            art_source = "cloudflare_flux_free_cloud"
            if save_raw_art_path and ";base64," in art_data_uri:
                raw_b64 = art_data_uri.split(";base64,", 1)[1]
                save_raw_art_path.parent.mkdir(parents=True, exist_ok=True)
                save_raw_art_path.write_bytes(base64.b64decode(raw_b64))

    html_content = build_finance_card_html(
        date_str=date_str,
        weekday_idx=weekday_idx,
        header=header,
        title=title,
        bullets=bullets,
        action_tip=action_tip,
        art_data_uri=art_data_uri,
    )
    render_html_to_png(html_content, output_path)
    return output_path, art_source


if __name__ == "__main__":
    out = ROOT_DIR / "finance_cards" / "preview_finance_sample.png"
    path, src = render_cute_finance_card(
        date_str="2026-12-19",
        weekday_idx=5,
        header="週末｜總經白話解讀",
        title="日央行升息 1.5% 日圓換匯怎麼看",
        bullets=[
            "日本升息至 1.5%，創下【31年新高】",
            "日美利差縮小，【日圓貶勢】可能放緩",
            "旅日換匯改採【分批換】不重押單日",
        ],
        action_tip="今年要出國先分三批換匯，別當外匯炒短線",
        scene_prompt="an adorable chubby smiling golden piggy bank and a cute glowing little gold coin sprite holding a pastel magnifying glass beside a cozy steaming coffee cup and a little notebook on a sunlit wooden desk",
        output_path=out,
    )
    print(f"Rendered: {path} (art_source={src})")
