#!/usr/bin/env python3
"""食品加工科高一｜0 元雲端 3:4 每日學習知識圖卡渲染引擎（不生成影片）。

全雲端 0 元架構：
  1. 雲端免費 AI 繪本插畫：呼叫 Cloudflare Workers AI 免費層
     （@cf/black-forest-labs/flux-1-schnell），依當日食品加工主題繪製無字可愛科普插畫。
  2. 雲端 Playwright HTML/CSS 排版：輸出 1080x1440 (3:4) 高清 PNG，
     包含翻頁日曆徽章、高一單元標籤、3 條關鍵詞高亮重點與底部「📌 考點速記」。
  3. 異常優雅兜底：若 Cloudflare 暫時限流，自動改用內建可愛「食品科學小實驗瓶與可頌」SVG 插畫。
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
if str(ROOT_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "scripts"))
from text_fit import calc_tip_font_size, calc_title_font_size  # noqa: E402

WEEKDAY_STYLES: dict[int, dict[str, str]] = {
    0: {
        "bg_top": "#F4F9FF",
        "bg_bottom": "#EEF5F0",
        "accent": "#3B7A9E",
        "accent_soft": "#DFEEF7",
        "highlight_bg": "#D9EEFA",
        "highlight_text": "#1E5678",
        "cal_header": "#4B8DB3",
        "emoji": "📦",
        "weekday_zh": "週一",
    },
    1: {
        "bg_top": "#F7FBF4",
        "bg_bottom": "#FFF9EC",
        "accent": "#4E8D6F",
        "accent_soft": "#E2F2E9",
        "highlight_bg": "#DCF2E5",
        "highlight_text": "#2A6B4D",
        "cal_header": "#5FA483",
        "emoji": "🥗",
        "weekday_zh": "週二",
    },
    2: {
        "bg_top": "#FFF9F0",
        "bg_bottom": "#FFF0E2",
        "accent": "#C9723B",
        "accent_soft": "#FCEAD9",
        "highlight_bg": "#FFE5CF",
        "highlight_text": "#9C4A1A",
        "cal_header": "#DB834B",
        "emoji": "🍞",
        "weekday_zh": "週三",
    },
    3: {
        "bg_top": "#F6F5FF",
        "bg_bottom": "#EEF4FA",
        "accent": "#6662A8",
        "accent_soft": "#E8E6FA",
        "highlight_bg": "#E4E1FA",
        "highlight_text": "#454087",
        "cal_header": "#7975BD",
        "emoji": "🔬",
        "weekday_zh": "週四",
    },
    4: {
        "bg_top": "#FFF6F6",
        "bg_bottom": "#F4F8F4",
        "accent": "#C25B68",
        "accent_soft": "#FAE4E7",
        "highlight_bg": "#FBE0E4",
        "highlight_text": "#993B47",
        "cal_header": "#D46D7A",
        "emoji": "🛡️",
        "weekday_zh": "週五",
    },
    5: {
        "bg_top": "#FFFBF0",
        "bg_bottom": "#F8F3E6",
        "accent": "#B48035",
        "accent_soft": "#F7ECD6",
        "highlight_bg": "#F8E8C8",
        "highlight_text": "#855A18",
        "cal_header": "#C79244",
        "emoji": "🏅",
        "weekday_zh": "週六",
    },
    6: {
        "bg_top": "#F4FBF9",
        "bg_bottom": "#F6F3FB",
        "accent": "#468989",
        "accent_soft": "#DFF1F0",
        "highlight_bg": "#D8EFEE",
        "highlight_text": "#276464",
        "cal_header": "#589D9D",
        "emoji": "📝",
        "weekday_zh": "週日",
    },
}

CUTE_ART_STYLES = [
    "Bright Japanese educational picture-book pastel watercolor illustration with clean soft outlines",
    "Warm Studio Ghibli inspired cozy gouache kitchen and science lab storybook illustration",
    "Charming modern Japanese food magazine kawaii flat watercolor and colored-pencil illustration",
    "Clean pastel editorial science-diagram storybook illustration with warm morning daylight",
]


def _pick_daily_art_style(date_str: str) -> str:
    seed = int(hashlib.sha256(f"food-study-{date_str}".encode("utf-8")).hexdigest()[:8], 16)
    return CUTE_ART_STYLES[seed % len(CUTE_ART_STYLES)]


def generate_cloudflare_food_art(scene_prompt: str, date_str: str) -> str | None:
    """呼叫 Cloudflare Workers AI 免費 Flux 模型生成無字食品科學插畫（回傳 data URI）。"""
    account_id = os.getenv("CF_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CF_API_TOKEN", "").strip()
    if not account_id or not api_token or requests is None:
        return None

    style_phrase = _pick_daily_art_style(date_str)
    full_prompt = (
        f"{style_phrase}, {scene_prompt}, "
        "clean cozy food science aesthetic, inviting bright daylight, warm cream pastel background, "
        "centered balanced wide 16:9 composition, crisp delightful details, "
        "strictly no text, no letters, no numbers, no labels, no watermark, no logos, no speech bubbles"
    )
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    payload = {"prompt": full_prompt, "steps": 4}
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=75)
        if resp.status_code != 200:
            print(f"⚠️ Cloudflare Flux 回傳 {resp.status_code}：{resp.text[:200]}", file=sys.stderr)
            return None

        ctype = resp.headers.get("Content-Type", "")
        if "application/json" in ctype:
            b64 = resp.json().get("result", {}).get("image")
            if b64:
                mime = "image/jpeg" if str(b64).startswith("/9j/") else "image/png"
                return f"data:{mime};base64,{b64}"
            return None
        if resp.content and len(resp.content) > 2000:
            b64 = base64.b64encode(resp.content).decode("ascii")
            mime = "image/png" if "png" in ctype else "image/jpeg"
            return f"data:{mime};base64,{b64}"
    except Exception as exc:
        print(f"⚠️ Cloudflare Flux 插畫生成異常，改用內建食品科普 SVG 兜底：{exc}", file=sys.stderr)
    return None


def _build_fallback_food_svg(style: dict[str, str]) -> str:
    accent = style["accent"]
    soft = style["accent_soft"]
    return f"""
    <svg viewBox="0 0 960 400" xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">
      <defs>
        <linearGradient id="sky" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="{style['bg_top']}"/>
          <stop offset="100%" stop-color="{soft}"/>
        </linearGradient>
      </defs>
      <rect width="960" height="400" rx="28" fill="url(#sky)"/>
      <circle cx="150" cy="95" r="56" fill="#FFE6A7" opacity="0.7"/>
      <circle cx="830" cy="310" r="80" fill="#FFFFFF" opacity="0.55"/>
      <!-- 可愛燒杯 -->
      <g transform="translate(260,110)">
        <rect x="35" y="15" width="90" height="22" rx="11" fill="#FFFFFF" stroke="{accent}" stroke-width="6"/>
        <path d="M50 37 L50 95 L12 195 Q4 218 28 218 L132 218 Q156 218 148 195 L110 95 L110 37 Z"
              fill="#FFFFFF" stroke="{accent}" stroke-width="6"/>
        <path d="M27 160 L133 160 L145 194 Q151 212 132 212 L28 212 Q9 212 15 194 Z"
              fill="{style['highlight_bg']}"/>
        <circle cx="62" cy="186" r="8" fill="{accent}" opacity="0.45"/>
        <circle cx="96" cy="178" r="6" fill="{accent}" opacity="0.35"/>
        <circle cx="64" cy="136" r="6" fill="#2E2620"/>
        <circle cx="96" cy="136" r="6" fill="#2E2620"/>
        <path d="M72 148 Q80 156 88 148" fill="none" stroke="#2E2620" stroke-width="4" stroke-linecap="round"/>
      </g>
      <!-- 可愛金黃吐司／麵包 -->
      <g transform="translate(520,125)">
        <path d="M35 65 Q10 30 55 12 Q115 -8 175 12 Q220 30 195 65 L195 178 Q195 202 170 202 L60 202 Q35 202 35 178 Z"
              fill="#F3B562" stroke="#9C5A21" stroke-width="6"/>
        <path d="M52 72 Q35 45 70 30 Q115 16 160 30 Q195 45 178 72 L178 168 Q178 184 160 184 L70 184 Q52 184 52 168 Z"
              fill="#FFF5DF"/>
        <circle cx="92" cy="112" r="7" fill="#4A2E14"/>
        <circle cx="138" cy="112" r="7" fill="#4A2E14"/>
        <path d="M106 126 Q115 136 124 126" fill="none" stroke="#4A2E14" stroke-width="4.5" stroke-linecap="round"/>
        <ellipse cx="76" cy="124" rx="10" ry="6" fill="#F6A5A5" opacity="0.7"/>
        <ellipse cx="154" cy="124" rx="10" ry="6" fill="#F6A5A5" opacity="0.7"/>
      </g>
    </svg>
    """


def _format_highlighted_text(raw_text: str) -> str:
    """將【關鍵詞】與常見溫度／數值自動包成柔和膠囊高亮。"""
    escaped = html.escape(raw_text.strip())
    escaped = re.sub(r"【([^】]+)】", r'<span class="hl">\1</span>', escaped)
    if '<span class="hl">' not in escaped:
        escaped = re.sub(
            r"(-?\d+(?:\.\d+)?(?:\s*[～\-–]\s*-?\d+(?:\.\d+)?)?\s*(?:°C|℃|%|分鐘|小時|秒|g|mg|kcal|Aw))",
            r'<span class="hl">\1</span>',
            escaped,
        )
    return escaped


def build_food_card_html(
    *,
    date_str: str,
    weekday_idx: int,
    header: str,
    unit: str,
    title: str,
    bullets: list[str],
    exam_tip: str,
    art_data_uri: str | None,
) -> str:
    style = WEEKDAY_STYLES[weekday_idx % 7]
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        month_label = f"{dt.month}月"
        day_label = f"{dt.day:02d}"
    except ValueError:
        month_label = "今日"
        day_label = "01"

    safe_header = html.escape(header)
    safe_unit = html.escape(unit) if unit else "高一核心單元"
    safe_title = html.escape(title)
    safe_tip = _format_highlighted_text(exam_tip)
    title_font_px = calc_title_font_size(title, base_size=48)
    tip_font_px = calc_tip_font_size(exam_tip, base_size=42)
    max_b_len = max((len(re.sub(r"[【】]", "", b).strip()) for b in bullets[:3]), default=14)
    bullet_font_px = 40 if max_b_len <= 18 else (36 if max_b_len <= 24 else 32)

    bullet_items_html = []
    for idx, b in enumerate(bullets[:3], start=1):
        bullet_items_html.append(
            f"""
            <div class="bullet-row">
              <div class="bullet-num">{idx}</div>
              <div class="bullet-text">{_format_highlighted_text(b)}</div>
            </div>
            """
        )

    art_block = (
        f'<img class="art-img" src="{art_data_uri}" alt="food science illustration" />'
        if art_data_uri
        else _build_fallback_food_svg(style)
    )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@500;700;900&display=swap');
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px;
      height: 1440px;
      overflow: hidden;
      font-family: "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif;
      background: linear-gradient(165deg, {style['bg_top']} 0%, {style['bg_bottom']} 100%);
      color: #241E1A;
    }}
    .canvas {{
      position: relative;
      width: 1080px;
      height: 1440px;
      padding: 36px 46px 28px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .bg-blob-1 {{
      position: absolute;
      top: -90px;
      right: -80px;
      width: 340px;
      height: 340px;
      border-radius: 50%;
      background: {style['accent_soft']};
      opacity: 0.65;
      z-index: 0;
    }}
    .bg-blob-2 {{
      position: absolute;
      bottom: 80px;
      left: -110px;
      width: 310px;
      height: 310px;
      border-radius: 50%;
      background: {style['accent_soft']};
      opacity: 0.5;
      z-index: 0;
    }}
    .top-bar {{
      position: relative;
      z-index: 2;
      display: flex;
      align-items: center;
      gap: 24px;
    }}
    .calendar-badge {{
      width: 130px;
      height: 142px;
      border-radius: 28px;
      background: #FFFFFF;
      box-shadow: 0 12px 26px rgba(36, 30, 26, 0.10);
      overflow: hidden;
      display: flex;
      flex-direction: column;
      align-items: center;
      flex-shrink: 0;
    }}
    .cal-top {{
      width: 100%;
      background: {style['cal_header']};
      color: #FFFFFF;
      font-size: 25px;
      font-weight: 900;
      text-align: center;
      padding: 7px 0;
      letter-spacing: 2px;
    }}
    .cal-day {{
      font-size: 56px;
      font-weight: 900;
      color: #241E1A;
      line-height: 1.05;
      margin-top: 6px;
    }}
    .cal-wk {{
      font-size: 22px;
      font-weight: 800;
      color: {style['accent']};
      margin-top: 2px;
    }}
    .brand-col {{
      display: flex;
      flex-direction: column;
      gap: 12px;
      flex: 1;
    }}
    .brand-pill {{
      display: inline-flex;
      align-items: center;
      gap: 12px;
      align-self: flex-start;
      background: rgba(255, 255, 255, 0.92);
      padding: 10px 24px;
      border-radius: 999px;
      box-shadow: 0 6px 18px rgba(36, 30, 26, 0.06);
      font-size: 28px;
      font-weight: 900;
      color: {style['accent']};
      letter-spacing: 1px;
    }}
    .brand-dot {{
      width: 15px;
      height: 15px;
      border-radius: 50%;
      background: {style['accent']};
    }}
    .theme-row {{
      display: flex;
      align-items: center;
      gap: 14px;
      flex-wrap: wrap;
    }}
    .theme-pill {{
      display: inline-flex;
      align-items: center;
      background: {style['accent']};
      color: #FFFFFF;
      padding: 10px 24px;
      border-radius: 20px;
      font-size: 30px;
      font-weight: 900;
      box-shadow: 0 8px 18px rgba(36, 30, 26, 0.12);
    }}
    .unit-pill {{
      display: inline-flex;
      align-items: center;
      background: #FFFFFF;
      border: 3px solid {style['accent_soft']};
      color: {style['highlight_text']};
      padding: 8px 20px;
      border-radius: 18px;
      font-size: 24px;
      font-weight: 800;
    }}
    .art-frame {{
      position: relative;
      z-index: 2;
      flex-shrink: 0;
      width: 100%;
      height: 365px;
      border-radius: 34px;
      overflow: hidden;
      background: #FFFFFF;
      box-shadow: 0 14px 32px rgba(36, 30, 26, 0.10);
      border: 6px solid rgba(255, 255, 255, 0.92);
    }}
    .art-img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}
    .info-card {{
      position: relative;
      z-index: 2;
      background: rgba(255, 255, 255, 0.96);
      border-radius: 36px;
      padding: 30px 34px 28px;
      box-shadow: 0 16px 36px rgba(36, 30, 26, 0.09);
      display: flex;
      flex-direction: column;
      gap: 20px;
    }}
    .card-title {{
      font-size: {title_font_px}px;
      font-weight: 900;
      color: #241E1A;
      line-height: 1.24;
      text-align: center;
      text-wrap: balance;
      padding-bottom: 14px;
      border-bottom: 3px dashed {style['accent_soft']};
    }}
    .bullets {{
      display: flex;
      flex-direction: column;
      gap: 18px;
    }}
    .bullet-row {{
      display: flex;
      align-items: flex-start;
      gap: 18px;
    }}
    .bullet-num {{
      flex-shrink: 0;
      width: 54px;
      height: 54px;
      border-radius: 50%;
      background: {style['accent']};
      color: #FFFFFF;
      font-size: 30px;
      font-weight: 900;
      display: flex;
      align-items: center;
      justify-content: center;
      margin-top: 4px;
      box-shadow: 0 6px 14px rgba(0, 0, 0, 0.10);
    }}
    .bullet-text {{
      font-size: {bullet_font_px}px;
      font-weight: 800;
      color: #241E1A;
      line-height: 1.34;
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
    .action-bar {{
      background: {style['highlight_bg']};
      border: 4px solid {style['cal_header']};
      border-radius: 26px;
      padding: 18px 24px 20px;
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
      color: #7D746B;
      letter-spacing: 2px;
      padding-top: 6px;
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
          <span>食品加工科 · 高一每日小知識</span>
        </div>
        <div class="theme-row">
          <div class="theme-pill">{style['emoji']} {safe_header}</div>
          <div class="unit-pill">{safe_unit}</div>
        </div>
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
        <div class="action-label">📌 考點速記</div>
        <div class="action-main">{safe_tip}</div>
      </div>
    </div>

    <div class="footer">108 課綱食品加工科 · 每天 1 分鐘累積專業底氣</div>
  </div>
</body>
</html>
"""


def render_html_to_png(html_content: str, output_path: Path) -> None:
    """使用 Playwright（雲端）或本機 Chrome 無頭模式渲染 1080x1440 PNG，完畢後立即刪除暫存 HTML。"""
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
            raise RuntimeError("找不到 Playwright 或 Chrome，無法渲染食品加工圖卡。")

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


def render_food_study_card(
    *,
    date_str: str,
    weekday_idx: int,
    header: str,
    unit: str,
    title: str,
    bullets: list[str],
    exam_tip: str,
    scene_prompt: str,
    output_path: Path,
) -> tuple[Path, str]:
    """合成 1080x1440 (3:4) 食品加工科每日小知識圖卡，回傳 (輸出路徑, 插畫來源)。"""
    art_data_uri = generate_cloudflare_food_art(scene_prompt, date_str)
    art_source = "cloudflare_flux_free_cloud" if art_data_uri else "food_science_svg_fallback"
    html_content = build_food_card_html(
        date_str=date_str,
        weekday_idx=weekday_idx,
        header=header,
        unit=unit,
        title=title,
        bullets=bullets,
        exam_tip=exam_tip,
        art_data_uri=art_data_uri,
    )
    render_html_to_png(html_content, output_path)
    return output_path, art_source
