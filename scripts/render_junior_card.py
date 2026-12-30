#!/usr/bin/env python3
"""國一（七年級）各科｜0 元雲端 3:4 每日學習知識圖卡渲染引擎（不生成影片）。"""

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
        "bg_top": "#FFF8F4",
        "bg_bottom": "#FBF1EA",
        "accent": "#B85D43",
        "accent_soft": "#F7E1D9",
        "highlight_bg": "#FCE3DA",
        "highlight_text": "#8C3B24",
        "cal_header": "#CA6E54",
        "emoji": "📖",
        "weekday_zh": "週一",
    },
    1: {
        "bg_top": "#F4F8FF",
        "bg_bottom": "#ECF2FB",
        "accent": "#466FA8",
        "accent_soft": "#DFEAFA",
        "highlight_bg": "#D9E7FA",
        "highlight_text": "#2A4E82",
        "cal_header": "#5881BA",
        "emoji": "🔤",
        "weekday_zh": "週二",
    },
    2: {
        "bg_top": "#F6F5FF",
        "bg_bottom": "#EFEFFA",
        "accent": "#6B5BA8",
        "accent_soft": "#E7E3FA",
        "highlight_bg": "#E3DEFA",
        "highlight_text": "#4B3B87",
        "cal_header": "#7E6EBD",
        "emoji": "📐",
        "weekday_zh": "週三",
    },
    3: {
        "bg_top": "#F3FBF6",
        "bg_bottom": "#ECF7F0",
        "accent": "#3E8B63",
        "accent_soft": "#DCF2E6",
        "highlight_bg": "#D5F0E1",
        "highlight_text": "#216642",
        "cal_header": "#509E75",
        "emoji": "🧬",
        "weekday_zh": "週四",
    },
    4: {
        "bg_top": "#FFFBF0",
        "bg_bottom": "#F8F2E2",
        "accent": "#B37E32",
        "accent_soft": "#F6E9CE",
        "highlight_bg": "#F8E6C2",
        "highlight_text": "#855714",
        "cal_header": "#C69042",
        "emoji": "🗺️",
        "weekday_zh": "週五",
    },
    5: {
        "bg_top": "#F2FAFA",
        "bg_bottom": "#EEF5F8",
        "accent": "#3C848C",
        "accent_soft": "#DBEFEF",
        "highlight_bg": "#D4ECEE",
        "highlight_text": "#206068",
        "cal_header": "#4E969E",
        "emoji": "⚖️",
        "weekday_zh": "週六",
    },
    6: {
        "bg_top": "#FFF6F8",
        "bg_bottom": "#F7F2FA",
        "accent": "#B85C7A",
        "accent_soft": "#F8E0E8",
        "highlight_bg": "#F9DCE6",
        "highlight_text": "#8C3955",
        "cal_header": "#CA6E8C",
        "emoji": "📝",
        "weekday_zh": "週日",
    },
}

CUTE_ART_STYLES = [
    "Bright Japanese educational picture-book pastel watercolor illustration with clean soft outlines",
    "Warm Studio Ghibli inspired cozy gouache study desk storybook illustration",
    "Charming modern Japanese stationery magazine kawaii flat watercolor and colored-pencil illustration",
    "Clean pastel editorial youth textbook illustration with warm bright daylight",
]


def _pick_daily_art_style(date_str: str) -> str:
    seed = int(hashlib.sha256(f"junior-study-{date_str}".encode("utf-8")).hexdigest()[:8], 16)
    return CUTE_ART_STYLES[seed % len(CUTE_ART_STYLES)]


def generate_cloudflare_junior_art(scene_prompt: str, date_str: str) -> str | None:
    account_id = os.getenv("CF_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CF_API_TOKEN", "").strip()
    if not account_id or not api_token or requests is None:
        return None

    style_phrase = _pick_daily_art_style(date_str)
    full_prompt = (
        f"{style_phrase}, {scene_prompt}, "
        "cheerful tidy junior high school study aesthetic, bright pastel cream tones, "
        "centered balanced wide 16:9 composition, crisp delightful details, "
        "strictly no text, no letters, no numbers, no Chinese characters, no watermark, no logos, no speech bubbles"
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
        print(f"⚠️ Cloudflare Flux 插畫異常，改用內建 SVG 兜底：{exc}", file=sys.stderr)
    return None


def _build_fallback_junior_svg(style: dict[str, str]) -> str:
    accent = style["accent"]
    soft = style["accent_soft"]
    return f"""
    <svg viewBox="0 0 960 400" xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">
      <defs>
        <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="{style['bg_top']}"/>
          <stop offset="100%" stop-color="{soft}"/>
        </linearGradient>
      </defs>
      <rect width="960" height="400" rx="28" fill="url(#bg)"/>
      <circle cx="145" cy="95" r="56" fill="#FFE8A3" opacity="0.72"/>
      <circle cx="820" cy="300" r="76" fill="#FFFFFF" opacity="0.55"/>
      <!-- 可愛攤開筆記本 -->
      <g transform="translate(260,95)">
        <rect x="0" y="30" width="210" height="190" rx="18" fill="#FFFFFF" stroke="{accent}" stroke-width="6"/>
        <rect x="210" y="30" width="210" height="190" rx="18" fill="#FFFFFF" stroke="{accent}" stroke-width="6"/>
        <line x1="34" y1="84" x2="176" y2="84" stroke="{soft}" stroke-width="10" stroke-linecap="round"/>
        <line x1="34" y1="122" x2="156" y2="122" stroke="{soft}" stroke-width="10" stroke-linecap="round"/>
        <line x1="34" y1="160" x2="172" y2="160" stroke="{soft}" stroke-width="10" stroke-linecap="round"/>
        <circle cx="315" cy="115" r="44" fill="{style['highlight_bg']}"/>
        <circle cx="298" cy="108" r="6" fill="#2E2620"/>
        <circle cx="332" cy="108" r="6" fill="#2E2620"/>
        <path d="M306 126 Q315 135 324 126" fill="none" stroke="#2E2620" stroke-width="4.5" stroke-linecap="round"/>
      </g>
    </svg>
    """


def _format_highlighted_text(raw_text: str) -> str:
    escaped = html.escape(raw_text.strip())
    escaped = re.sub(r"【([^】]+)】", r'<span class="hl">\1</span>', escaped)
    return escaped


def build_junior_card_html(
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
    safe_unit = html.escape(unit) if unit else "國一核心單元"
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
        f'<img class="art-img" src="{art_data_uri}" alt="junior high study illustration" />'
        if art_data_uri
        else _build_fallback_junior_svg(style)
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
          <span>國一全科 · 每日知識圖卡</span>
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
        <div class="action-label">📌 段考必背口訣</div>
        <div class="action-main">{safe_tip}</div>
      </div>
    </div>

    <div class="footer">108 課綱國一全科 · 每天 1 分鐘穩紮會考底氣</div>
  </div>
</body>
</html>
"""


def render_html_to_png(html_content: str, output_path: Path) -> None:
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
            raise RuntimeError("找不到 Playwright 或 Chrome，無法渲染國一圖卡。")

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


def render_junior_study_card(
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
    art_data_uri = generate_cloudflare_junior_art(scene_prompt, date_str)
    art_source = "cloudflare_flux_free_cloud" if art_data_uri else "junior_study_svg_fallback"
    html_content = build_junior_card_html(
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
