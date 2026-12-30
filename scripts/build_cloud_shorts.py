#!/usr/bin/env python3
"""fu日常｜100% 0 元全雲端 9:16 台灣軟萌童音微動 Shorts 生成器（GitHub Actions / macOS 跨平台）。

工作流程：
  1. 讀取當日 data/latest_payload.json 與共用無字可愛插畫 data/latest_raw_art.jpg。
  2. 使用 Cloudflare 免費 70B 大模型將當日重點改寫為 4 段溫柔親切的台灣口語旁白（約 25～32 秒）。
  3. 使用鎖定的『台灣曉臻・軟萌小小朋友童音』（edge-tts zh-TW-HsiaoChenNeural, +42Hz, +5%）合成旁白，
     疊加 NumPy 合成的暖陽五聲音階治癒配樂。
  4. 透過 Playwright（雲端 Chromium）渲染 4 張鎖定樣式 1080×1920 老人友善超大字 UI 底板（含 46px 同步大字幕）。
  5. 以 30fps 逐幀合成微動繪本插畫（呼吸緩推＋柔和律動＋飄升暖金星光＋愛心熱氣＋底部進度條），
     透過 imageio-ffmpeg 輸出 data/latest_shorts.mp4（供自動上傳至 fu日常 YouTube Shorts）。
"""

from __future__ import annotations

import asyncio
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import edge_tts
import imageio_ffmpeg
import numpy as np
import requests
import soundfile as sf
from PIL import Image, ImageDraw

ROOT_DIR = Path(__file__).resolve().parent.parent
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_payload.json"
RAW_ART_PATH = ROOT_DIR / "data" / "latest_raw_art.jpg"
OUT_MP4_PATH = ROOT_DIR / "data" / "latest_shorts.mp4"
PDCA_OVERRIDES_PATH = ROOT_DIR / "prompts" / "pdca_overrides.json"

sys.path.insert(0, str(ROOT_DIR / "scripts"))
from render_health_card import WEEKDAY_STYLES, build_cute_fallback_svg, format_bullet_with_highlight  # noqa: E402

LOCKED_EDGE_VOICE = os.getenv("FU_EDGE_VOICE", "zh-TW-HsiaoChenNeural")
LOCKED_EDGE_PITCH = os.getenv("FU_EDGE_PITCH", "+42Hz")
LOCKED_EDGE_RATE = os.getenv("FU_EDGE_RATE", "+5%")
CF_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

ART_BOX = (56, 254, 1024, 854)  # 寬 968, 高 600


def build_default_beats(payload: dict[str, Any]) -> list[dict[str, str]]:
    title = str(payload.get("title") or "每日健康保養").strip()
    weekday = str(payload.get("weekday") or "今天").strip()
    meta = payload.get("card_meta") or {}
    bullets = [re.sub(r"[【】]", "", str(b)).strip() for b in (meta.get("bullets") or []) if str(b).strip()]
    while len(bullets) < 3:
        bullets.append("養成溫和日常好習慣")
    action_tip = str(meta.get("action_tip") or "今天一起輕鬆保養身體").strip()
    return [
        {
            "subtitle": f"你知道嗎？{title}",
            "speech": f"你知道嗎？{title}！這件事九成的人平常都沒注意到，今天 30 秒講清楚！",
        },
        {
            "subtitle": f"關鍵發現：{bullets[0]}",
            "speech": f"第一個關鍵，{bullets[0]}，每天微調一點點，身體感覺真的差很多！",
        },
        {
            "subtitle": f"背後原理：{bullets[1]}",
            "speech": f"為什麼會這樣？因為{bullets[1]}，懂得這個原理，保養起來最省力！",
        },
        {
            "subtitle": f"留言 1 想試、2 已在做",
            "speech": f"今天試著{action_tip}！你平常有做嗎？留言 1 有、2 沒有，我是福日常，明天見！",
        },
    ]


def generate_cloud_narration_beats(payload: dict[str, Any]) -> list[dict[str, str]]:
    """優先直接複用主腳本單次整包產生的 4 段 30 秒旁白（0 額外 Neurons）；無現成旁白時才呼叫 Cloudflare 70B。"""
    prebuilt = payload.get("shorts_beats") or []
    if isinstance(prebuilt, list) and len(prebuilt) == 4:
        valid = [
            {"subtitle": str(x.get("subtitle") or "").strip(), "speech": str(x.get("speech") or "").strip()}
            for x in prebuilt
            if isinstance(x, dict) and len(str(x.get("speech") or "").strip()) >= 16
        ]
        if len(valid) == 4:
            total_chars = sum(len(x["speech"]) for x in valid)
            print(f"✅ 直接複用主腳本單次整包 Shorts 旁白（共 {total_chars} 字，節省 1 次 70B 呼叫）！", flush=True)
            return valid

    defaults = build_default_beats(payload)
    acc = os.getenv("CF_ACCOUNT_ID", "").strip()
    tok = os.getenv("CF_API_TOKEN", "").strip()
    if not acc or not tok:
        return defaults

    meta = payload.get("card_meta") or {}
    deep_dive = str(payload.get("deep_dive_text") or "").strip()
    overrides: dict[str, Any] = {}
    if PDCA_OVERRIDES_PATH.exists():
        try:
            overrides = json.loads(PDCA_OVERRIDES_PATH.read_text(encoding="utf-8"))
        except Exception:
            overrides = {}
    char_cfg = overrides.get("shorts_target_chars") or {}
    min_chars = max(120, min(160, int(char_cfg.get("min", 135))))
    max_chars = max(min_chars + 15, min(180, int(char_cfg.get("max", 155))))
    hook_styles = overrides.get("preferred_hook_styles") or []
    avoid_phrases = overrides.get("avoid_phrases") or []
    pdca_hint = ""
    if hook_styles:
        pdca_hint += "\n【每週 PDCA 驗證有效開場風格】：\n" + "\n".join(f"- {h}" for h in hook_styles[:4])
    if avoid_phrases:
        pdca_hint += "\n【禁用詞】：" + "、".join(str(p) for p in avoid_phrases[:10])

    prompt = f"""你是台灣高流量健康短影音頻道「fu日常」的可愛小朋友科普編劇。
請根據以下今日健康報與深度解析，寫出 **4 段、總長精準約 28～33 秒** 的高完播率迷你健康科普旁白（**4 段口語稿合計嚴格控制在 {min_chars}～{max_chars} 字之間，每段約 32～40 字**；全程道地台灣繁體中文，語氣活潑暖甜像小孫女分享驚人健康新知，4 段層層推進、**絕對不要在不同段重複同一句話或同一組數字**！）。{pdca_hint}

【YouTube Shorts 衝流量鐵則（務必嚴格遵守）】
1. **第 1 秒直拋爆點（嚴禁開場打招呼）**：Beat 0 **絕對不要說「早安」「大家好」或「這裡是福日常」**（品牌名稱畫面右上角一直都有，前 2 秒打招呼會害陌生觀眾直接划走！），第一句直接丟出反常識事實、警示提醒或具體研究數字。
2. **結尾 1 秒數字投票破零留言**：Beat 3 結尾不要問開放大問題（長輩懶得打字），必須設計一個與今日主題相關的 **「留言 1 …、2 …」二選一數字投票**，最後用極短 5～7 字署名收尾（例如：「我是福日常，明天見！」）。

嚴格只輸出純 JSON 陣列（不要加 ```json 或任何解釋）：
[
  {{"subtitle": "14字內反常識鉤子大字幕", "speech": "第1段（32～38字）：第1秒直接拋出反常識痛點、警示或具體數字（絕不先說早安或自我介紹），3秒內留住陌生觀眾"}},
  {{"subtitle": "重點①14字內發現大字幕", "speech": "第2段（32～40字）：承接上一段（不重複上段數字），補充這項研究觀察到的對象、具體發現或生活關聯"}},
  {{"subtitle": "重點②14字內原理大字幕", "speech": "第3段（34～40字）：用一個簡單生活比喻講清楚身體為什麼會這樣運作，讓長輩一聽就懂"}},
  {{"subtitle": "留言1〇〇、2〇〇（14字內）", "speech": "第4段（34～40字）：給出1個具體做法後，立刻接「你平常會〇〇嗎？留言 1 會、2 不會！我是福日常，明天見！」"}}
]

今日資訊：
星期：{payload.get('weekday', '')}
主題：{payload.get('tag', '')}
主標：{payload.get('title', '')}
圖卡三條重點：{json.dumps(meta.get('bullets', []), ensure_ascii=False)}
今日小行動：{meta.get('action_tip', '')}
LINE 版型 B 早安報：
{payload.get('article_text', '')[:900]}

完整深度解析（可挑選具體數據與比喻融入旁白）：
{deep_dive[:1200]}
"""
    try:
        url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{CF_TEXT_MODEL}"
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            json={"messages": [{"role": "user", "content": prompt}], "max_tokens": 1200},
            timeout=50,
        )
        r.raise_for_status()
        res = r.json().get("result", {})
        raw = ""
        if isinstance(res, dict):
            choices = res.get("choices")
            if isinstance(choices, list) and choices:
                raw = str(choices[0].get("message", {}).get("content", ""))
            elif res.get("response"):
                raw = str(res["response"])
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r"\[[\s\S]*\]", raw)
            parsed = json.loads(m.group(0)) if m else None
        if isinstance(parsed, list) and len(parsed) == 4:
            cleaned = []
            for idx, item in enumerate(parsed):
                sub = str(item.get("subtitle") or defaults[idx]["subtitle"]).strip()
                sp = str(item.get("speech") or defaults[idx]["speech"]).strip()
                for src, dst in [
                    ("小貼士", "小撇步"),
                    ("質量", "品質"),
                    ("氧化應激", "氧化壓力"),
                    ("炎症", "發炎"),
                    ("抗炎", "抗發炎"),
                    ("通過", "透過"),
                    ("補充劑", "保健品"),
                ]:
                    sub = sub.replace(src, dst)
                    sp = sp.replace(src, dst)
                sub = sub.strip()
                if len(sub) > 22:
                    for sep in ("！", "？", "。", "，", "、", " "):
                        cut = sub.rfind(sep, 0, 23)
                        if cut >= 10:
                            sub = sub[: cut + (1 if sep in {"！", "？"} else 0)].rstrip("，、 ")
                            break
                if len(sp) >= 16:
                    cleaned.append({"subtitle": sub, "speech": sp})
            if len(cleaned) == 4:
                total_chars = sum(len(x["speech"]) for x in cleaned)
                print(f"✅ 已透過 Cloudflare 免費 70B 大模型產生 4 段 30 秒級台灣童音科普旁白（共 {total_chars} 字）！", flush=True)
                return cleaned
    except Exception as exc:
        print(f"⚠️ 雲端旁白潤飾回退預設稿：{exc}", file=sys.stderr)
    return defaults


def normalize_for_tw_tts(text_tc: str) -> str:
    s = text_tc.replace("fu日常", "福日常").replace("FU日常", "福日常").replace("Fu日常", "福日常")
    s = s.replace("【", "").replace("】", "").replace("＋", "和").replace("+", "和")
    return s.strip()


async def _edge_save(text: str, mp3_path: Path) -> None:
    comm = edge_tts.Communicate(
        text,
        voice=LOCKED_EDGE_VOICE,
        pitch=LOCKED_EDGE_PITCH,
        rate=LOCKED_EDGE_RATE,
    )
    await comm.save(str(mp3_path))


def synthesize_tw_child_wav(text_tc: str, out_wav: Path) -> tuple[np.ndarray, int]:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    speak = normalize_for_tw_tts(text_tc)
    tmp_mp3 = out_wav.with_suffix(".mp3")
    asyncio.run(_edge_save(speak, tmp_mp3))

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run(
        [ffmpeg_exe, "-y", "-i", str(tmp_mp3), "-ar", "24000", "-ac", "1", str(out_wav)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=25,
    )
    tmp_mp3.unlink(missing_ok=True)

    samples, sr = sf.read(str(out_wav), dtype="float32")
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    nz = np.where(np.abs(samples) > 0.012)[0]
    if len(nz) > 0:
        pad = int(0.08 * sr)
        samples = samples[max(0, nz[0] - pad) : min(len(samples), nz[-1] + pad)]
    peak = float(np.max(np.abs(samples))) if len(samples) > 0 else 1.0
    if peak > 1e-5:
        samples = samples * (0.88 / peak)
    sf.write(str(out_wav), samples, sr)
    return samples, int(sr)


def generate_warm_morning_bgm(duration_sec: float, sr: int = 24000) -> np.ndarray:
    n = int(duration_sec * sr)
    t = np.linspace(0, duration_sec, n, endpoint=False, dtype=np.float32)
    mix = np.zeros(n, dtype=np.float32)
    chords = [
        [261.63, 329.63, 392.00, 523.25],
        [220.00, 261.63, 329.63, 440.00],
        [174.61, 261.63, 349.23, 440.00],
        [196.00, 293.66, 392.00, 493.88],
    ]
    step_sec = 0.60
    for i in range(int(duration_sec / step_sec) + 1):
        chord = chords[(i // 4) % len(chords)]
        freq = chord[i % 4]
        start = int(i * step_sec * sr)
        note_len = int(min(1.4, duration_sec - i * step_sec) * sr)
        if note_len <= 0 or start >= n:
            break
        nt = np.linspace(0, note_len / sr, note_len, endpoint=False, dtype=np.float32)
        env = (1.0 - np.exp(-nt * 38.0)) * np.exp(-nt * 2.6)
        tone = (
            0.70 * np.sin(2 * np.pi * freq * nt)
            + 0.22 * np.sin(2 * np.pi * freq * 2.0 * nt) * np.exp(-nt * 4.5)
            + 0.08 * np.sin(2 * np.pi * freq * 3.0 * nt) * np.exp(-nt * 6.5)
        )
        end = min(n, start + note_len)
        mix[start:end] += (tone * env)[: end - start] * 0.24

    pad_env = np.minimum(1.0, t / 1.5) * np.minimum(1.0, np.maximum(0.0, (duration_sec - t) / 1.5))
    mix += (
        0.10 * np.sin(2 * np.pi * 130.81 * t)
        + 0.07 * np.sin(2 * np.pi * 196.00 * t)
        + 0.05 * np.sin(2 * np.pi * 261.63 * t)
    ) * pad_env
    peak = float(np.max(np.abs(mix))) if n > 0 else 1.0
    if peak > 1e-5:
        mix = mix * (0.14 / peak)
    return mix


def build_shorts_ui_html(
    *,
    date_str: str,
    weekday_idx: int,
    header: str,
    title: str,
    bullets: list[str],
    action_tip: str,
    active_beat: int,
    subtitle_text: str,
) -> str:
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    style = WEEKDAY_STYLES.get(weekday_idx, WEEKDAY_STYLES[1])
    safe_header = html.escape(header.replace("・", " · ").strip())
    clean_title = title.replace("・", " · ").strip()
    clean_tip = action_tip.replace("・", " · ").strip()
    clean_sub = subtitle_text.strip()
    safe_title = html.escape(clean_title)
    safe_tip = html.escape(clean_tip)
    safe_sub = html.escape(clean_sub)

    t_len = len(clean_title)
    title_font_px = 52 if t_len <= 14 else (46 if t_len <= 17 else (41 if t_len <= 21 else 36))
    max_b_len = max((len(re.sub(r"[【】]", "", b).strip()) for b in bullets[:3]), default=14)
    bullet_font_px = 42 if max_b_len <= 17 else (37 if max_b_len <= 23 else 33)
    tip_len = len(clean_tip)
    tip_font_px = 44 if tip_len <= 17 else (38 if tip_len <= 22 else 34)
    sub_len = len(clean_sub)
    sub_font_px = 46 if sub_len <= 15 else (40 if sub_len <= 20 else 36)

    bullet_html_list = []
    for idx, b in enumerate(bullets[:3], start=1):
        formatted = format_bullet_with_highlight(b)
        is_active = active_beat == idx
        is_dim = active_beat in {1, 2, 3} and active_beat != idx
        cls = "bullet-row active" if is_active else ("bullet-row dim" if is_dim else "bullet-row")
        bullet_html_list.append(
            f'<div class="{cls}"><div class="bullet-num">{idx}</div><div class="bullet-text">{formatted}</div></div>'
        )
    action_cls = "action-bar active" if active_beat == 3 else "action-bar"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
  <meta charset="UTF-8" />
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@500;700;900&display=swap');
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px; height: 1920px; overflow: hidden;
      font-family: "Noto Sans TC", "PingFang TC", "SF Pro Rounded", "Heiti TC", sans-serif;
      -webkit-font-smoothing: antialiased;
    }}
    .canvas {{
      width: 1080px; height: 1920px; padding: 54px 52px 50px 52px;
      background: linear-gradient(168deg, {style['bg_top']} 0%, {style['bg_bottom']} 100%);
      position: relative; display: flex; flex-direction: column;
    }}
    .bg-blob-1 {{
      position: absolute; top: -80px; right: -80px; width: 360px; height: 360px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.72; z-index: 0;
    }}
    .bg-blob-2 {{
      position: absolute; bottom: -100px; left: -90px; width: 380px; height: 380px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.55; z-index: 0;
    }}
    .top-bar {{ display: flex; align-items: center; justify-content: space-between; position: relative; z-index: 2; height: 170px; }}
    .calendar-badge {{
      width: 146px; background: #FFFFFF; border-radius: 28px; overflow: hidden;
      box-shadow: 0 12px 28px rgba(95, 75, 50, 0.11); border: 3px solid rgba(255,255,255,0.95); text-align: center;
    }}
    .cal-top {{ background: {style['cal_header']}; color: #FFFFFF; font-size: 23px; font-weight: 700; padding: 9px 0 8px; letter-spacing: 2px; }}
    .cal-day {{ font-size: 60px; font-weight: 900; color: #3A322C; line-height: 1.05; padding: 8px 0 2px; }}
    .cal-wk {{ font-size: 21px; font-weight: 700; color: {style['accent']}; padding-bottom: 10px; letter-spacing: 2px; }}
    .brand-col {{ flex: 1; padding-left: 28px; display: flex; flex-direction: column; align-items: flex-end; gap: 16px; }}
    .brand-pill {{
      display: inline-flex; align-items: center; gap: 11px; background: rgba(255,255,255,0.94); color: #4A3E35;
      padding: 13px 28px; border-radius: 999px; font-size: 30px; font-weight: 900; letter-spacing: 1.5px;
      box-shadow: 0 6px 18px rgba(95,75,50,0.08);
    }}
    .brand-dot {{ width: 15px; height: 15px; border-radius: 50%; background: {style['accent']}; display: inline-block; }}
    .theme-pill {{
      display: inline-flex; align-items: center; gap: 10px; background: {style['accent_soft']}; color: {style['highlight_text']};
      padding: 13px 30px; border-radius: 999px; font-size: 31px; font-weight: 800; letter-spacing: 1px;
    }}
    .art-slot {{
      position: relative; z-index: 2; flex-shrink: 0; width: 976px; height: 612px; margin: 22px auto 22px;
      border-radius: 42px; background: #FFF9EE; border: 6px solid rgba(255,255,255,0.96);
      box-shadow: 0 20px 46px rgba(105,82,54,0.13);
    }}
    .info-card {{
      position: relative; z-index: 2; background: rgba(255,255,255,0.96); border-radius: 40px;
      padding: 32px 36px 28px; box-shadow: 0 16px 36px rgba(105,82,54,0.09);
      display: flex; flex-direction: column; gap: 16px;
    }}
    .card-title {{
      font-size: {title_font_px}px; font-weight: 900; color: #241E1A; line-height: 1.24; text-align: center;
      text-wrap: balance; padding-bottom: 14px; border-bottom: 3px dashed {style['accent_soft']};
    }}
    .bullets {{ display: flex; flex-direction: column; gap: 12px; }}
    .bullet-row {{ display: flex; align-items: center; gap: 18px; padding: 12px 16px; border-radius: 24px; border: 3px solid transparent; }}
    .bullet-row.active {{ background: #FFF7EE; border-color: {style['cal_header']}; box-shadow: 0 8px 20px rgba(217,117,67,0.14); }}
    .bullet-row.dim {{ opacity: 0.48; }}
    .bullet-num {{
      flex-shrink: 0; width: 56px; height: 56px; border-radius: 50%; background: {style['accent']}; color: #FFFFFF;
      font-size: 31px; font-weight: 900; display: flex; align-items: center; justify-content: center;
    }}
    .bullet-text {{ font-size: {bullet_font_px}px; font-weight: 800; color: #241E1A; line-height: 1.3; }}
    .hl {{
      display: inline-block; background: {style['highlight_bg']}; color: {style['highlight_text']};
      padding: 2px 12px; border-radius: 14px; font-weight: 900; margin: 0 2px;
    }}
    .action-bar {{
      background: {style['highlight_bg']}; border-radius: 28px; padding: 16px 24px 18px; text-align: center;
      border: 4px solid {style['cal_header']}; display: flex; flex-direction: column; gap: 6px;
    }}
    .action-bar.active {{ border-color: {style['accent']}; box-shadow: 0 10px 24px rgba(217,117,67,0.22); }}
    .action-label {{ font-size: 27px; font-weight: 900; color: {style['accent']}; letter-spacing: 2px; }}
    .action-main {{ font-size: {tip_font_px}px; font-weight: 900; color: #241E1A; line-height: 1.26; text-wrap: balance; }}
    .subtitle-pill {{
      position: relative; z-index: 2; margin-top: 20px; background: rgba(42,34,28,0.92); color: #FFFDF8;
      border-radius: 30px; padding: 22px 30px; text-align: center; font-size: {sub_font_px}px; font-weight: 900;
      letter-spacing: 1px; line-height: 1.32; text-wrap: balance; box-shadow: 0 14px 30px rgba(42,34,28,0.22);
    }}
    .footer {{
      position: relative; z-index: 2; margin-top: auto; text-align: center;
      font-size: 24px; font-weight: 700; color: #8A7E73; letter-spacing: 2px; padding-top: 14px;
    }}
  </style>
</head>
<body>
  <div class="canvas">
    <div class="bg-blob-1"></div>
    <div class="bg-blob-2"></div>
    <div class="top-bar">
      <div class="calendar-badge">
        <div class="cal-top">{dt.month}月</div>
        <div class="cal-day">{dt.day:02d}</div>
        <div class="cal-wk">{style['weekday_zh']}</div>
      </div>
      <div class="brand-col">
        <div class="brand-pill"><span class="brand-dot"></span><span>fu日常 · 每日健康報</span></div>
        <div class="theme-pill">{style['emoji']} {safe_header}</div>
      </div>
    </div>
    <div class="art-slot"></div>
    <div class="info-card">
      <div class="card-title">{safe_title}</div>
      <div class="bullets">{''.join(bullet_html_list)}</div>
      <div class="{action_cls}">
        <div class="action-label">💛 今日小行動</div>
        <div class="action-main">{safe_tip}</div>
      </div>
    </div>
    <div class="subtitle-pill">{safe_sub}</div>
    <div class="footer">fu日常 · 陪家人一起輕鬆保養每一天</div>
  </div>
</body>
</html>"""


def render_html_batch_to_pngs(html_list: list[str], out_paths: list[Path], viewport: tuple[int, int]) -> None:
    """用 Playwright（雲端）或本機 Chrome 批次截圖 HTML，單次啟動瀏覽器速度最快。"""
    tmp_files: list[Path] = []
    try:
        for h in html_list:
            with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tmp:
                tmp.write(h)
                tmp_files.append(Path(tmp.name))

        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": viewport[0], "height": viewport[1]}, device_scale_factor=1)
                for src_html, dst_png in zip(tmp_files, out_paths):
                    page.goto(src_html.as_uri(), wait_until="networkidle")
                    page.evaluate("() => document.fonts.ready")
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(dst_png), full_page=False)
                browser.close()
            return
        except ImportError:
            pass

        chrome_bin = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        for src_html, dst_png in zip(tmp_files, out_paths):
            subprocess.run(
                [
                    chrome_bin,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--hide-scrollbars",
                    f"--window-size={viewport[0]},{viewport[1]}",
                    "--force-device-scale-factor=1",
                    f"--screenshot={dst_png}",
                    src_html.as_uri(),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
    finally:
        for f in tmp_files:
            f.unlink(missing_ok=True)


def build_rounded_mask(width: int, height: int, radius: int = 36) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle([(0, 0), (width - 1, height - 1)], radius=radius, fill=255)
    return mask


def draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, alpha: int, color: tuple[int, int, int]) -> None:
    if alpha <= 4 or r <= 1:
        return
    pts = [
        (cx, cy - r), (cx + r * 0.28, cy - r * 0.28),
        (cx + r, cy), (cx + r * 0.28, cy + r * 0.28),
        (cx, cy + r), (cx - r * 0.28, cy + r * 0.28),
        (cx - r, cy), (cx - r * 0.28, cy - r * 0.28),
    ]
    draw.polygon(pts, fill=(*color, alpha))


def draw_heart(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, alpha: int) -> None:
    if alpha <= 5 or size <= 2:
        return
    r = size * 0.5
    fill = (242, 134, 122, alpha)
    draw.ellipse([(cx - size, cy - r), (cx, cy + r)], fill=fill)
    draw.ellipse([(cx, cy - r), (cx + size, cy + r)], fill=fill)
    draw.polygon([(cx - size * 0.96, cy + r * 0.15), (cx + size * 0.96, cy + r * 0.15), (cx, cy + size * 1.15)], fill=fill)


def compose_animated_art_crop(
    art_rgb: Image.Image, target_w: int, target_h: int, t_sec: float, total_sec: float
) -> Image.Image:
    progress = t_sec / max(total_sec, 0.01)
    zoom = 1.03 + 0.08 * (0.5 - 0.5 * math.cos(math.pi * progress))
    bob_y = math.sin(2.0 * math.pi * 2.0 * t_sec) * 4.2
    sway_x = math.sin(2.0 * math.pi * 0.45 * t_sec) * 6.0

    src_w, src_h = art_rgb.size
    base_scale = max(target_w / src_w, target_h / src_h) * zoom
    crop_w = target_w / base_scale
    crop_h = target_h / base_scale
    cx = src_w * 0.5 + sway_x / base_scale
    cy = src_h * 0.5 + bob_y / base_scale

    x0 = max(0.0, min(src_w - crop_w, cx - crop_w * 0.5))
    y0 = max(0.0, min(src_h - crop_h, cy - crop_h * 0.5))
    frame = art_rgb.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize(
        (target_w, target_h), Image.Resampling.BILINEAR
    ).convert("RGBA")

    overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    sparkle_specs = [
        (0.14, 0.85, 0.09, 13, 0.0, (255, 224, 128)),
        (0.24, 0.72, 0.07, 10, 1.3, (255, 240, 175)),
        (0.32, 0.40, 0.05, 14, 2.2, (255, 214, 102)),
        (0.66, 0.36, 0.06, 15, 0.8, (255, 216, 106)),
        (0.74, 0.58, 0.08, 11, 2.9, (255, 236, 165)),
        (0.86, 0.44, 0.07, 12, 1.8, (255, 224, 128)),
        (0.42, 0.24, 0.04, 11, 4.1, (255, 226, 130)),
        (0.58, 0.22, 0.05, 13, 0.4, (255, 214, 102)),
    ]
    for sx, sy0, speed, radius, phase, col in sparkle_specs:
        cycle = (t_sec * speed + phase * 0.17) % 1.0
        px = sx * target_w + math.sin(t_sec * 1.4 + phase) * 14
        py = (sy0 - cycle * 0.45) * target_h
        twinkle = 0.5 + 0.5 * math.sin(t_sec * 3.8 + phase * 2.1)
        fade = math.sin(math.pi * cycle)
        alpha = int(210 * fade * (0.45 + 0.55 * twinkle))
        draw_star(odraw, px, py, radius * (0.75 + 0.35 * twinkle), alpha, col)

    for i in range(2):
        c = (t_sec * 0.32 + i * 0.5) % 1.0
        hx = target_w * (0.78 if i == 0 else 0.22) + math.sin(c * math.pi * 2.5 + i) * 14
        hy = target_h * 0.68 - c * 140
        h_alpha = int(185 * math.sin(math.pi * c))
        draw_heart(odraw, hx, hy, 7 + c * 4, h_alpha)

    return Image.alpha_composite(frame, overlay).convert("RGB")


def _load_local_env() -> None:
    env_file = ROOT_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def main() -> None:
    _load_local_env()
    if not PAYLOAD_PATH.exists():
        print("找不到 data/latest_payload.json，略過短片生成。")
        return
    payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
    if payload.get("skipped"):
        print("今日標記為略過，不生成短片。")
        return

    date_str = str(payload["date"])
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    weekday_idx = dt.weekday()
    header = str(payload.get("tag") or "每日健康報")
    meta = payload.get("card_meta") or {}
    title = str(meta.get("title") or payload.get("title") or "每日健康保養")
    bullets = list(meta.get("bullets") or ["規律超慢跑活細胞", "均衡原型食物少負擔", "優質蛋白搭多樣蔬果"])
    action_tip = str(meta.get("action_tip") or "今天一起輕鬆保養身體")

    print(f"[{date_str}] 開始雲端合成 9:16 台灣軟萌童音微動 Shorts：《{title}》...", flush=True)
    beats = generate_cloud_narration_beats(payload)

    tmp_dir = Path(tempfile.mkdtemp(prefix="fu_cloud_shorts_"))
    try:
        # 1. 合成台灣曉臻軟萌童音 + 暖陽輕音樂
        voice_segments: list[np.ndarray] = []
        beat_timings: list[tuple[float, float]] = []
        sr = 24000
        lead_sil = np.zeros(int(0.35 * sr), dtype=np.float32)
        gap_sil = np.zeros(int(0.32 * sr), dtype=np.float32)
        tail_sil = np.zeros(int(0.85 * sr), dtype=np.float32)
        cursor = len(lead_sil) / sr
        voice_segments.append(lead_sil)

        for idx, b in enumerate(beats):
            wav_p = tmp_dir / f"beat_{idx}.wav"
            samples, sr = synthesize_tw_child_wav(b["speech"], wav_p)
            dur = len(samples) / float(sr)
            start_t = cursor
            end_t = start_t + dur + (len(gap_sil) / sr if idx < len(beats) - 1 else len(tail_sil) / sr)
            beat_timings.append((start_t, end_t))
            voice_segments.append(samples)
            voice_segments.append(gap_sil if idx < len(beats) - 1 else tail_sil)
            cursor = end_t

        voice_track = np.concatenate(voice_segments)
        total_sec = len(voice_track) / float(sr)
        bgm_track = generate_warm_morning_bgm(total_sec, sr=sr)
        min_len = min(len(voice_track), len(bgm_track))
        mixed = np.clip(voice_track[:min_len] + bgm_track[:min_len], -0.98, 0.98)
        mixed_wav = tmp_dir / "mixed.wav"
        sf.write(str(mixed_wav), mixed, sr)
        print(f"   台灣童音＋配樂完成（{total_sec:.1f} 秒）。", flush=True)

        # 2. 準備中央可愛無字插畫（優先共用當日 Cloudflare Flux 原圖，否則渲染萌系 SVG）
        if RAW_ART_PATH.exists():
            art_rgb = Image.open(RAW_ART_PATH).convert("RGB")
        else:
            style = WEEKDAY_STYLES.get(weekday_idx, WEEKDAY_STYLES[1])
            svg_html = f"<!DOCTYPE html><html><body style='margin:0;width:968px;height:600px;overflow:hidden'>{build_cute_fallback_svg(weekday_idx, style)}</body></html>"
            svg_png = tmp_dir / "fallback_art.png"
            render_html_batch_to_pngs([svg_html], [svg_png], viewport=(968, 600))
            art_rgb = Image.open(svg_png).convert("RGB")

        # 3. 批次渲染 4 張 1080×1920 老人友善超大字 UI 底板
        ui_htmls = [
            build_shorts_ui_html(
                date_str=date_str,
                weekday_idx=weekday_idx,
                header=header,
                title=title,
                bullets=bullets,
                action_tip=action_tip,
                active_beat=idx,
                subtitle_text=b["subtitle"],
            )
            for idx, b in enumerate(beats)
        ]
        ui_paths = [tmp_dir / f"ui_{idx}.png" for idx in range(len(beats))]
        render_html_batch_to_pngs(ui_htmls, ui_paths, viewport=(1080, 1920))
        base_frames = [Image.open(p).convert("RGB") for p in ui_paths]

        # 4. 30fps 微動動畫合成＋FFmpeg 編碼
        fps = 30
        total_frames = int(math.ceil(total_sec * fps))
        ax1, ay1, ax2, ay2 = ART_BOX
        aw, ah = ax2 - ax1, ay2 - ay1
        art_mask = build_rounded_mask(aw, ah, radius=36)
        style = WEEKDAY_STYLES.get(weekday_idx, WEEKDAY_STYLES[1])
        accent_hex = style["accent"].lstrip("#")
        accent_rgb = tuple(int(accent_hex[i : i + 2], 16) for i in (0, 2, 4))

        OUT_MP4_PATH.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        ff_proc = subprocess.Popen(
            [
                ffmpeg_exe,
                "-y",
                "-f", "rawvideo",
                "-vcodec", "rawvideo",
                "-s", "1080x1920",
                "-pix_fmt", "rgb24",
                "-r", str(fps),
                "-i", "-",
                "-i", str(mixed_wav),
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "21",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "160k",
                "-movflags", "+faststart",
                "-shortest",
                str(OUT_MP4_PATH),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        assert ff_proc.stdin is not None

        for frame_idx in range(total_frames):
            t_sec = frame_idx / float(fps)
            cur_beat = 0
            for bi, (st, _et) in enumerate(beat_timings):
                if t_sec >= st - 0.15:
                    cur_beat = bi
            canvas = base_frames[cur_beat].copy()
            if cur_beat > 0:
                dt_since = t_sec - (beat_timings[cur_beat][0] - 0.15)
                if 0.0 <= dt_since < 0.25:
                    canvas = Image.blend(base_frames[cur_beat - 1], canvas, dt_since / 0.25)

            animated_art = compose_animated_art_crop(art_rgb, aw, ah, t_sec, total_sec)
            canvas.paste(animated_art, (ax1, ay1), art_mask)

            pdraw = ImageDraw.Draw(canvas)
            bar_x1, bar_x2, bar_y = 56, 1024, 1892
            pdraw.rounded_rectangle([(bar_x1, bar_y), (bar_x2, bar_y + 8)], radius=4, fill=(232, 220, 206))
            prog_x = bar_x1 + int((bar_x2 - bar_x1) * min(1.0, t_sec / max(total_sec, 0.1)))
            pdraw.rounded_rectangle([(bar_x1, bar_y), (max(bar_x1 + 8, prog_x), bar_y + 8)], radius=4, fill=accent_rgb)
            ff_proc.stdin.write(canvas.tobytes())

        ff_proc.stdin.close()
        stderr_out = ff_proc.stderr.read().decode("utf-8", errors="ignore") if ff_proc.stderr else ""
        ret = ff_proc.wait()
        if ret != 0:
            raise RuntimeError(f"FFmpeg 編碼失敗 (code={ret}): {stderr_out[-500:]}")

        print(f"✅ 雲端 9:16 台灣軟萌童音 Shorts 完成：{OUT_MP4_PATH}（{total_sec:.1f}s）", flush=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
