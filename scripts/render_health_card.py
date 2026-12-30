#!/usr/bin/env python3
"""fu日常｜0 元雲端可愛風 3:4 每日健康圖卡渲染引擎（零本地模型）。

全雲端 0 元架構：
  1. 雲端免費 AI 可愛插畫：呼叫 Cloudflare Workers AI 免費層
     （@cf/black-forest-labs/flux-1-schnell，每日免費 10,000 Neurons），
     依今日主題、星期與 24 節氣，每天畫一張全新「日系繪本可愛風無字插畫」。
  2. 雲端網頁級現代排版：將雲端插畫嵌入精心設計的 HTML/CSS（3:4 豎版 1080x1440），
     透過 Playwright（GitHub Actions 雲端 Chromium）或本機 Chrome 無頭模式截圖輸出，
     達成圓潤日曆翻頁徽章、關鍵詞柔和膠囊高亮、超大清晰繁體字，100% 零錯字、無印章。
  3. 雲端異常優雅兜底：若尚未填寫 Cloudflare Token 或雲端暫時限流，
     自動渲染內建的超萌「小粒線體能量精靈」SVG 繪本插畫，365 天絕不開天窗。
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
from typing import Any

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

ROOT_DIR = Path(__file__).resolve().parent.parent

# 星期專屬「溫暖療癒馬卡龍」色盤（背景漸層、強調色、柔和膠囊色、表情圖示）
WEEKDAY_STYLES: dict[int, dict[str, str]] = {
    0: {
        "bg_top": "#FFF9EC",
        "bg_bottom": "#F3F8F2",
        "accent": "#4E8D6F",
        "accent_soft": "#E3F3EA",
        "highlight_bg": "#DDF3E6",
        "highlight_text": "#2A6B4D",
        "cal_header": "#5FA483",
        "emoji": "🥗",
        "weekday_zh": "週一",
    },
    1: {
        "bg_top": "#FFF8EE",
        "bg_bottom": "#FFF0E3",
        "accent": "#D97543",
        "accent_soft": "#FDECE1",
        "highlight_bg": "#FFE7D6",
        "highlight_text": "#B85322",
        "cal_header": "#E88554",
        "emoji": "🏃",
        "weekday_zh": "週二",
    },
    2: {
        "bg_top": "#F5F7FF",
        "bg_bottom": "#EEF3FA",
        "accent": "#5A77B0",
        "accent_soft": "#E4ECFA",
        "highlight_bg": "#DFE9FA",
        "highlight_text": "#3B578F",
        "cal_header": "#6C89C2",
        "emoji": "🌙",
        "weekday_zh": "週三",
    },
    3: {
        "bg_top": "#FFFBF0",
        "bg_bottom": "#F9F3E5",
        "accent": "#B6823E",
        "accent_soft": "#F8EEDB",
        "highlight_bg": "#F9EAD0",
        "highlight_text": "#8F5F20",
        "cal_header": "#C9934C",
        "emoji": "💡",
        "weekday_zh": "週四",
    },
    4: {
        "bg_top": "#FFF7F6",
        "bg_bottom": "#F5F8F1",
        "accent": "#C96A76",
        "accent_soft": "#FCE9EC",
        "highlight_bg": "#FBE3E7",
        "highlight_text": "#A64855",
        "cal_header": "#DA7C88",
        "emoji": "✨",
        "weekday_zh": "週五",
    },
    5: {
        "bg_top": "#FFF9ED",
        "bg_bottom": "#F2F7F6",
        "accent": "#4D8A8A",
        "accent_soft": "#E1F2F1",
        "highlight_bg": "#DBF0EE",
        "highlight_text": "#2E6A6A",
        "cal_header": "#5FA09E",
        "emoji": "🌿",
        "weekday_zh": "週六",
    },
    6: {
        "bg_top": "#FFF9F0",
        "bg_bottom": "#F8F4EC",
        "accent": "#8C74A8",
        "accent_soft": "#EFE9F7",
        "highlight_bg": "#EBE2F7",
        "highlight_text": "#654B85",
        "cal_header": "#9D84BA",
        "emoji": "☀️",
        "weekday_zh": "週日",
    },
}

# 4 種可愛繪本畫風每日輪換，確保天天有新鮮感
CUTE_ART_STYLES = [
    "Japanese healing picture-book pastel watercolor illustration with soft hand-drawn pencil outlines",
    "Warm Studio Ghibli cozy gouache storybook illustration with soft rounded shapes and gentle morning glow",
    "Adorable pastel colored-pencil and creamy chalk children's book illustration with tender lighting",
    "Charming modern Japanese lifestyle magazine cute kawaii botanical watercolor illustration",
]

# 季節／節氣氛圍提示（讓畫面自然貼近當下月份氣候）
SEASON_MOODS = {
    12: "cozy winter morning golden sunlight, soft warm steam, comforting indoor warmth",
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


def generate_cloudflare_cute_art(scene_prompt: str, date_str: str) -> str | None:
    """呼叫 Cloudflare Workers AI 免費雲端 Flux 模型生成無字可愛風插畫，回傳 data URI（0 元）。"""
    account_id = os.getenv("CF_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CF_API_TOKEN", "").strip()
    if not account_id or not api_token:
        return None

    dt = datetime.strptime(date_str, "%Y-%m-%d")
    seed = int(hashlib.sha256(date_str.encode("utf-8")).hexdigest()[:8], 16)
    art_style = CUTE_ART_STYLES[seed % len(CUTE_ART_STYLES)]
    season_mood = SEASON_MOODS.get(dt.month, "soft warm morning sunlight")

    full_prompt = (
        f"{art_style}. "
        f"{scene_prompt}. "
        f"Atmosphere: {season_mood}, creamy warm pastel color palette, heartwarming and cheerful for family. "
        f"Strictly NO text, NO letters, NO Chinese characters, NO numbers, NO watermarks, NO speech bubbles."
    )

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "prompt": full_prompt,
        "steps": 6,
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
        print(f"⚠️ Cloudflare 免費雲端生圖暫時不可用，改用內建可愛小粒線體繪本 SVG：{exc}", file=sys.stderr)
        return None


def build_cute_fallback_svg(weekday_idx: int, style: dict[str, str]) -> str:
    """當未配置 Cloudflare Token 時，呈現超萌的『可愛小粒線體＋溫豆漿杯』繪本風 SVG 插圖。"""
    accent = style["accent"]
    # 依星期切換小粒線體的可愛頭飾或小道具（週二運動頭帶、週三小睡帽、週一/其他嫩綠小葉芽）
    if weekday_idx == 1:
        accessory = """
        <!-- 可愛薄荷綠運動頭帶（超慢跑主題） -->
        <path d="M 358 188 Q 450 158 542 188 L 538 214 Q 450 186 362 214 Z" fill="#82CDB0" stroke="#4D8A73" stroke-width="4"/>
        <circle cx="546" cy="200" r="10" fill="#82CDB0" stroke="#4D8A73" stroke-width="3.5"/>
        <path d="M 552 204 Q 576 218 570 236" fill="none" stroke="#4D8A73" stroke-width="5" stroke-linecap="round"/>
        <!-- 動感跑步小弧線 -->
        <path d="M 278 260 Q 258 286 274 316" fill="none" stroke="#E89A68" stroke-width="5" stroke-linecap="round" opacity="0.65"/>
        <path d="M 255 274 Q 240 292 252 314" fill="none" stroke="#E89A68" stroke-width="4" stroke-linecap="round" opacity="0.45"/>
        """
    elif weekday_idx == 2:
        accessory = """
        <!-- 可愛彎月亮與小星星（睡眠與壓力主題） -->
        <path d="M 650 110 A 42 42 0 1 0 698 164 A 32 32 0 1 1 650 110 Z" fill="#F8D878" stroke="#D3A23C" stroke-width="3.5"/>
        <text x="580" y="155" font-size="30" fill="#6C89C2" font-weight="bold" opacity="0.7">z</text>
        <text x="606" y="132" font-size="22" fill="#6C89C2" font-weight="bold" opacity="0.55">z</text>
        """
    else:
        accessory = """
        <!-- 頭頂可愛雙嫩綠小葉芽 -->
        <path d="M 450 164 Q 450 128 430 116" fill="none" stroke="#5A966E" stroke-width="5" stroke-linecap="round"/>
        <ellipse cx="418" cy="112" rx="22" ry="12" transform="rotate(-24 418 112)" fill="#89C997" stroke="#528A65" stroke-width="3.5"/>
        <ellipse cx="472" cy="122" rx="20" ry="11" transform="rotate(20 472 122)" fill="#A4D8A6" stroke="#528A65" stroke-width="3.5"/>
        """

    return f"""
    <svg viewBox="0 0 900 540" xmlns="http://www.w3.org/2000/svg" style="width:100%;height:100%;display:block;">
      <defs>
        <radialGradient id="sunGlow" cx="50%" cy="46%" r="52%">
          <stop offset="0%" stop-color="#FFF2B8" stop-opacity="0.95"/>
          <stop offset="55%" stop-color="#FFE6B5" stop-opacity="0.45"/>
          <stop offset="100%" stop-color="#FFF9EE" stop-opacity="0"/>
        </radialGradient>
        <linearGradient id="skyBg" x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stop-color="#FFF9EC"/>
          <stop offset="72%" stop-color="#FFF2DF"/>
          <stop offset="100%" stop-color="#F6E9D5"/>
        </linearGradient>
        <linearGradient id="mitoBody" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#FFE48A"/>
          <stop offset="100%" stop-color="#F6BE5B"/>
        </linearGradient>
      </defs>

      <!-- 溫暖繪本晨光背景 -->
      <rect width="900" height="540" fill="url(#skyBg)"/>
      <circle cx="450" cy="255" r="260" fill="url(#sunGlow)"/>

      <!-- 柔和草坡與木色小徑 -->
      <ellipse cx="450" cy="485" rx="490" ry="120" fill="#E3EEDB"/>
      <ellipse cx="450" cy="470" rx="340" ry="62" fill="#F2DEC2" opacity="0.88"/>
      <ellipse cx="450" cy="414" rx="125" ry="18" fill="#D4B48C" opacity="0.42"/>
      <ellipse cx="708" cy="422" rx="68" ry="13" fill="#D4B48C" opacity="0.38"/>

      <!-- 遠景軟萌雲朵 -->
      <g fill="#FFFFFF" opacity="0.82">
        <circle cx="150" cy="115" r="32"/><circle cx="184" cy="108" r="38"/><circle cx="220" cy="118" r="28"/>
        <circle cx="715" cy="96" r="26"/><circle cx="745" cy="90" r="34"/><circle cx="778" cy="100" r="24"/>
      </g>

      <!-- 左側小綠葉盆栽/嫩芽 -->
      <g transform="translate(155, 345)">
        <ellipse cx="42" cy="74" rx="48" ry="11" fill="#C9D8BE"/>
        <path d="M 10 38 Q 42 78 74 38 Z" fill="#C59164" stroke="#8C5D3A" stroke-width="4"/>
        <ellipse cx="42" cy="38" rx="33" ry="9" fill="#9E6E46" stroke="#8C5D3A" stroke-width="3.5"/>
        <path d="M 42 36 Q 26 4 12 -4" fill="none" stroke="#538D67" stroke-width="4.5" stroke-linecap="round"/>
        <path d="M 42 36 Q 58 2 76 -6" fill="none" stroke="#538D67" stroke-width="4.5" stroke-linecap="round"/>
        <ellipse cx="14" cy="-6" rx="22" ry="13" transform="rotate(-20 14 -6)" fill="#88C895" stroke="#4D8560" stroke-width="3.5"/>
        <ellipse cx="74" cy="-6" rx="22" ry="13" transform="rotate(20 74 -6)" fill="#9BD6A0" stroke="#4D8560" stroke-width="3.5"/>
      </g>

      <!-- 主角：圓滾滾發光微笑小粒線體能量精靈 -->
      <g>
        <!-- 小手小腳（超慢跑俏皮姿勢） -->
        <path d="M 332 292 Q 294 282 298 256" fill="none" stroke="#C88732" stroke-width="11" stroke-linecap="round"/>
        <path d="M 568 292 Q 604 306 594 332" fill="none" stroke="#C88732" stroke-width="11" stroke-linecap="round"/>
        <path d="M 412 374 Q 402 406 382 408" fill="none" stroke="#C88732" stroke-width="12" stroke-linecap="round"/>
        <path d="M 488 374 Q 504 402 526 396" fill="none" stroke="#C88732" stroke-width="12" stroke-linecap="round"/>
        <!-- 可愛小跑鞋 -->
        <ellipse cx="376" cy="410" rx="20" ry="11" fill="#F2946A" stroke="#A65535" stroke-width="3.5"/>
        <ellipse cx="532" cy="396" rx="20" ry="11" fill="#F2946A" stroke="#A65535" stroke-width="3.5"/>

        <!-- 粒線體外膜身體 -->
        <rect x="330" y="164" width="240" height="220" rx="108" fill="url(#mitoBody)" stroke="#C6842D" stroke-width="6"/>
        <!-- 粒線體內膜暖白柔紋（象徵能量發電廠） -->
        <rect x="352" y="186" width="196" height="176" rx="86" fill="#FFF4CC" stroke="#E5B153" stroke-width="4" stroke-dasharray="14 8"/>
        <path d="M 378 332 Q 398 312 418 332 T 458 332 T 498 332 T 522 326" fill="none" stroke="#E5A847" stroke-width="4.5" stroke-linecap="round" opacity="0.65"/>

        {accessory}

        <!-- 開心彎彎笑眼＋紅撲撲臉頰＋療癒微笑 -->
        <path d="M 402 268 Q 414 252 426 268" fill="none" stroke="#5A3D24" stroke-width="5.5" stroke-linecap="round"/>
        <path d="M 474 268 Q 486 252 498 268" fill="none" stroke="#5A3D24" stroke-width="5.5" stroke-linecap="round"/>
        <ellipse cx="388" cy="286" rx="16" ry="10" fill="#F79E8D" opacity="0.68"/>
        <ellipse cx="512" cy="286" rx="16" ry="10" fill="#F79E8D" opacity="0.68"/>
        <path d="M 434 286 Q 450 306 466 286" fill="none" stroke="#5A3D24" stroke-width="5" stroke-linecap="round"/>
      </g>

      <!-- 右側：冒著微溫愛心熱氣的微笑溫豆漿杯 -->
      <g transform="translate(646, 304)">
        <!-- 熱氣小波浪與小愛心 -->
        <path d="M 42 -12 Q 32 -30 44 -46" fill="none" stroke="#D9A875" stroke-width="4" stroke-linecap="round" opacity="0.7"/>
        <path d="M 74 -8 Q 84 -26 72 -42" fill="none" stroke="#D9A875" stroke-width="4" stroke-linecap="round" opacity="0.7"/>
        <path d="M 58 -52 C 58 -60 47 -60 47 -52 C 47 -44 58 -38 58 -38 C 58 -38 69 -44 69 -52 C 69 -60 58 -60 58 -52 Z" fill="#F29C8E" opacity="0.85"/>
        <!-- 杯身與握把 -->
        <path d="M 104 34 C 134 34 134 86 100 86" fill="none" stroke="#9B7757" stroke-width="8" stroke-linecap="round"/>
        <path d="M 14 18 L 106 18 L 98 96 Q 94 114 60 114 Q 26 114 22 96 Z" fill="#FFFDF7" stroke="#9B7757" stroke-width="4.5"/>
        <ellipse cx="60" cy="18" rx="46" ry="12" fill="#F7EAD2" stroke="#9B7757" stroke-width="4"/>
        <!-- 豆漿杯微笑小臉 -->
        <circle cx="44" cy="62" r="4" fill="#5A3D24"/>
        <circle cx="76" cy="62" r="4" fill="#5A3D24"/>
        <ellipse cx="35" cy="70" rx="7" ry="4.5" fill="#F7A797" opacity="0.7"/>
        <ellipse cx="85" cy="70" rx="7" ry="4.5" fill="#F7A797" opacity="0.7"/>
        <path d="M 52 70 Q 60 79 68 70" fill="none" stroke="#5A3D24" stroke-width="3.5" stroke-linecap="round"/>
      </g>

      <!-- 閃閃發亮能量小星星 -->
      <g fill="{accent}" opacity="0.65">
        <path d="M 248 164 L 254 180 L 270 186 L 254 192 L 248 208 L 242 192 L 226 186 L 242 180 Z"/>
        <path d="M 624 218 L 628 228 L 638 232 L 628 236 L 624 246 L 620 236 L 610 232 L 620 228 Z"/>
        <circle cx="305" cy="142" r="6" fill="#F4C152"/>
        <circle cx="590" cy="176" r="7" fill="#F4C152"/>
        <circle cx="678" cy="236" r="5" fill="#F29C8E"/>
      </g>
    </svg>
    """


def format_bullet_with_highlight(text: str) -> str:
    """將【關鍵字】或數字單位（如 12～14 小時、15 分鐘、40–50°C）自動套用溫柔高亮膠囊。"""
    clean = text.replace("・", " · ").replace("•", " · ").strip()
    escaped = html.escape(clean)
    # 1. 若有明確標記【...】，高亮括號內的重點詞
    if "【" in escaped and "】" in escaped:
        return re.sub(r"【([^】]+)】", r'<span class="hl">\1</span>', escaped)
    # 2. 自動偵測關鍵數字＋單位（例如 15 分鐘、12～14 小時、40–50°C、30 mg）進行輕量高亮
    pattern = r"(\d+(?:[～~\-–]\d+)?\s*(?:分鐘|小時|秒|次|°C|度|mg|g|ml|公克|毫升|步|%))"
    if re.search(pattern, escaped):
        return re.sub(pattern, r'<span class="hl">\1</span>', escaped)
    return escaped


def build_card_html(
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
    style = WEEKDAY_STYLES.get(weekday_idx, WEEKDAY_STYLES[0])
    month_label = f"{dt.month}月"
    day_label = f"{dt.day:02d}"

    safe_header = html.escape(header.replace("・", " · ").strip())
    clean_title = title.replace("・", " · ").strip()
    clean_tip = action_tip.replace("・", " · ").strip()
    safe_title = html.escape(clean_title)
    safe_tip = html.escape(clean_tip)

    # 依實際字數動態微調字級＋均衡換行，確保標題與重點絕不爆框、不掉孤字、不壓扁上方插畫
    t_len = len(clean_title)
    title_font_px = 52 if t_len <= 14 else (46 if t_len <= 17 else (41 if t_len <= 21 else 36))
    max_b_len = max((len(re.sub(r"[【】]", "", b).strip()) for b in bullets[:3]), default=14)
    bullet_font_px = 44 if max_b_len <= 17 else (38 if max_b_len <= 23 else 34)
    tip_len = len(clean_tip)
    tip_font_px = 46 if tip_len <= 17 else (40 if tip_len <= 22 else 35)

    if art_data_uri:
        art_block = f'<img class="art-img" src="{art_data_uri}" alt="fu日常可愛健康插畫"/>'
    else:
        art_block = build_cute_fallback_svg(weekday_idx, style)

    bullet_items_html = []
    for idx, b in enumerate(bullets[:3], start=1):
        formatted = format_bullet_with_highlight(b)
        bullet_items_html.append(
            f"""
            <div class="bullet-row">
              <div class="bullet-num">{idx}</div>
              <div class="bullet-text">{formatted}</div>
            </div>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
  <meta charset="UTF-8" />
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@500;700;900&display=swap');

    * {{
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }}
    html, body {{
      width: 1080px;
      height: 1440px;
      overflow: hidden;
      font-family: "Noto Sans TC", "PingFang TC", "SF Pro Rounded", "Hiragino Sans GB", "Heiti TC", "Noto Sans CJK TC", sans-serif;
      -webkit-font-smoothing: antialiased;
    }}
    .canvas {{
      width: 1080px;
      height: 1440px;
      padding: 36px 46px 32px 46px;
      background: linear-gradient(165deg, {style['bg_top']} 0%, {style['bg_bottom']} 100%);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      position: relative;
    }}
    /* 柔和背景點綴大圓光暈 */
    .bg-blob-1 {{
      position: absolute;
      top: -90px;
      right: -80px;
      width: 340px;
      height: 340px;
      border-radius: 50%;
      background: {style['accent_soft']};
      opacity: 0.72;
      z-index: 0;
    }}
    .bg-blob-2 {{
      position: absolute;
      bottom: -110px;
      left: -90px;
      width: 360px;
      height: 360px;
      border-radius: 50%;
      background: {style['accent_soft']};
      opacity: 0.55;
      z-index: 0;
    }}

    /* 頂部：可愛翻頁日曆徽章 + fu日常品牌與星期標籤 */
    .top-bar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      position: relative;
      z-index: 2;
    }}
    .calendar-badge {{
      width: 138px;
      background: #FFFFFF;
      border-radius: 26px;
      overflow: hidden;
      box-shadow: 0 10px 26px rgba(95, 75, 50, 0.10);
      border: 3px solid rgba(255, 255, 255, 0.9);
      text-align: center;
    }}
    .cal-top {{
      background: {style['cal_header']};
      color: #FFFFFF;
      font-size: 22px;
      font-weight: 700;
      padding: 8px 0 7px;
      letter-spacing: 2px;
    }}
    .cal-day {{
      font-size: 56px;
      font-weight: 900;
      color: #3A322C;
      line-height: 1.05;
      padding: 8px 0 2px;
    }}
    .cal-wk {{
      font-size: 20px;
      font-weight: 700;
      color: {style['accent']};
      padding-bottom: 10px;
      letter-spacing: 2px;
    }}

    .brand-col {{
      flex: 1;
      padding-left: 28px;
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 14px;
    }}
    .brand-pill {{
      display: inline-flex;
      align-items: center;
      gap: 10px;
      background: rgba(255, 255, 255, 0.92);
      color: #4A3E35;
      padding: 12px 26px;
      border-radius: 999px;
      font-size: 28px;
      font-weight: 900;
      letter-spacing: 1.5px;
      box-shadow: 0 6px 18px rgba(95, 75, 50, 0.08);
    }}
    .brand-dot {{
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: {style['accent']};
      display: inline-block;
    }}
    .theme-pill {{
      display: inline-flex;
      align-items: center;
      gap: 10px;
      background: {style['accent_soft']};
      color: {style['highlight_text']};
      padding: 12px 28px;
      border-radius: 999px;
      font-size: 30px;
      font-weight: 800;
      letter-spacing: 1px;
    }}

    /* 中央：大圓角滿版可愛風插圖畫框（固定不壓扁，確保圖文比例協調） */
    .art-frame {{
      position: relative;
      z-index: 2;
      flex-shrink: 0;
      width: 100%;
      height: 455px;
      border-radius: 36px;
      overflow: hidden;
      background: #FFF9EE;
      box-shadow: 0 18px 42px rgba(105, 82, 54, 0.12);
      border: 6px solid rgba(255, 255, 255, 0.92);
      margin: 16px 0;
    }}
    .art-img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}

    /* 下方：長輩友善暖白超大字卡片 */
    .info-card {{
      position: relative;
      z-index: 2;
      background: rgba(255, 255, 255, 0.96);
      border-radius: 38px;
      padding: 32px 36px 30px;
      box-shadow: 0 16px 36px rgba(105, 82, 54, 0.09);
      display: flex;
      flex-direction: column;
      gap: 22px;
    }}
    .card-title {{
      font-size: {title_font_px}px;
      font-weight: 900;
      color: #241E1A;
      line-height: 1.24;
      letter-spacing: 0.5px;
      text-align: center;
      text-wrap: balance;
      padding-bottom: 14px;
      border-bottom: 3px dashed {style['accent_soft']};
    }}

    .bullets {{
      display: flex;
      flex-direction: column;
      gap: 16px;
    }}
    .bullet-row {{
      display: flex;
      align-items: center;
      gap: 18px;
    }}
    .bullet-num {{
      flex-shrink: 0;
      width: 56px;
      height: 56px;
      border-radius: 50%;
      background: {style['accent']};
      color: #FFFFFF;
      font-size: 31px;
      font-weight: 900;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 6px 14px rgba(0, 0, 0, 0.10);
    }}
    .bullet-text {{
      font-size: {bullet_font_px}px;
      font-weight: 800;
      color: #241E1A;
      line-height: 1.30;
    }}
    .hl {{
      display: inline-block;
      background: {style['highlight_bg']};
      color: {style['highlight_text']};
      padding: 2px 12px;
      border-radius: 14px;
      font-weight: 900;
      margin: 0 2px;
    }}

    /* 最底部老人友善超大字重點區（免戴老花眼鏡一眼看清） */
    .action-bar {{
      background: {style['highlight_bg']};
      border: 4px solid {style['cal_header']};
      border-radius: 28px;
      padding: 18px 26px 20px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 8px;
      text-align: center;
    }}
    .action-label {{
      font-size: 28px;
      font-weight: 900;
      color: {style['accent']};
      letter-spacing: 2px;
    }}
    .action-main {{
      font-size: {tip_font_px}px;
      font-weight: 900;
      color: #241E1A;
      line-height: 1.28;
      text-wrap: balance;
    }}

    .footer {{
      position: relative;
      z-index: 2;
      text-align: center;
      font-size: 24px;
      font-weight: 700;
      color: #8A7E73;
      letter-spacing: 2px;
      padding-top: 10px;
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
          <span>fu日常 · 每日健康報</span>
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

    <div class="footer">fu日常 · 陪家人一起輕鬆保養每一天</div>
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
        # 1. 優先 Playwright（GitHub Actions 雲端標準流程）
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

        # 2. 本機備援：直接呼叫系統 Chrome / Chromium 無頭模式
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


def render_cute_health_card(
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
    """合成最終 1080x1440 (3:4) fu日常可愛風健康圖卡，回傳 (輸出路徑, 插畫來源)。"""
    art_data_uri: str | None = None
    art_source = "cute_svg_fallback"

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
        art_data_uri = generate_cloudflare_cute_art(scene_prompt, date_str)
        if art_data_uri:
            art_source = "cloudflare_flux_free_cloud"
            if save_raw_art_path and ";base64," in art_data_uri:
                raw_b64 = art_data_uri.split(";base64,", 1)[1]
                save_raw_art_path.parent.mkdir(parents=True, exist_ok=True)
                save_raw_art_path.write_bytes(base64.b64decode(raw_b64))

    html_content = build_card_html(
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
    out = ROOT_DIR / "cards" / "preview_cute_sample.png"
    path, src = render_cute_health_card(
        date_str="2026-12-08",
        weekday_idx=1,
        header="週二｜運動與肌肉",
        title="超慢跑喚醒細胞小馬達！",
        bullets=[
            "飯後原地【超慢跑 15 分鐘】穩血糖",
            "小步幅微微笑，【不喘不痛】護膝蓋",
            "溫豆漿搭【白藜蘆醇＋醋栗】補元氣",
        ],
        action_tip="今晚看電視時，輕鬆原地超慢跑 10 分鐘",
        scene_prompt="a cute chubby glowing golden mitochondrion wearing a pastel mint headband happily doing slow jogging on a sunny park path with a smiling warm soy milk cup",
        output_path=out,
    )
    print(f"Rendered: {path} (art_source={src})")
