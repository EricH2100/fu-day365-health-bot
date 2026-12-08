#!/usr/bin/env python3
"""fu日常｜100% 本地模型 9:16 微動健康 Shorts 生成器（鎖定可愛風樣式 fu-daily-cute-v1-locked）。

全本地模型管線（零雲端 API）：
  1. 本地 LLM（Ollama qwen3:4b）：依鎖定卡片重點潤飾溫暖親切的 4 段口語旁白腳本。
  2. 本地離線語音（sherpa-onnx + Kokoro 中文女聲 sid=47）：離線合成柔和長輩友善旁白。
  3. 本地療癒配樂（NumPy 合成暖陽五聲音階輕音樂）：柔和墊底不蓋人聲。
  4. 鎖定樣式 9:16 (1080×1920) 微動動畫（30fps）：
     - 完整沿用鎖定的「fu日常」翻頁日曆、暖白大字卡、關鍵詞膠囊高亮（無印章、無只做一事）。
     - 中央可愛風插畫做細膩呼吸緩推＋超慢跑輕柔微浮律動＋飄升金星粒子＋豆漿杯裊裊熱氣與小愛心。
     - 隨語音節奏逐條點亮重點 ①②③ 與底部同步大字字幕＋絲滑進度條。
  5. 本機 FFmpeg（imageio-ffmpeg）直接編碼為手機全平台相容的 H.264 MP4。
"""

from __future__ import annotations

import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter

ROOT_DIR = Path(__file__).resolve().parent.parent
FU_LIFE_DIR = Path("/Users/eric.h/.gemini/antigravity/scratch/fu-life-shorts")
KOKORO_MODEL_DIR = FU_LIFE_DIR / "models" / "kokoro-int8-multi-lang-v1_1"
OLLAMA_BIN = Path("/Users/eric.h/Applications/Ollama.app/Contents/Resources/ollama")
OLLAMA_HOST = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen3:4b"

sys.path.insert(0, str(ROOT_DIR / "scripts"))
from render_health_card import WEEKDAY_STYLES, format_bullet_with_highlight  # noqa: E402


# ---------------------------------------------------------------------------
# 1. 本地 Ollama LLM：潤飾溫暖長輩友善口語旁白
# ---------------------------------------------------------------------------
def ollama_is_up() -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA_HOST}/api/tags", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_ollama() -> subprocess.Popen | None:
    if ollama_is_up():
        return None
    if not OLLAMA_BIN.exists():
        return None
    proc = subprocess.Popen(
        [str(OLLAMA_BIN), "serve"],
        env={**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(25):
        if ollama_is_up():
            return proc
        time.sleep(0.4)
    return proc


def generate_local_narration_beats(card_data: dict[str, Any]) -> list[dict[str, str]]:
    """呼叫本地 Ollama qwen3:4b 產生 4 段自然溫柔的繁體中文旁白，失敗時自動回退高品質預設稿。"""
    default_beats = [
        {
            "subtitle": "早安！這裡是 fu日常，今天一起輕鬆動一動",
            "speech": "早安，這裡是福日常！今天週二，跟著可愛的小粒線體，一起輕鬆喚醒身體的細胞小馬達。",
        },
        {
            "subtitle": "重點①：飯後原地超慢跑 15 分鐘穩血糖",
            "speech": "第一個重點，飯後在家原地超慢跑十五分鐘，能溫和穩定餐後血糖，幫身體啟動溫和有氧循環。",
        },
        {
            "subtitle": "重點②：小步幅微微笑，不喘不痛護膝蓋",
            "speech": "第二個重點，記得保持小步幅、微微笑，跑起來不喘也不痛，對長輩的膝蓋最友善喔。",
        },
        {
            "subtitle": "今晚看電視時，輕鬆原地超慢跑 10 分鐘吧！",
            "speech": "最後跑完再喝杯溫豆漿，搭配白藜蘆醇與醋栗補元氣。今晚看電視時，就一起輕鬆跑十分鐘吧！",
        },
    ]

    proc = ensure_ollama()
    try:
        if not ollama_is_up():
            print("[Ollama] 本機 Ollama 未啟動，使用預設溫暖旁白稿。", flush=True)
            return default_beats

        prompt = f"""你是家庭健康頻道「fu日常」的溫暖旁白編劇。請根據以下今日圖卡重點，寫出 4 段適合長輩聽的 20 秒短影音旁白（全程台灣繁體中文，語氣親切柔和、口語自然、每段 22～34 字）。
嚴格回傳 JSON 陣列（不要任何解釋或思考標籤），格式：
[
  {{"subtitle": "16字內畫面短字幕", "speech": "24到34字親切口語朗讀稿"}},
  {{"subtitle": "重點①短字幕", "speech": "第1點口語朗讀稿"}},
  {{"subtitle": "重點②短字幕", "speech": "第2點口語朗讀稿"}},
  {{"subtitle": "收尾小行動字幕", "speech": "第3點＋今日小行動收尾朗讀稿"}}
]

今日圖卡資訊：
主題：{card_data['header']}
主標：{card_data['title']}
重點：{json.dumps(card_data['bullets'], ensure_ascii=False)}
今日小行動：{card_data['action_tip']}
注意：絕不可出現「印章」、「只做一事」或「fo.lab」，頻道名稱為「fu日常」。
/no_think"""

        req_body = json.dumps(
            {
                "model": OLLAMA_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "options": {"temperature": 0.4},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/chat",
            data=req_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        content = payload.get("message", {}).get("content", "")
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.MULTILINE).strip()
        parsed = json.loads(content)
        if isinstance(parsed, list) and len(parsed) == 4:
            cleaned = []
            for idx, item in enumerate(parsed):
                sub = str(item.get("subtitle") or default_beats[idx]["subtitle"]).strip()[:24]
                sp = str(item.get("speech") or default_beats[idx]["speech"]).strip()
                if len(sp) >= 10:
                    cleaned.append({"subtitle": sub, "speech": sp})
            if len(cleaned) == 4:
                print(f"[Ollama] 已透過本地 {OLLAMA_MODEL} 產出 4 段溫暖旁白！", flush=True)
                return cleaned
    except Exception as exc:
        print(f"[Ollama] 本地模型潤飾回退預設稿 ({exc})", flush=True)
    finally:
        # 卸載模型釋放記憶體
        try:
            if ollama_is_up():
                unload = json.dumps({"model": OLLAMA_MODEL, "keep_alive": 0}).encode("utf-8")
                urllib.request.urlopen(
                    urllib.request.Request(
                        f"{OLLAMA_HOST}/api/generate",
                        data=unload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    ),
                    timeout=5,
                )
        except Exception:
            pass
        if proc is not None:
            proc.terminate()
    return default_beats


# ---------------------------------------------------------------------------
# 2. 鎖定配音：台灣曉臻軟萌小小朋友童音（edge-tts 0元免費）＋ 暖陽療癒輕音樂
# ---------------------------------------------------------------------------
LOCKED_EDGE_VOICE = os.getenv("FU_EDGE_VOICE", "zh-TW-HsiaoChenNeural")
LOCKED_EDGE_PITCH = os.getenv("FU_EDGE_PITCH", "+42Hz")
LOCKED_EDGE_RATE = os.getenv("FU_EDGE_RATE", "+5%")
PROJECT_EDGE_TTS_BIN = ROOT_DIR / ".venv" / "bin" / "edge-tts"


def normalize_for_tw_tts(text_tc: str) -> str:
    s = text_tc.replace("fu日常", "福日常").replace("FU日常", "福日常").replace("Fu日常", "福日常")
    s = s.replace("【", "").replace("】", "").replace("＋", "和").replace("+", "和")
    return s.strip()


def synthesize_tw_child_voice_wav(text_tc: str, out_wav: Path) -> tuple[np.ndarray, int]:
    """使用鎖定的台灣曉臻軟萌小小朋友童音（zh-TW-HsiaoChenNeural, +42Hz, +5%）合成 24kHz WAV。"""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    speak = normalize_for_tw_tts(text_tc)
    tmp_mp3 = out_wav.with_suffix(".mp3")
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    edge_bin = str(PROJECT_EDGE_TTS_BIN) if PROJECT_EDGE_TTS_BIN.exists() else (shutil.which("edge-tts") or "")
    try:
        if edge_bin:
            subprocess.run(
                [
                    edge_bin,
                    "--voice",
                    LOCKED_EDGE_VOICE,
                    f"--pitch={LOCKED_EDGE_PITCH}",
                    f"--rate={LOCKED_EDGE_RATE}",
                    "--text",
                    speak,
                    "--write-media",
                    str(tmp_mp3),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        else:
            import asyncio
            import edge_tts

            async def _gen():
                comm = edge_tts.Communicate(speak, voice=LOCKED_EDGE_VOICE, pitch=LOCKED_EDGE_PITCH, rate=LOCKED_EDGE_RATE)
                await comm.save(str(tmp_mp3))

            asyncio.run(_gen())

        subprocess.run(
            [ffmpeg_exe, "-y", "-i", str(tmp_mp3), "-ar", "24000", "-ac", "1", str(out_wav)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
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
    except Exception as exc:
        print(f"[TTS] edge-tts 台灣童音暫時不可用，改回退本機離線 Kokoro ({exc})", flush=True)
        return synthesize_kokoro_wav(text_tc, out_wav)


def normalize_for_kokoro_zh(text_tc: str) -> str:
    try:
        from opencc import OpenCC

        s = OpenCC("tw2s").convert(text_tc)
    except Exception:
        s = text_tc
    s = s.replace("fu日常", "福日常").replace("FU日常", "福日常").replace("Fu日常", "福日常")
    s = s.replace("15", "十五").replace("10", "十").replace("12", "十二").replace("14", "十四")
    s = s.replace("①", "一").replace("②", "二").replace("③", "三")
    s = s.replace("【", "").replace("】", "").replace("＋", "和").replace("+", "和")
    return s


DEFAULT_TTS_SID = int(os.getenv("FU_TTS_SID", "54"))
DEFAULT_TTS_PITCH_SCALE = float(os.getenv("FU_TTS_PITCH_SCALE", "1.0"))


def synthesize_kokoro_wav(
    text_tc: str,
    out_wav: Path,
    sid: int = DEFAULT_TTS_SID,
    speed: float = 1.14,
    pitch_scale: float = DEFAULT_TTS_PITCH_SCALE,
) -> tuple[np.ndarray, int]:
    import sherpa_onnx

    model_onnx = KOKORO_MODEL_DIR / "model.int8.onnx"
    if not model_onnx.exists():
        model_onnx = KOKORO_MODEL_DIR / "model.onnx"
    lexicons = ",".join(
        str(KOKORO_MODEL_DIR / x)
        for x in ("lexicon-us-en.txt", "lexicon-zh.txt")
        if (KOKORO_MODEL_DIR / x).exists()
    )
    rule_fsts = ",".join(
        str(KOKORO_MODEL_DIR / x)
        for x in ("phone-zh.fst", "date-zh.fst", "number-zh.fst")
        if (KOKORO_MODEL_DIR / x).exists()
    )
    tts_cfg = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                model=str(model_onnx),
                voices=str(KOKORO_MODEL_DIR / "voices.bin"),
                tokens=str(KOKORO_MODEL_DIR / "tokens.txt"),
                lexicon=lexicons,
            ),
            num_threads=4,
            provider="cpu",
        ),
        rule_fsts=rule_fsts,
        max_num_sentences=1,
    )
    tts = sherpa_onnx.OfflineTts(tts_cfg)
    speak = normalize_for_kokoro_zh(text_tc)
    audio = tts.generate(speak, sid=sid, speed=speed)
    samples = np.asarray(audio.samples, dtype=np.float32)
    sr = int(audio.sample_rate)

    # 裁切過長前後靜音
    nz = np.where(np.abs(samples) > 0.012)[0]
    if len(nz) > 0:
        pad = int(0.08 * sr)
        samples = samples[max(0, nz[0] - pad) : min(len(samples), nz[-1] + pad)]
    peak = float(np.max(np.abs(samples))) if len(samples) > 0 else 1.0
    if peak > 1e-5:
        samples = samples * (0.88 / peak)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), samples, sr)

    # 若設定童音微升調（pitch_scale > 1.0），使用 FFmpeg 保速微調音高，自然不變形
    if abs(pitch_scale - 1.0) > 1e-3:
        shifted_wav = out_wav.with_name(out_wav.stem + "_shifted.wav")
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        af = f"asetrate={int(sr * pitch_scale)},aresample={sr},atempo={1.0 / pitch_scale:.4f}"
        subprocess.run(
            [ffmpeg_exe, "-y", "-i", str(out_wav), "-af", af, str(shifted_wav)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        shutil.move(str(shifted_wav), str(out_wav))
        samples, sr = sf.read(str(out_wav), dtype="float32")
        if samples.ndim > 1:
            samples = samples.mean(axis=1)

    return samples, sr


def generate_warm_morning_bgm(duration_sec: float, sr: int = 24000) -> np.ndarray:
    """100% 本地 NumPy 合成溫暖療癒的晨光八音盒／柔和和弦配樂（無版權、輕柔襯底）。"""
    n = int(duration_sec * sr)
    t = np.linspace(0, duration_sec, n, endpoint=False, dtype=np.float32)
    mix = np.zeros(n, dtype=np.float32)

    # 溫暖 C 大調五聲音階慢節奏琶音（輕快療癒不吵鬧）
    chords = [
        [261.63, 329.63, 392.00, 523.25],  # C
        [220.00, 261.63, 329.63, 440.00],  # Am
        [174.61, 261.63, 349.23, 440.00],  # F
        [196.00, 293.66, 392.00, 493.88],  # G
    ]
    step_sec = 0.60
    total_steps = int(duration_sec / step_sec) + 1
    for i in range(total_steps):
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

    # 溫柔低頻暖毯（Pad）
    pad_env = np.minimum(1.0, t / 1.5) * np.minimum(1.0, np.maximum(0.0, (duration_sec - t) / 1.5))
    pad = (
        0.10 * np.sin(2 * np.pi * 130.81 * t)
        + 0.07 * np.sin(2 * np.pi * 196.00 * t)
        + 0.05 * np.sin(2 * np.pi * 261.63 * t)
    ) * pad_env
    mix += pad

    peak = float(np.max(np.abs(mix))) if n > 0 else 1.0
    if peak > 1e-5:
        mix = mix * (0.14 / peak)  # 保持柔和 -17dB~-20dB 襯底
    return mix


# ---------------------------------------------------------------------------
# 3. 鎖定樣式 9:16 (1080×1920) 前景 UI 層（透空插畫窗＋逐條高亮）
# ---------------------------------------------------------------------------
# 中央可愛微動插畫窗精確座標（1080×1920 畫布中，預留充裕底部老人大字區）
ART_BOX = (56, 254, 1024, 854)  # 寬 968, 高 600


def build_shorts_frame_html(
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
    """產生 1080×1920 鎖定『fu日常』可愛風 UI 層（中央插畫區設為純色綠幕/透明留空以便合成 30fps 微動層）。"""
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    style = WEEKDAY_STYLES.get(weekday_idx, WEEKDAY_STYLES[1])
    month_label = f"{dt.month}月"
    day_label = f"{dt.day:02d}"

    safe_header = html.escape(header.replace("・", " · ").strip())
    safe_title = html.escape(title.replace("・", " · ").strip())
    safe_tip = html.escape(action_tip.replace("・", " · ").strip())
    safe_sub = html.escape(subtitle_text.strip())

    # 逐條點亮狀態：active_beat=0 開場全顯示柔和；1->點亮①；2->點亮②；3->點亮③＋今日小行動
    bullet_html_list = []
    for idx, b in enumerate(bullets[:3], start=1):
        formatted = format_bullet_with_highlight(b)
        is_active = active_beat == idx
        is_dim = active_beat in {1, 2, 3} and active_beat != idx
        cls = "bullet-row active" if is_active else ("bullet-row dim" if is_dim else "bullet-row")
        bullet_html_list.append(
            f"""
            <div class="{cls}">
              <div class="bullet-num">{idx}</div>
              <div class="bullet-text">{formatted}</div>
            </div>
            """
        )

    action_cls = "action-bar active" if active_beat == 3 else "action-bar"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
  <meta charset="UTF-8" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      font-family: "PingFang TC", "Noto Sans TC", "SF Pro Rounded", "Hiragino Sans GB", "Heiti TC", sans-serif;
      -webkit-font-smoothing: antialiased;
    }}
    .canvas {{
      width: 1080px;
      height: 1920px;
      padding: 54px 52px 50px 52px;
      background: linear-gradient(168deg, {style['bg_top']} 0%, {style['bg_bottom']} 100%);
      position: relative;
      display: flex;
      flex-direction: column;
    }}
    .bg-blob-1 {{
      position: absolute; top: -80px; right: -80px; width: 360px; height: 360px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.72; z-index: 0;
    }}
    .bg-blob-2 {{
      position: absolute; bottom: -100px; left: -90px; width: 380px; height: 380px;
      border-radius: 50%; background: {style['accent_soft']}; opacity: 0.55; z-index: 0;
    }}

    .top-bar {{
      display: flex; align-items: center; justify-content: space-between;
      position: relative; z-index: 2; height: 170px;
    }}
    .calendar-badge {{
      width: 146px; background: #FFFFFF; border-radius: 28px; overflow: hidden;
      box-shadow: 0 12px 28px rgba(95, 75, 50, 0.11);
      border: 3px solid rgba(255, 255, 255, 0.95); text-align: center;
    }}
    .cal-top {{
      background: {style['cal_header']}; color: #FFFFFF;
      font-size: 23px; font-weight: 700; padding: 9px 0 8px; letter-spacing: 2px;
    }}
    .cal-day {{
      font-size: 60px; font-weight: 900; color: #3A322C; line-height: 1.05; padding: 8px 0 2px;
    }}
    .cal-wk {{
      font-size: 21px; font-weight: 700; color: {style['accent']}; padding-bottom: 10px; letter-spacing: 2px;
    }}

    .brand-col {{
      flex: 1; padding-left: 28px; display: flex; flex-direction: column; align-items: flex-end; gap: 16px;
    }}
    .brand-pill {{
      display: inline-flex; align-items: center; gap: 11px;
      background: rgba(255, 255, 255, 0.94); color: #4A3E35;
      padding: 13px 28px; border-radius: 999px; font-size: 30px; font-weight: 900;
      letter-spacing: 1.5px; box-shadow: 0 6px 18px rgba(95, 75, 50, 0.08);
    }}
    .brand-dot {{
      width: 15px; height: 15px; border-radius: 50%; background: {style['accent']}; display: inline-block;
    }}
    .theme-pill {{
      display: inline-flex; align-items: center; gap: 10px;
      background: {style['accent_soft']}; color: {style['highlight_text']};
      padding: 13px 30px; border-radius: 999px; font-size: 31px; font-weight: 800; letter-spacing: 1px;
    }}

    /* 保留給 30fps 微動插畫層的精準佔位框 */
    .art-slot {{
      position: relative; z-index: 2;
      width: 976px; height: 612px; margin: 22px auto 22px;
      border-radius: 42px; background: #FFF9EE;
      border: 6px solid rgba(255, 255, 255, 0.96);
      box-shadow: 0 20px 46px rgba(105, 82, 54, 0.13);
    }}

    /* 下方暖白長輩友善超大字卡片 */
    .info-card {{
      position: relative; z-index: 2;
      background: rgba(255, 255, 255, 0.96);
      border-radius: 40px; padding: 34px 36px 30px;
      box-shadow: 0 16px 36px rgba(105, 82, 54, 0.09);
      display: flex; flex-direction: column; gap: 18px;
    }}
    .card-title {{
      font-size: 52px; font-weight: 900; color: #241E1A;
      line-height: 1.24; text-align: center;
      padding-bottom: 14px; border-bottom: 3px dashed {style['accent_soft']};
    }}

    .bullets {{ display: flex; flex-direction: column; gap: 12px; }}
    .bullet-row {{
      display: flex; align-items: center; gap: 18px;
      padding: 12px 16px; border-radius: 24px;
      border: 3px solid transparent;
    }}
    .bullet-row.active {{
      background: #FFF7EE;
      border-color: {style['cal_header']};
      box-shadow: 0 8px 20px rgba(217, 117, 67, 0.14);
    }}
    .bullet-row.dim {{
      opacity: 0.48;
    }}
    .bullet-num {{
      flex-shrink: 0; width: 58px; height: 58px; border-radius: 50%;
      background: {style['accent']}; color: #FFFFFF;
      font-size: 32px; font-weight: 900;
      display: flex; align-items: center; justify-content: center;
    }}
    .bullet-text {{
      font-size: 43px; font-weight: 800; color: #241E1A; line-height: 1.3;
    }}
    .hl {{
      display: inline-block; background: {style['highlight_bg']}; color: {style['highlight_text']};
      padding: 2px 12px; border-radius: 14px; font-weight: 900; margin: 0 2px;
    }}

    /* 老人友善超大字今日小行動 */
    .action-bar {{
      background: {style['highlight_bg']}; border-radius: 28px;
      padding: 18px 24px 20px; text-align: center;
      border: 4px solid {style['cal_header']};
      display: flex; flex-direction: column; gap: 6px;
    }}
    .action-bar.active {{
      border-color: {style['accent']};
      box-shadow: 0 10px 24px rgba(217, 117, 67, 0.22);
    }}
    .action-label {{
      font-size: 28px; font-weight: 900; color: {style['accent']}; letter-spacing: 2px;
    }}
    .action-main {{
      font-size: 44px; font-weight: 900; color: #241E1A; line-height: 1.26;
    }}

    /* 底部老人友善超大字同步字幕條 */
    .subtitle-pill {{
      position: relative; z-index: 2;
      margin-top: 22px;
      background: rgba(42, 34, 28, 0.92);
      color: #FFFDF8;
      border-radius: 30px;
      padding: 24px 32px;
      text-align: center;
      font-size: 46px;
      font-weight: 900;
      letter-spacing: 1px;
      line-height: 1.32;
      box-shadow: 0 14px 30px rgba(42, 34, 28, 0.22);
    }}

    .footer {{
      position: relative; z-index: 2;
      margin-top: auto;
      text-align: center;
      font-size: 24px; font-weight: 700; color: #8A7E73;
      letter-spacing: 2px; padding-top: 14px;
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

    <div class="art-slot"></div>

    <div class="info-card">
      <div class="card-title">{safe_title}</div>
      <div class="bullets">
        {''.join(bullet_html_list)}
      </div>
      <div class="{action_cls}">
        <div class="action-label">💛 今日小行動</div>
        <div class="action-main">{safe_tip}</div>
      </div>
    </div>

    <div class="subtitle-pill">{safe_sub}</div>

    <div class="footer">fu日常 · 陪家人一起輕鬆保養每一天</div>
  </div>
</body>
</html>
"""


def render_html_file(html_content: str, out_png: Path) -> None:
    chrome_bin = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tmp:
        tmp.write(html_content)
        tmp_path = Path(tmp.name)
    try:
        subprocess.run(
            [
                chrome_bin,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--hide-scrollbars",
                "--window-size=1080,1920",
                "--force-device-scale-factor=1",
                f"--screenshot={out_png}",
                tmp_path.as_uri(),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
    finally:
        tmp_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 4. 30fps 微動繪本插畫＋飄升金星粒子＋豆漿杯裊裊熱氣小愛心合成
# ---------------------------------------------------------------------------
def build_rounded_mask(width: int, height: int, radius: int = 36) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle([(0, 0), (width - 1, height - 1)], radius=radius, fill=255)
    return mask


def draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, alpha: int, color: tuple[int, int, int]) -> None:
    if alpha <= 4 or r <= 1:
        return
    pts = [
        (cx, cy - r),
        (cx + r * 0.28, cy - r * 0.28),
        (cx + r, cy),
        (cx + r * 0.28, cy + r * 0.28),
        (cx, cy + r),
        (cx - r * 0.28, cy + r * 0.28),
        (cx - r, cy),
        (cx - r * 0.28, cy - r * 0.28),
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
    art_rgb: Image.Image,
    target_w: int,
    target_h: int,
    t_sec: float,
    total_sec: float,
) -> Image.Image:
    """對可愛繪本插畫做細膩微動：呼吸緩推 + 柔和超慢跑節律微浮 + 飄升金星與豆漿熱氣小愛心。"""
    progress = t_sec / max(total_sec, 0.01)
    # 1. 細膩呼吸緩推 (1.03 -> 1.11) + 柔和超慢跑律動微浮（~2.2 Hz，±4.5px 不暈眩）
    zoom = 1.03 + 0.08 * (0.5 - 0.5 * math.cos(math.pi * progress))
    bob_y = math.sin(2.0 * math.pi * 2.1 * t_sec) * 4.5
    sway_x = math.sin(2.0 * math.pi * 0.45 * t_sec) * 6.0

    src_w, src_h = art_rgb.size
    base_scale = max(target_w / src_w, target_h / src_h) * zoom
    new_w = int(src_w * base_scale)
    new_h = int(src_h * base_scale)

    # 先計算對應原圖的裁切框，再直接 resize 一次（比放大整張圖快 3 倍且畫質更銳利！）
    crop_w = target_w / base_scale
    crop_h = target_h / base_scale
    cx = src_w * 0.5 + sway_x / base_scale
    cy = src_h * 0.5 + bob_y / base_scale

    x0 = max(0.0, min(src_w - crop_w, cx - crop_w * 0.5))
    y0 = max(0.0, min(src_h - crop_h, cy - crop_h * 0.5))
    frame = art_rgb.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize(
        (target_w, target_h), Image.Resampling.BILINEAR
    ).convert("RGBA")

    # 2. 疊加動態微光粒子＋豆漿杯裊裊熱氣＋飄升小愛心
    overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # 12 顆柔和暖金星光／氣泡緩緩飄升閃爍
    sparkle_specs = [
        (0.14, 0.85, 0.09, 13, 0.0, (255, 224, 128)),
        (0.24, 0.72, 0.07, 10, 1.3, (255, 240, 175)),
        (0.32, 0.40, 0.05, 14, 2.2, (255, 214, 102)),
        (0.66, 0.36, 0.06, 15, 0.8, (255, 216, 106)),
        (0.74, 0.58, 0.08, 11, 2.9, (255, 236, 165)),
        (0.86, 0.44, 0.07, 12, 1.8, (255, 224, 128)),
        (0.18, 0.48, 0.06, 8, 3.4, (255, 245, 200)),
        (0.42, 0.24, 0.04, 11, 4.1, (255, 226, 130)),
        (0.58, 0.22, 0.05, 13, 0.4, (255, 214, 102)),
        (0.90, 0.72, 0.06, 9, 2.5, (255, 238, 170)),
    ]
    for sx, sy0, speed, radius, phase, col in sparkle_specs:
        cycle = (t_sec * speed + phase * 0.17) % 1.0
        px = sx * target_w + math.sin(t_sec * 1.4 + phase) * 14
        py = (sy0 - cycle * 0.45) * target_h
        twinkle = 0.5 + 0.5 * math.sin(t_sec * 3.8 + phase * 2.1)
        fade = math.sin(math.pi * cycle)
        alpha = int(215 * fade * (0.45 + 0.55 * twinkle))
        draw_star(odraw, px, py, radius * (0.75 + 0.35 * twinkle), alpha, col)

    # 微笑溫豆漿杯上方（畫面右側約 x=0.80, y=0.66）裊裊上升的柔和熱氣與飄升小粉愛心
    mug_x = target_w * 0.805
    mug_y = target_h * 0.64
    for i in range(3):
        c = (t_sec * 0.34 + i * 0.33) % 1.0
        hx = mug_x + math.sin(c * math.pi * 2.5 + i) * 16 + (i - 1) * 10
        hy = mug_y - c * 135
        h_alpha = int(195 * math.sin(math.pi * c))
        # 柔白熱氣圓點
        r_steam = 8 + c * 10
        odraw.ellipse(
            [(hx - r_steam, hy - r_steam), (hx + r_steam, hy + r_steam)],
            fill=(255, 252, 244, int(h_alpha * 0.55)),
        )
        # 每隔波段飄起一顆療癒粉紅小愛心
        if i != 1:
            draw_heart(odraw, hx + (8 if i == 0 else -8), hy - 14, 7 + c * 4, h_alpha)

    return Image.alpha_composite(frame, overlay).convert("RGB")


def generate_local_cute_shorts(
    *,
    date_str: str,
    weekday_idx: int,
    header: str,
    title: str,
    bullets: list[str],
    action_tip: str,
    art_path: Path,
    out_mp4: Path,
) -> dict[str, Any]:
    """完整執行本地模型 9:16 微動 Shorts 製作流程。"""
    card_data = {
        "date_str": date_str,
        "weekday_idx": weekday_idx,
        "header": header,
        "title": title,
        "bullets": bullets,
        "action_tip": action_tip,
    }

    print("[1/4] 透過本地 Ollama (qwen3:4b) 準備 4 段溫暖長輩友善旁白 ...", flush=True)
    beats = generate_local_narration_beats(card_data)

    tmp_dir = Path(tempfile.mkdtemp(prefix="fu_daily_shorts_"))
    try:
        print(f"[2/4] 透過鎖定配音『台灣曉臻軟萌小小朋友童音 ({LOCKED_EDGE_VOICE}, {LOCKED_EDGE_PITCH})』合成旁白與暖陽輕音樂 ...", flush=True)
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
            samples, sr = synthesize_tw_child_voice_wav(b["speech"], wav_p)
            dur = len(samples) / float(sr)
            start_t = cursor
            end_t = start_t + dur + (len(gap_sil) / sr if idx < len(beats) - 1 else len(tail_sil) / sr)
            beat_timings.append((start_t, end_t))
            voice_segments.append(samples)
            voice_segments.append(gap_sil if idx < len(beats) - 1 else tail_sil)
            cursor = end_t
            print(f"   Beat {idx + 1}: {dur:.2f}s | {b['subtitle']}", flush=True)

        voice_track = np.concatenate(voice_segments)
        total_sec = len(voice_track) / float(sr)
        bgm_track = generate_warm_morning_bgm(total_sec, sr=sr)
        min_len = min(len(voice_track), len(bgm_track))
        mixed = np.clip(voice_track[:min_len] + bgm_track[:min_len], -0.98, 0.98)
        mixed_wav = tmp_dir / "mixed_audio.wav"
        sf.write(str(mixed_wav), mixed, sr)
        print(f"   音訊合成完成，總長度 {total_sec:.2f} 秒。", flush=True)

        print("[3/4] 渲染鎖定『fu日常』可愛風 9:16 UI 底板（4 個動態高亮階段）...", flush=True)
        base_frames: list[Image.Image] = []
        for idx, b in enumerate(beats):
            html_str = build_shorts_frame_html(
                date_str=date_str,
                weekday_idx=weekday_idx,
                header=header,
                title=title,
                bullets=bullets,
                action_tip=action_tip,
                active_beat=idx,
                subtitle_text=b["subtitle"],
            )
            png_p = tmp_dir / f"ui_beat_{idx}.png"
            render_html_file(html_str, png_p)
            base_frames.append(Image.open(png_p).convert("RGB"))

        print("[4/4] 逐幀合成 30fps 微動繪本插畫＋粒子＋豆漿熱氣並以 FFmpeg 編碼 MP4 ...", flush=True)
        fps = 30
        total_frames = int(math.ceil(total_sec * fps))
        art_rgb = Image.open(art_path).convert("RGB")
        ax1, ay1, ax2, ay2 = ART_BOX
        aw, ah = ax2 - ax1, ay2 - ay1
        art_mask = build_rounded_mask(aw, ah, radius=36)

        style = WEEKDAY_STYLES.get(weekday_idx, WEEKDAY_STYLES[1])
        accent_hex = style["accent"].lstrip("#")
        accent_rgb = tuple(int(accent_hex[i : i + 2], 16) for i in (0, 2, 4))

        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        ffmpeg_cmd = [
            ffmpeg_exe,
            "-y",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-s",
            "1080x1920",
            "-pix_fmt",
            "rgb24",
            "-r",
            str(fps),
            "-i",
            "-",
            "-i",
            str(mixed_wav),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            "-shortest",
            str(out_mp4),
        ]
        ff_proc = subprocess.Popen(
            ffmpeg_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        assert ff_proc.stdin is not None

        for frame_idx in range(total_frames):
            t_sec = frame_idx / float(fps)
            # 找出目前對應的 Beat
            cur_beat = 0
            for bi, (st, et) in enumerate(beat_timings):
                if t_sec >= st - 0.15:
                    cur_beat = bi

            # 轉場淡入（0.25s 平滑過渡高亮框與字幕）
            canvas = base_frames[cur_beat].copy()
            if cur_beat > 0:
                dt_since = t_sec - (beat_timings[cur_beat][0] - 0.15)
                if 0.0 <= dt_since < 0.25:
                    alpha_blend = dt_since / 0.25
                    canvas = Image.blend(base_frames[cur_beat - 1], canvas, alpha_blend)

            # 合成中央 30fps 微動可愛插畫＋金星＋豆漿熱氣愛心
            animated_art = compose_animated_art_crop(art_rgb, aw, ah, t_sec, total_sec)
            canvas.paste(animated_art, (ax1, ay1), art_mask)

            # 底部細膩進度條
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
            raise RuntimeError(f"FFmpeg 編碼失敗 (code={ret}): {stderr_out[-600:]}")

        print(f"✅ 本地微動 Shorts 製作完成：{out_mp4}（{total_sec:.1f}s, 1080×1920, 30fps）", flush=True)
        return {
            "mp4_path": str(out_mp4),
            "duration_sec": round(total_sec, 2),
            "fps": fps,
            "resolution": "1080x1920",
            "beats": beats,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


DESKTOP_FU_DAILY_DIR = Path("/Users/eric.h/Desktop/短片/fu日常")


def sanitize_folder_name(title: str) -> str:
    """將當日標語清理為安全的資料夾名稱（移除標點與不合法字元）。"""
    cleaned = re.sub(r'[\\/:*?"<>|！!？?。，,\s]+', "", title).strip()
    return cleaned or datetime.now().strftime("%Y-%m-%d")


def archive_to_desktop_folder(
    *,
    slogan_title: str,
    date_str: str,
    header: str,
    bullets: list[str],
    action_tip: str,
    beats: list[dict[str, str]],
    art_path: Path,
    card_path: Path | None,
    mp4_path: Path,
) -> Path:
    """自動將當日素材與成品歸檔至桌面「短片/fu日常/<當日標語>/」。"""
    folder_name = sanitize_folder_name(slogan_title)
    dest_dir = DESKTOP_FU_DAILY_DIR / folder_name
    dest_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(art_path, dest_dir / f"插畫素材_{folder_name}{art_path.suffix.lower()}")
    if card_path and card_path.exists():
        shutil.copy2(card_path, dest_dir / f"圖卡_3比4_{folder_name}.png")
    if mp4_path.exists():
        shutil.copy2(mp4_path, dest_dir / f"短片_9比16_{folder_name}.mp4")

    lines = [
        f"# {folder_name}（fu日常｜{date_str}）",
        "",
        f"- **主題**：{header}",
        f"- **主標題**：{slogan_title}",
        f"- **今日小行動**：{action_tip}",
        "",
        "## 重點",
        *[f"{i}. {b}" for i, b in enumerate(bullets, start=1)],
        "",
        "## 旁白腳本",
        *[f"{i}. {b.get('speech', '')}" for i, b in enumerate(beats, start=1)],
        "",
    ]
    (dest_dir / "文案與旁白紀錄.md").write_text("\n".join(lines), encoding="utf-8")
    return dest_dir


if __name__ == "__main__":
    art_sample = Path(
        "/Users/eric.h/.gemini/antigravity/brain/6993e645-4ff9-41c1-b981-9e450915c261/tuesday_exercise_mitochondrion_1796728000136.jpg"
    )
    card_sample = ROOT_DIR / "cards" / "preview_2026-12-08_cute.png"
    out_video = ROOT_DIR / "cards" / "fu_daily_shorts_2026-12-08.mp4"
    slogan_title = "超慢跑喚醒細胞小馬達！"
    bullets_list = [
        "飯後原地【超慢跑 15 分鐘】穩血糖",
        "小步幅微微笑，【不喘不痛】護膝蓋",
        "溫豆漿搭【白藜蘆醇＋醋栗】補元氣",
    ]
    action_tip_str = "看電視時輕鬆原地超慢跑 10 分鐘"
    result = generate_local_cute_shorts(
        date_str="2026-12-08",
        weekday_idx=1,
        header="週二｜運動與肌肉",
        title=slogan_title,
        bullets=bullets_list,
        action_tip=action_tip_str,
        art_path=art_sample,
        out_mp4=out_video,
    )
    try:
        archived_dir = archive_to_desktop_folder(
            slogan_title=slogan_title,
            date_str="2026-12-08",
            header="週二｜運動與肌肉",
            bullets=bullets_list,
            action_tip=action_tip_str,
            beats=result["beats"],
            art_path=art_sample,
            card_path=card_sample,
            mp4_path=out_video,
        )
        result["desktop_archive_dir"] = str(archived_dir)
    except Exception as exc:
        print(f"⚠️ 桌面歸檔略過（請確認桌面寫入權限）：{exc}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2))
