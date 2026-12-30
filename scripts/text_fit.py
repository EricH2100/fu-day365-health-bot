#!/usr/bin/env python3
"""共用標題與文字長度防截斷工具（零依賴）。

解決兩大問題：
  1. 徹底禁止硬切 [:18] / [:22] 造成中文字斷在半句（例如「心血管疾病不再恐」）。
  2. 依據中英文視覺寬度自動微調圖卡標題與小行動字級，搭配 CSS text-wrap: balance，
     確保 10～16 字一行俐落呈現，較長完整句也不會切字或落單字換行。
"""

from __future__ import annotations

import re
from typing import Callable


def visual_length(text: str) -> float:
    """估算繁體中文標題的視覺全形字數（全形字 1.0、半形英數空白 0.55）。"""
    total = 0.0
    for ch in text.strip():
        if ord(ch) < 128:
            total += 0.55
        else:
            total += 1.0
    return total


def clean_bullet_prefix(text: str) -> str:
    """清除模型偶爾誤附的『第 1 條』『1.』『①』等重複編號前綴。"""
    cleaned = re.sub(r"^\s*(?:第\s*[1-9一二三]\s*條\s*[：:、.\-]?\s*|[①②③④⑤]\s*|[1-9][.、)）]\s*)", "", text)
    return cleaned.strip()


def trim_at_boundary_only(text: str, max_chars: int) -> str:
    """若非必要絕不截字；僅在極端超長時優先於標點斷句，避免硬斷在詞彙中間。"""
    s = text.strip()
    if len(s) <= max_chars:
        return s

    # 優先找 max_chars 內最後一個自然斷句標點
    best_cut = -1
    for m in re.finditer(r"[！？。，：；、\s]", s[: max_chars + 1]):
        pos = m.start()
        if pos >= max(6, max_chars // 2):
            best_cut = pos
    if best_cut != -1:
        candidate = s[:best_cut].rstrip("，：；、 ")
        if candidate:
            return candidate

    # 退一步：在 max_chars + 6 內找第一個完整收尾標點，保留完整語意
    for m in re.finditer(r"[！？。]", s[max_chars : max_chars + 8]):
        return s[: max_chars + m.end()].strip()

    return s


def fit_complete_text(
    text: str,
    *,
    target_max: int,
    hard_max: int,
    kind_label: str = "標題",
    rewrite_fn: Callable[[str], str] | None = None,
    strip_brackets: bool = False,
) -> str:
    """確保標題／小行動／字幕精簡且 100% 語意完整，絕不出現斷半字。"""
    cleaned = re.sub(r"[*#`「」『』《》\r\n]+", "", (text or "").strip())
    if strip_brackets:
        cleaned = re.sub(r"[【】]", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if not cleaned:
        return ""

    if len(cleaned) <= target_max:
        return cleaned

    # 若略超出理想長度且提供改寫回呼，請雲端模型用 1 秒內精煉成完整短句
    if rewrite_fn is not None:
        try:
            prompt = (
                f"請將以下台灣繁體中文{kind_label}精簡改寫為「{max(6, target_max - 4)}～{target_max} 字以內」的完整句子，"
                f"必須保留核心意思、自然順口、不可截斷半句或加引號，只輸出改寫後的單行純文字：\n{cleaned}"
            )
            rewritten = re.sub(r"[*#`「」『』《》\r\n]+", "", (rewrite_fn(prompt) or "").strip())
            if strip_brackets:
                rewritten = re.sub(r"[【】]", "", rewritten)
            rewritten = rewritten.splitlines()[0].strip() if rewritten else ""
            if 5 <= len(rewritten) <= hard_max:
                return rewritten
        except Exception:
            pass

    # 若未超過硬上限，直接完整保留（交給圖卡自動縮字排版），絕不攔腰切斷
    if len(cleaned) <= hard_max:
        return cleaned

    return trim_at_boundary_only(cleaned, hard_max)


def calc_title_font_size(title: str, base_size: int = 50) -> int:
    """依標題視覺長度回傳最美觀的字級（px），防止孤字換行或超出容器。"""
    vlen = visual_length(title)
    if vlen <= 13.5:
        return base_size
    if vlen <= 15.5:
        return max(38, base_size - 5)
    if vlen <= 17.5:
        return max(36, base_size - 10)
    if vlen <= 22.0:
        return max(34, base_size - 12)
    return max(32, base_size - 16)


def calc_tip_font_size(tip: str, base_size: int = 44) -> int:
    """依底部行動條／考點速記視覺長度自動微調字級（px）。"""
    vlen = visual_length(tip)
    if vlen <= 16.5:
        return base_size
    if vlen <= 21.0:
        return max(34, base_size - 6)
    if vlen <= 26.0:
        return max(32, base_size - 10)
    return max(28, base_size - 14)
