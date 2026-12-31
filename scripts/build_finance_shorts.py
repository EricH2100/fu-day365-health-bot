#!/usr/bin/env python3
"""fu日常｜每日理財報 100% 0 元全雲端高完播 9:16 YouTube Shorts 生成器（v2 流量改版）。

核心升級（針對 YouTube Shorts 演算法「前 2 秒留存＋完播率＋留言互動」設計）：
  1. 徹底告別 0 秒劇透：採 4 幕「逐幕解鎖」結構，第 0 秒只放超大痛點鉤子＋衝擊徽章，
     第 2～3 幕逐條解鎖重點，最後 4 秒才揭曉今日小行動＋1/2 數字投票 CTA。
  2. 多場景視覺切換（0 元）：除沿用當日插畫作第 1 幕外，額外呼叫免費 Cloudflare Flux
     生成第 2、3 幕專屬繪本分鏡圖，每 4～6 秒切換場景不冷場（異常自動平滑降級）。
  3. 黃金片長 18～23 秒：嚴格禁止「早安／頻道名」開場，0.1 秒直接拋痛點數字，
     總字數壓縮至 95～120 字，極短停頓（0.08s/0.16s）拉滿完播與重播率。
  4. 專業親切台灣主播原聲：改用 edge-tts 自然原聲微快節奏（zh-TW-HsiaoChenNeural, +0Hz, +12%），
     徹底告別理財內容配卡通童音的違和感。
  5. YouTube Shorts 安全區排版：將重點卡、大字幕與投票條置於中上安全區，絕不被底部介面與右側按鈕遮擋。
"""

from __future__ import annotations

import asyncio
import base64
import html
import io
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
try:
    import imageio_ffmpeg
except ImportError:
    imageio_ffmpeg = None  # type: ignore[assignment]
import numpy as np
import requests
import soundfile as sf
from PIL import Image, ImageDraw

try:
    from google import genai
except ImportError:
    genai = None  # type: ignore[assignment]

ROOT_DIR = Path(__file__).resolve().parent.parent
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_finance_payload.json"
RAW_ART_PATH = ROOT_DIR / "data" / "latest_finance_raw_art.jpg"
OUT_MP4_PATH = ROOT_DIR / "data" / "latest_finance_shorts.mp4"
PDCA_OVERRIDES_PATH = ROOT_DIR / "prompts" / "finance_pdca_overrides.json"

sys.path.insert(0, str(ROOT_DIR / "scripts"))
from render_finance_card import (  # noqa: E402
    FINANCE_WEEKDAY_STYLES,
    build_finance_fallback_svg,
    format_bullet_with_highlight,
    generate_cloudflare_finance_art,
)
from run_daily_finance import normalize_taiwan_finance_zh  # noqa: E402
from text_fit import calc_tip_font_size, calc_title_font_size, clean_bullet_prefix, trim_at_boundary_only  # noqa: E402

# 專業親切台灣財經主播原聲（微快短片節奏，免卡通變聲）
LOCKED_EDGE_VOICE = os.getenv("FU_FINANCE_EDGE_VOICE", "zh-TW-HsiaoChenNeural")
LOCKED_EDGE_PITCH = os.getenv("FU_FINANCE_EDGE_PITCH", "+0Hz")
LOCKED_EDGE_RATE = os.getenv("FU_FINANCE_EDGE_RATE", "+12%")
CF_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

# 中上安全區超大畫框（寬 968, 高 740），視覺張力更強且消除下方空洞
ART_BOX = (56, 178, 1024, 918)


def strip_banned_opening(speech: str) -> str:
    """強制清除會讓 Shorts 前 2 秒被劃走的打招呼／報品牌名開場。"""
    s = (speech or "").strip()
    patterns = [
        r"^(?:哈囉|嗨|早安|大家好|各位家人|各位朋友)[！!，,、。\s]*",
        r"^(?:這裡是|歡迎來到|歡迎收看)[^！？。，,]{0,18}[！!，,、。\s]*",
        r"^(?:福日常|fu日常|每日理財報)[·・\s]*[^！？。，,]{0,10}[！!，,、。\s]*",
    ]
    for _ in range(3):
        prev = s
        for pat in patterns:
            s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()
        if s == prev:
            break
    return s or speech.strip()


def build_default_script(payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "退休金這樣規劃才安心").strip()
    meta = payload.get("card_meta") or {}
    bullets = [
        clean_bullet_prefix(re.sub(r"[【】]", "", str(b)).strip())
        for b in (meta.get("bullets") or [])
        if str(b).strip()
    ]
    while len(bullets) < 3:
        bullets.append("做好資金分配，遇到震盪也能安心")
    action_tip = re.sub(r"[【】]", "", str(meta.get("action_tip") or "今晚花五分鐘檢視緊急預備金")).strip()
    return {
        "hook_badge": "⚡ 荷包必看重點",
        "poll_cta": "💬 留言打 1 定存｜打 2 ETF",
        "scene_prompts": [
            "a cute smiling golden piggy bank looking thoughtfully at a glowing balance scale with coins and a ledger notebook, cozy warm pastel picture-book style",
            "a happy smiling golden piggy bank holding a shining mint shield beside a sprouting little coin tree in warm morning sunlight, cozy pastel picture-book style",
        ],
        "beats": [
            {
                "subtitle": trim_at_boundary_only(title, 18),
                "speech": f"{title}，其實很多人早踩了盲點！",
            },
            {
                "subtitle": trim_at_boundary_only(bullets[0], 18),
                "speech": f"關鍵是{bullets[0]}，別只看表面。",
            },
            {
                "subtitle": trim_at_boundary_only(bullets[1], 18),
                "speech": f"因為{bullets[1]}，就像出門先帶雨傘。",
            },
            {
                "subtitle": trim_at_boundary_only(action_tip, 18),
                "speech": f"記得{action_tip}！你選 1 穩穩存，還是 2 買 ETF？留言打數字！",
            },
        ],
    }


def generate_cloud_narration_script(payload: dict[str, Any]) -> dict[str, Any]:
    """優先零算力直讀整包 payload['shorts_script']；僅在舊檔缺少腳本時才呼叫雲端模型補生。"""
    defaults = build_default_script(payload)
    embedded = payload.get("shorts_script")
    if isinstance(embedded, dict) and isinstance(embedded.get("beats"), list) and len(embedded["beats"]) == 4:
        beats_ok = []
        for idx, item in enumerate(embedded["beats"]):
            if not isinstance(item, dict):
                continue
            sub = normalize_taiwan_finance_zh(str(item.get("subtitle") or defaults["beats"][idx]["subtitle"]).strip())
            sp = normalize_taiwan_finance_zh(str(item.get("speech") or defaults["beats"][idx]["speech"]).strip())
            sp = re.sub(r"^(?:第\s*[\d\.一二三四]+\s*[幕秒段節步]\s*[：:、，,\-\s]*)+", "", sp).strip()
            if idx == 0:
                sp = strip_banned_opening(sp)
            if len(sp) >= 10:
                beats_ok.append({"subtitle": trim_at_boundary_only(re.sub(r"[【】*#]", "", sub), 20), "speech": sp})
        if len(beats_ok) == 4:
            total_chars = sum(len(x["speech"]) for x in beats_ok)
            print(f"♻️ 零算力直讀整包 4 幕 Shorts 腳本（共 {total_chars} 字，省下 1 次 70B 呼叫）！", flush=True)
            return {
                "hook_badge": str(embedded.get("hook_badge") or defaults["hook_badge"]).strip(),
                "poll_cta": str(embedded.get("poll_cta") or defaults["poll_cta"]).strip(),
                "scene_prompts": list(embedded.get("scene_prompts") or []),
                "beats": beats_ok,
            }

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
    min_chars = max(85, min(115, int(char_cfg.get("min", 95))))
    max_chars = max(min_chars + 15, min(135, int(char_cfg.get("max", 120))))
    hook_styles = overrides.get("preferred_hook_styles") or []
    avoid_phrases = overrides.get("avoid_phrases") or []

    pdca_hint = ""
    if hook_styles:
        pdca_hint += "\n【每週 PDCA 實測有效鉤子與互動】：\n" + "\n".join(f"- {h}" for h in hook_styles[:4])
    if avoid_phrases:
        pdca_hint += "\n【嚴格禁用詞】：" + "、".join(str(p) for p in avoid_phrases[:14])

    prompt = f"""你是台灣高完播財經短影音編劇，要替 YouTube Shorts 寫一支 **18～23 秒、節奏俐落** 的 4 幕理財科普腳本。

【最高流量鐵律（每一條都必須遵守）】
1. **嚴格禁止打招呼或報頻道名**：第 1 幕絕對不可出現「早安」「大家好」「這裡是福日常」「歡迎收看」，第 0.1 秒直接拋出讓台灣上班族或長輩停下手指的「具體金額／百分比反差／荷包痛點問句」！
2. **總字數嚴格壓在 {min_chars}～{max_chars} 字之間**（4 段每段約 22～32 字），不要廢話、不要跨段重複同一組數字。
3. **100% 道地台灣繁體財經白話**（通膨、本益比、殖利率、公債、合約、帳戶、資訊），不報個股明牌、不碰高槓桿。
4. **第 4 幕結尾必帶 1 秒二選一數字投票**（例：「你選 1 定存，還是 2 定期定額？留言打數字！」），同時把精簡投票卡寫在 `poll_cta`。{pdca_hint}

嚴格只輸出一個純 JSON 物件（不要加 ```json 或任何解釋）：
{{
  "hook_badge": "4～8 字超吸睛頂部衝擊標籤（帶 1 個 emoji 與具體數字或痛點，例：⚡ 4% 提領紅線、🔥 10年差快一倍）",
  "poll_cta": "12～18 字二選一留言投票條（例：💬 留言打 1 穩穩存｜打 2 買ETF）",
  "scene_prompts": [
    "One English sentence for Scene 2 (data/analogy): cute pastel Japanese picture-book illustration featuring a smiling golden piggy bank or gold coin sprite with a specific visual metaphor matching today's topic (e.g. umbrella in rain, shrinking jar, wooden balance scale). Strictly NO text, NO numbers.",
    "One English sentence for Scene 3 (action/peace of mind): cute warm Japanese picture-book illustration featuring a happy golden piggy bank checking a cozy ledger notebook or watering a growing money sprout in sunny morning light. Strictly NO text, NO numbers."
  ],
  "beats": [
    {{"subtitle": "10～15字痛點鉤子大字幕（完整句不截斷）", "speech": "20～28字自然口語開場：直接拋反常識數字或荷包危機問句，禁說早安、禁寫段號標籤"}},
    {{"subtitle": "10～15字數據亮點大字幕（完整句）", "speech": "24～32字自然口語：揭露真實研究／數據細節或一般人常踩的坑（不重複上段數字，禁寫段號標籤）"}},
    {{"subtitle": "10～15字白話比喻大字幕（完整句）", "speech": "24～32字自然口語：用一句台灣人秒懂的生活比喻講清楚背後原理（禁寫段號標籤）"}},
    {{"subtitle": "10～15字行動與投票大字幕（完整句）", "speech": "24～32字自然口語：給出具體 1 個小行動＋1秒二選一數字投票（留言打 1 或 2，禁寫段號標籤）"}}
  ]
}}

今日資訊：
主題：{payload.get('tag', '')}
主標：{payload.get('title', '')}
圖卡三條重點：{json.dumps(meta.get('bullets', []), ensure_ascii=False)}
今日小行動：{meta.get('action_tip', '')}
早安報摘要：
{payload.get('article_text', '')[:800]}
深度解析：
{deep_dive[:900]}
"""
    try:
        raw = ""
        if acc and tok:
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{CF_TEXT_MODEL}"
                r = requests.post(
                    url,
                    headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                    json={"messages": [{"role": "user", "content": prompt}], "max_tokens": 1300},
                    timeout=50,
                )
                r.raise_for_status()
                res = r.json().get("result", {})
                if isinstance(res, dict):
                    choices = res.get("choices")
                    if isinstance(choices, list) and choices:
                        raw = str(choices[0].get("message", {}).get("content", ""))
                    elif res.get("response"):
                        raw = str(res["response"])
            except Exception as cf_exc:
                print(f"⚠️ Cloudflare 70B 短片腳本暫時限流，嘗試 Gemini 備援：{cf_exc}", file=sys.stderr)

        if not raw:
            gem_key = os.getenv("GEMINI_API_KEY", "").strip()
            if gem_key and genai is not None:
                client = genai.Client(api_key=gem_key)
                inter = client.interactions.create(model="gemini-4-hydrogen", input=prompt)
                raw = (inter.output_text or "").strip()

        if not raw:
            return defaults
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r"\{[\s\S]*\}", raw)
            parsed = json.loads(m.group(0)) if m else None

        if isinstance(parsed, dict) and isinstance(parsed.get("beats"), list) and len(parsed["beats"]) == 4:
            cleaned_beats = []
            for idx, item in enumerate(parsed["beats"]):
                sub = normalize_taiwan_finance_zh(str(item.get("subtitle") or defaults["beats"][idx]["subtitle"]).strip())
                sp = normalize_taiwan_finance_zh(str(item.get("speech") or defaults["beats"][idx]["speech"]).strip())
                if idx == 0:
                    sp = strip_banned_opening(sp)
                sub = trim_at_boundary_only(re.sub(r"[【】*#]", "", sub), 20)
                if len(sp) >= 10:
                    cleaned_beats.append({"subtitle": sub, "speech": sp})
            if len(cleaned_beats) == 4:
                total_chars = sum(len(x["speech"]) for x in cleaned_beats)
                hook_badge = normalize_taiwan_finance_zh(str(parsed.get("hook_badge") or defaults["hook_badge"]).strip())
                hook_badge = trim_at_boundary_only(re.sub(r"[*#`]", "", hook_badge), 14) or defaults["hook_badge"]
                poll_cta = normalize_taiwan_finance_zh(str(parsed.get("poll_cta") or defaults["poll_cta"]).strip())
                poll_cta = trim_at_boundary_only(re.sub(r"[*#`]", "", poll_cta), 24) or defaults["poll_cta"]
                scene_prompts = [
                    str(p).strip()
                    for p in (parsed.get("scene_prompts") or [])
                    if str(p).strip() and not re.search(r"[\u4e00-\u9fff]", str(p))
                ][:2]
                while len(scene_prompts) < 2:
                    scene_prompts.append(defaults["scene_prompts"][len(scene_prompts)])
                print(
                    f"✅ 已透過 Cloudflare 70B 產生高完播 4 幕理財短片腳本（共 {total_chars} 字｜徽章：{hook_badge}）！",
                    flush=True,
                )
                return {
                    "hook_badge": hook_badge,
                    "poll_cta": poll_cta,
                    "scene_prompts": scene_prompts,
                    "beats": cleaned_beats,
                }
    except Exception as exc:
        print(f"⚠️ 雲端理財短片腳本回退預設稿：{exc}", file=sys.stderr)
    return defaults


def generate_multi_scene_arts(
    base_art: Image.Image, scene_prompts: list[str], date_str: str
) -> list[Image.Image]:
    """零額外 Neurons 多鏡位分鏡：將當日 Flux 主圖拆出 4 組不同取景焦點（全景→左特寫→右特寫→暖光全景），省下 100% 額外生圖配額且每幕視覺皆有切換。"""
    w, h = base_art.size
    # 左側 78% 特寫（聚焦道具/重點）與右側 78% 特寫（聚焦角色/咖啡杯），搭配不同方向運鏡
    left_crop = base_art.crop((0, int(h * 0.05), int(w * 0.80), int(h * 0.90)))
    right_crop = base_art.crop((int(w * 0.20), int(h * 0.06), w, int(h * 0.92)))
    center_close = base_art.crop((int(w * 0.08), int(h * 0.06), int(w * 0.92), int(h * 0.92)))
    return [base_art, left_crop, right_crop, center_close]


def normalize_for_tw_tts(text_tc: str) -> str:
    s = text_tc.replace("fu日常", "福日常").replace("FU日常", "福日常").replace("Fu日常", "福日常")
    s = s.replace("【", "").replace("】", "").replace("＋", "和").replace("+", "和")
    s = s.replace("ETF", "E T F").replace("CPI", "C P I").replace("Fed", "聯準會").replace("FED", "聯準會")
    return s.strip()


async def _edge_save(text: str, mp3_path: Path) -> None:
    comm = edge_tts.Communicate(
        text,
        voice=LOCKED_EDGE_VOICE,
        pitch=LOCKED_EDGE_PITCH,
        rate=LOCKED_EDGE_RATE,
    )
    await comm.save(str(mp3_path))


def resolve_ffmpeg_exe() -> str:
    if imageio_ffmpeg is not None:
        return imageio_ffmpeg.get_ffmpeg_exe()
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    raise RuntimeError("找不到 imageio_ffmpeg 或系統 ffmpeg，無法編碼短片。")


def synthesize_tw_wav(text_tc: str, out_wav: Path) -> tuple[np.ndarray, int]:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    speak = normalize_for_tw_tts(text_tc)
    tmp_mp3 = out_wav.with_suffix(".mp3")
    asyncio.run(_edge_save(speak, tmp_mp3))

    ffmpeg_exe = resolve_ffmpeg_exe()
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
    nz = np.where(np.abs(samples) > 0.015)[0]
    if len(nz) > 0:
        pad = int(0.04 * sr)
        samples = samples[max(0, nz[0] - pad) : min(len(samples), nz[-1] + pad)]
    peak = float(np.max(np.abs(samples))) if len(samples) > 0 else 1.0
    if peak > 1e-5:
        samples = samples * (0.90 / peak)
    sf.write(str(out_wav), samples, sr)
    return samples, int(sr)


def generate_warm_morning_bgm(duration_sec: float, sr: int = 24000) -> np.ndarray:
    """輕快明朗的現代財經短片背景音樂（低音量不搶主播人聲）。"""
    n = int(duration_sec * sr)
    t = np.linspace(0, duration_sec, n, endpoint=False, dtype=np.float32)
    mix = np.zeros(n, dtype=np.float32)
    chords = [
        [261.63, 329.63, 392.00, 523.25],
        [220.00, 261.63, 329.63, 440.00],
        [174.61, 261.63, 349.23, 440.00],
        [196.00, 293.66, 392.00, 493.88],
    ]
    step_sec = 0.48
    for i in range(int(duration_sec / step_sec) + 1):
        chord = chords[(i // 4) % len(chords)]
        freq = chord[i % 4]
        start = int(i * step_sec * sr)
        note_len = int(min(1.1, duration_sec - i * step_sec) * sr)
        if note_len <= 0 or start >= n:
            break
        nt = np.linspace(0, note_len / sr, note_len, endpoint=False, dtype=np.float32)
        env = (1.0 - np.exp(-nt * 45.0)) * np.exp(-nt * 3.0)
        tone = (
            0.70 * np.sin(2 * np.pi * freq * nt)
            + 0.22 * np.sin(2 * np.pi * freq * 2.0 * nt) * np.exp(-nt * 4.8)
            + 0.08 * np.sin(2 * np.pi * freq * 3.0 * nt) * np.exp(-nt * 6.8)
        )
        end = min(n, start + note_len)
        mix[start:end] += (tone * env)[: end - start] * 0.22

    pad_env = np.minimum(1.0, t / 0.8) * np.minimum(1.0, np.maximum(0.0, (duration_sec - t) / 0.8))
    mix += (
        0.09 * np.sin(2 * np.pi * 130.81 * t)
        + 0.06 * np.sin(2 * np.pi * 196.00 * t)
    ) * pad_env
    peak = float(np.max(np.abs(mix))) if n > 0 else 1.0
    if peak > 1e-5:
        mix = mix * (0.11 / peak)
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
    hook_badge: str,
    poll_cta: str,
) -> str:
    """v2 逐幕解鎖 Shorts 安全區 UI（徹底避免 0 秒劇透＋避開 YT 底部與右側遮擋區）。"""
    style = FINANCE_WEEKDAY_STYLES.get(weekday_idx, FINANCE_WEEKDAY_STYLES[0])
    clean_header = re.sub(r"^[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f\s]+", "", header).strip()
    safe_header = html.escape(clean_header.replace("・", " · "))
    clean_title = title.replace("・", " · ").strip()
    safe_title = html.escape(clean_title)
    clean_tip = re.sub(r"[【】]", "", action_tip).replace("・", " · ").strip()
    safe_tip = html.escape(clean_tip)
    clean_sub = subtitle_text.strip()
    safe_sub = html.escape(clean_sub)
    safe_badge = html.escape(hook_badge.strip())
    safe_poll = html.escape(poll_cta.strip())

    # 依每一幕只呈現該幕該出現的資訊（逐幕解鎖，絕不提前劇透！）
    hook_title_fs = calc_title_font_size(clean_title, base_size=62)
    compact_title_fs = calc_title_font_size(clean_title, base_size=44)
    tip_fs = calc_tip_font_size(clean_tip, base_size=46)
    sub_fs = calc_tip_font_size(clean_sub, base_size=46)
    poll_fs = calc_tip_font_size(poll_cta, base_size=38)

    b0_html = format_bullet_with_highlight(bullets[0]) if len(bullets) > 0 else ""
    b1_html = format_bullet_with_highlight(bullets[1]) if len(bullets) > 1 else ""
    b0_plain = html.escape(clean_bullet_prefix(re.sub(r"[【】]", "", bullets[0]))) if len(bullets) > 0 else ""
    b1_plain = clean_bullet_prefix(re.sub(r"[【】]", "", bullets[1])) if len(bullets) > 1 else ""
    focus0_fs = calc_tip_font_size(clean_bullet_prefix(re.sub(r"[【】]", "", bullets[0])) if bullets else "", base_size=45)
    focus1_fs = calc_tip_font_size(b1_plain, base_size=45)

    if active_beat == 0:
        # 第 0 幕（0～3.5s）：超大鉤子衝擊畫面，完全不劇透重點與結論
        stage_card_html = f"""
        <div class="hook-card">
          <div class="hook-badge">{safe_badge}</div>
          <div class="hook-title" style="font-size:{hook_title_fs}px;">{safe_title}</div>
          <div class="hook-cue">👇 20 秒看懂關鍵真相</div>
        </div>
        """
    elif active_beat == 1:
        # 第 1 幕：解鎖重點 ①（單張超大聚焦卡，重點 ② 與行動保持懸念）
        stage_card_html = f"""
        <div class="stage-card">
          <div class="mini-title" style="font-size:{compact_title_fs}px;">{safe_title}</div>
          <div class="step-pill">關鍵發現 1 / 3</div>
          <div class="focus-row">
            <div class="bullet-num">1</div>
            <div class="focus-text" style="font-size:{focus0_fs}px;">{b0_html}</div>
          </div>
        </div>
        """
    elif active_beat == 2:
        # 第 2 幕：重點 ① 收合為已解鎖勾選，重點 ② 大字彈出
        stage_card_html = f"""
        <div class="stage-card">
          <div class="mini-title" style="font-size:{compact_title_fs}px;">{safe_title}</div>
          <div class="done-row">✓ {b0_plain}</div>
          <div class="step-pill">背後原因 2 / 3</div>
          <div class="focus-row">
            <div class="bullet-num">2</div>
            <div class="focus-text" style="font-size:{focus1_fs}px;">{b1_html}</div>
          </div>
        </div>
        """
    else:
        # 第 3 幕（最後 4 秒）：正式揭曉今日小行動 ＋ 1/2 數字投票 CTA
        stage_card_html = f"""
        <div class="stage-card final">
          <div class="step-pill final-pill">✅ 最後一步｜直接這樣做</div>
          <div class="action-box">
            <div class="action-label">💛 今日小行動</div>
            <div class="action-main" style="font-size:{tip_fs}px;">{safe_tip}</div>
          </div>
          <div class="poll-box" style="font-size:{poll_fs}px;">{safe_poll}</div>
        </div>
        """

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
    /* 預留底部 290px 給 YouTube Shorts 原生字幕/頻道列，右側預留視覺呼吸 */
    .canvas {{
      width: 1080px; height: 1920px;
      padding: 62px 56px 290px 56px;
      background: linear-gradient(168deg, {style['bg_top']} 0%, {style['bg_bottom']} 100%);
      position: relative; display: flex; flex-direction: column;
    }}
    .bg-blob-1 {{
      position: absolute; top: -80px; right: -80px; width: 380px; height: 380px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.75; z-index: 0;
    }}
    .bg-blob-2 {{
      position: absolute; bottom: 160px; left: -110px; width: 400px; height: 400px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.52; z-index: 0;
    }}

    .top-bar {{
      position: relative; z-index: 2; height: 86px;
      display: flex; align-items: center; justify-content: space-between;
    }}
    .brand-pill {{
      display: inline-flex; align-items: center; gap: 10px;
      background: rgba(255,255,255,0.95); color: #3D332B;
      padding: 12px 26px; border-radius: 999px;
      font-size: 29px; font-weight: 900; letter-spacing: 1px;
      box-shadow: 0 6px 18px rgba(95,75,50,0.09);
    }}
    .theme-pill {{
      display: inline-flex; align-items: center; gap: 8px;
      background: {style['accent_soft']}; color: {style['highlight_text']};
      padding: 12px 26px; border-radius: 999px;
      font-size: 28px; font-weight: 800;
    }}

    /* 大比例動畫插畫視窗（對應 ART_BOX: 56, 178, 1024, 918） */
    .art-slot {{
      position: relative; z-index: 2; flex-shrink: 0;
      width: 968px; height: 740px; margin: 30px auto 30px;
      border-radius: 42px; background: #FFF9EE;
      border: 6px solid rgba(255,255,255,0.97);
      box-shadow: 0 22px 48px rgba(105,82,54,0.14);
    }}

    /* 第 0 幕：全衝擊鉤子卡（不劇透答案） */
    .hook-card {{
      position: relative; z-index: 2;
      background: rgba(255,255,255,0.97);
      border: 5px solid {style['cal_header']};
      border-radius: 40px; padding: 38px 36px 34px;
      box-shadow: 0 18px 42px rgba(105,82,54,0.12);
      display: flex; flex-direction: column; align-items: center; gap: 22px; text-align: center;
    }}
    .hook-badge {{
      display: inline-block;
      background: {style['accent']}; color: #FFFFFF;
      padding: 10px 30px; border-radius: 999px;
      font-size: 34px; font-weight: 900; letter-spacing: 1.5px;
      box-shadow: 0 8px 18px rgba(0,0,0,0.14);
    }}
    .hook-title {{
      font-weight: 900; color: #1E1814; line-height: 1.24; text-wrap: balance;
    }}
    .hook-cue {{
      font-size: 30px; font-weight: 800; color: {style['accent']};
      background: {style['accent_soft']}; padding: 10px 28px; border-radius: 999px;
    }}

    /* 第 1～3 幕：逐幕解鎖聚焦卡 */
    .stage-card {{
      position: relative; z-index: 2;
      background: rgba(255,255,255,0.97);
      border-radius: 40px; padding: 30px 34px 32px;
      box-shadow: 0 18px 42px rgba(105,82,54,0.11);
      display: flex; flex-direction: column; gap: 18px;
    }}
    .stage-card.final {{
      border: 5px solid {style['accent']};
    }}
    .mini-title {{
      font-weight: 900; color: #4A3E35; text-align: center; text-wrap: balance;
      padding-bottom: 12px; border-bottom: 3px dashed {style['accent_soft']};
    }}
    .done-row {{
      font-size: 30px; font-weight: 700; color: #7C7066;
      background: #F7F4EF; padding: 12px 20px; border-radius: 18px;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }}
    .step-pill {{
      align-self: flex-start;
      background: {style['accent_soft']}; color: {style['highlight_text']};
      padding: 8px 22px; border-radius: 999px;
      font-size: 27px; font-weight: 900; letter-spacing: 1px;
    }}
    .final-pill {{
      align-self: center; background: {style['accent']}; color: #FFFFFF;
    }}
    .focus-row {{
      display: flex; align-items: center; gap: 22px;
      background: #FFFBF4; border: 4px solid {style['cal_header']};
      border-radius: 28px; padding: 26px 26px;
    }}
    .bullet-num {{
      flex-shrink: 0; width: 68px; height: 68px; border-radius: 50%;
      background: {style['accent']}; color: #FFFFFF;
      font-size: 38px; font-weight: 900;
      display: flex; align-items: center; justify-content: center;
      box-shadow: 0 8px 18px rgba(0,0,0,0.12);
    }}
    .focus-text {{
      font-size: 44px; font-weight: 900; color: #1E1814; line-height: 1.32; text-wrap: balance;
    }}
    .hl {{
      display: inline-block; background: {style['highlight_bg']}; color: {style['highlight_text']};
      padding: 2px 14px; border-radius: 14px; font-weight: 900; margin: 0 2px;
    }}

    .action-box {{
      background: {style['highlight_bg']}; border: 4px solid {style['cal_header']};
      border-radius: 28px; padding: 22px 26px; text-align: center;
      display: flex; flex-direction: column; gap: 8px;
    }}
    .action-label {{
      font-size: 28px; font-weight: 900; color: {style['accent']}; letter-spacing: 2px;
    }}
    .action-main {{
      font-weight: 900; color: #1E1814; line-height: 1.28; text-wrap: balance;
    }}
    .poll-box {{
      background: #231C17; color: #FFE58F;
      border-radius: 24px; padding: 20px 26px; text-align: center;
      font-weight: 900; letter-spacing: 1px; line-height: 1.3; text-wrap: balance;
      box-shadow: 0 12px 26px rgba(35,28,23,0.22);
    }}

    /* 同步大字幕緊貼焦點卡下方，視覺緊湊且遠離底部 290px YT 遮擋區 */
    .subtitle-pill {{
      position: relative; z-index: 2; margin-top: 28px;
      background: rgba(30, 24, 20, 0.92); color: #FFFDF8;
      border-radius: 28px; padding: 24px 32px; text-align: center;
      font-size: {sub_fs}px; font-weight: 900; letter-spacing: 1px;
      line-height: 1.32; text-wrap: balance;
      box-shadow: 0 14px 32px rgba(30,24,20,0.22);
    }}
  </style>
</head>
<body>
  <div class="canvas">
    <div class="bg-blob-1"></div>
    <div class="bg-blob-2"></div>
    <div class="top-bar">
      <div class="brand-pill">💰 fu日常 · 每日理財報</div>
      <div class="theme-pill">{style['emoji']} {safe_header}</div>
    </div>
    <div class="art-slot"></div>
    {stage_card_html}
    <div class="subtitle-pill">{safe_sub}</div>
  </div>
</body>
</html>"""


def render_html_batch_to_pngs(html_list: list[str], out_paths: list[Path], viewport: tuple[int, int]) -> None:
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


def compose_animated_art_crop(
    art_rgb: Image.Image, target_w: int, target_h: int, t_sec: float, beat_progress: float, beat_idx: int
) -> Image.Image:
    """每一幕有獨立的運鏡方向（推近／微拉／左右輕搖），配合換場 punch-in 讓視覺更有節奏感。"""
    if beat_idx % 2 == 0:
        zoom = 1.04 + 0.09 * beat_progress
    else:
        zoom = 1.13 - 0.08 * beat_progress
    bob_y = math.sin(2.0 * math.pi * 1.4 * t_sec) * 3.5
    sway_x = math.sin(2.0 * math.pi * 0.55 * t_sec + beat_idx) * 8.0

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
        (0.14, 0.85, 0.11, 13, 0.0, (255, 224, 128)),
        (0.28, 0.45, 0.08, 12, 2.2, (255, 214, 102)),
        (0.68, 0.38, 0.09, 14, 0.8, (255, 216, 106)),
        (0.84, 0.62, 0.10, 11, 1.8, (255, 236, 165)),
        (0.52, 0.24, 0.07, 12, 3.1, (255, 226, 130)),
    ]
    for sx, sy0, speed, radius, phase, col in sparkle_specs:
        cycle = (t_sec * speed + phase * 0.17) % 1.0
        px = sx * target_w + math.sin(t_sec * 1.6 + phase) * 14
        py = (sy0 - cycle * 0.42) * target_h
        twinkle = 0.5 + 0.5 * math.sin(t_sec * 4.2 + phase * 2.1)
        fade = math.sin(math.pi * cycle)
        alpha = int(195 * fade * (0.45 + 0.55 * twinkle))
        draw_star(odraw, px, py, radius * (0.75 + 0.35 * twinkle), alpha, col)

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
        print("找不到 data/latest_finance_payload.json，略過理財短片生成。")
        return
    payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
    if payload.get("skipped"):
        print("今日每日理財報標記為略過，不生成短片。")
        return

    date_str = str(payload["date"])
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    weekday_idx = dt.weekday()
    header = str(payload.get("tag") or "每日理財報")
    meta = payload.get("card_meta") or {}
    title = str(meta.get("title") or payload.get("title") or "每日穩健理財")
    bullets = list(
        meta.get("bullets")
        or ["看懂市場真實數字【不盲目跟風】", "股債搭配備用金【震盪也能安心】", "定期紀律檢視【穩穩累積複利】"]
    )
    action_tip = str(meta.get("action_tip") or "今晚花五分鐘檢視緊急預備金比例")

    print(f"[{date_str}] 開始雲端合成 v2 高完播 9:16 每日理財報 Shorts：《{title}》...", flush=True)
    script_data = generate_cloud_narration_script(payload)
    beats = script_data["beats"]
    hook_badge = script_data["hook_badge"]
    poll_cta = script_data["poll_cta"]
    scene_prompts = script_data.get("scene_prompts") or []

    tmp_dir = Path(tempfile.mkdtemp(prefix="fu_finance_shorts_v2_"))
    try:
        # 1. 合成自然親切台灣主播原聲（+0Hz, +12%）＋輕快背景音樂
        voice_segments: list[np.ndarray] = []
        beat_timings: list[tuple[float, float]] = []
        sr = 24000
        lead_sil = np.zeros(int(0.08 * sr), dtype=np.float32)
        gap_sil = np.zeros(int(0.16 * sr), dtype=np.float32)
        tail_sil = np.zeros(int(0.35 * sr), dtype=np.float32)
        cursor = len(lead_sil) / sr
        voice_segments.append(lead_sil)

        for idx, b in enumerate(beats):
            wav_p = tmp_dir / f"beat_{idx}.wav"
            samples, sr = synthesize_tw_wav(b["speech"], wav_p)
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
        print(
            f"   🎙️ 台灣主播原聲（{LOCKED_EDGE_VOICE}, {LOCKED_EDGE_PITCH}, {LOCKED_EDGE_RATE}）＋配樂完成（{total_sec:.1f} 秒）。",
            flush=True,
        )

        # 2. 準備 4 幕多場景插畫（第 0 幕共用主圖，第 1/2 幕與第 3 幕透過免費 Flux 生新圖）
        if RAW_ART_PATH.exists():
            base_art = Image.open(RAW_ART_PATH).convert("RGB")
        else:
            style = FINANCE_WEEKDAY_STYLES.get(weekday_idx, FINANCE_WEEKDAY_STYLES[0])
            svg_html = f"<!DOCTYPE html><html><body style='margin:0;width:968px;height:740px;overflow:hidden'>{build_finance_fallback_svg(weekday_idx, style)}</body></html>"
            svg_png = tmp_dir / "fallback_art.png"
            render_html_batch_to_pngs([svg_html], [svg_png], viewport=(968, 740))
            base_art = Image.open(svg_png).convert("RGB")

        beat_arts = generate_multi_scene_arts(base_art, scene_prompts, date_str)

        # 3. 批次渲染 4 幕逐幕解鎖 UI 底板（1080×1920）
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
                hook_badge=hook_badge,
                poll_cta=poll_cta,
            )
            for idx, b in enumerate(beats)
        ]
        ui_paths = [tmp_dir / f"ui_{idx}.png" for idx in range(len(beats))]
        render_html_batch_to_pngs(ui_htmls, ui_paths, viewport=(1080, 1920))
        base_frames = [Image.open(p).convert("RGB") for p in ui_paths]

        # 4. 30fps 多場景切換＋頂部可視進度條＋FFmpeg 編碼
        fps = 30
        total_frames = int(math.ceil(total_sec * fps))
        ax1, ay1, ax2, ay2 = ART_BOX
        aw, ah = ax2 - ax1, ay2 - ay1
        art_mask = build_rounded_mask(aw, ah, radius=36)
        style = FINANCE_WEEKDAY_STYLES.get(weekday_idx, FINANCE_WEEKDAY_STYLES[0])
        accent_hex = style["accent"].lstrip("#")
        accent_rgb = tuple(int(accent_hex[i : i + 2], 16) for i in (0, 2, 4))

        OUT_MP4_PATH.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_exe = resolve_ffmpeg_exe()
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
                if t_sec >= st - 0.10:
                    cur_beat = bi
            b_start, b_end = beat_timings[cur_beat]
            b_prog = max(0.0, min(1.0, (t_sec - b_start) / max(b_end - b_start, 0.1)))

            canvas = base_frames[cur_beat].copy()
            animated_art = compose_animated_art_crop(beat_arts[cur_beat], aw, ah, t_sec, b_prog, cur_beat)

            if cur_beat > 0:
                dt_since = t_sec - (beat_timings[cur_beat][0] - 0.10)
                if 0.0 <= dt_since < 0.18:
                    alpha = dt_since / 0.18
                    canvas = Image.blend(base_frames[cur_beat - 1], canvas, alpha)
                    prev_art = compose_animated_art_crop(beat_arts[cur_beat - 1], aw, ah, t_sec, 1.0, cur_beat - 1)
                    animated_art = Image.blend(prev_art, animated_art, alpha)

            canvas.paste(animated_art, (ax1, ay1), art_mask)

            # 頂部高可視進度條（絕不被 YouTube 底部原生進度列遮擋）
            pdraw = ImageDraw.Draw(canvas)
            bar_x1, bar_x2, bar_y = 56, 1024, 28
            pdraw.rounded_rectangle([(bar_x1, bar_y), (bar_x2, bar_y + 10)], radius=5, fill=(228, 218, 206))
            prog_x = bar_x1 + int((bar_x2 - bar_x1) * min(1.0, t_sec / max(total_sec, 0.1)))
            pdraw.rounded_rectangle([(bar_x1, bar_y), (max(bar_x1 + 10, prog_x), bar_y + 10)], radius=5, fill=accent_rgb)
            ff_proc.stdin.write(canvas.tobytes())

        ff_proc.stdin.close()
        stderr_out = ff_proc.stderr.read().decode("utf-8", errors="ignore") if ff_proc.stderr else ""
        ret = ff_proc.wait()
        if ret != 0:
            raise RuntimeError(f"FFmpeg 編碼失敗 (code={ret}): {stderr_out[-500:]}")

        print(f"✅ v2 高完播 9:16 每日理財報 Shorts 完成：{OUT_MP4_PATH}（{total_sec:.1f}s）", flush=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
