#!/usr/bin/env python3
"""食品加工科高一｜0 元全雲端每日小知識圖卡與 LINE 推播腳本（中午 12:00 推播・不生成影片）。

全雲端 0 元架構：
  1. Cloudflare Workers AI 免費 70B（備援 Gemini 免費層）
     -> 依台灣 108 課綱高一食品加工科週主題輪換，產出：
        - 黃金三段式精簡 LINE 推播文案（破題＋核心原理／觀念對照＋今日 10 秒快問快答）
        - 自動揭曉「前一天」快問快答答案與白話解析
        - 3:4 知識圖卡重點與「📌 考點速記」
        - Obsidian 專享詳版（課本學理延伸、易混淆觀念對照、高一／丙級常見考題）
  2. Cloudflare Workers AI Flux + Playwright -> 雲端渲染 1080x1440 (3:4) 知識圖卡 PNG
  3. LINE Messaging API -> 單次請求發送 [3:4 知識圖卡 + 精簡黃金三段文案] 給指定對象（LINE_TARGET_ID）
  4. 歸檔至 food_archive/YYYY-MM-DD.json 與 food_cards/YYYY-MM-DD.png，供 Mac 本機靜默同步回
     Obsidian（100學習/170 食品加工每日小知識）與桌面（短片/fu日常/食品加工小知識），且無暫存殘留。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(dotenv_path: Path | str | None = None) -> bool:  # type: ignore[misc]
        p = Path(dotenv_path) if dotenv_path else Path(".env")
        if not p.exists():
            return False
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
        return True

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

from render_food_card import render_food_study_card  # noqa: E402
from text_fit import clean_bullet_prefix, fit_complete_text  # noqa: E402

PROMPT_PATH = ROOT_DIR / "prompts" / "food_study_skill.md"
HISTORY_PATH = ROOT_DIR / "data" / "food_history.json"
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_food_payload.json"
ARCHIVE_DIR = ROOT_DIR / "food_archive"
CARDS_DIR = ROOT_DIR / "food_cards"

TEXT_MODEL = "gemini-2.5-flash"
CF_TEXT_MODEL = os.getenv("CF_STUDY_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip() or "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
CF_LIGHT_MODEL = "@cf/meta/llama-3.1-8b-instruct-fast"
WEEKDAY_NAMES = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

WEEKDAY_THEMES: dict[int, dict[str, Any]] = {
    0: {
        "tag": "週一｜食品概論",
        "category": "食品概論",
        "focus": "食品保藏原理、水活性 Aw、殺菌分類、包裝與食品標示。",
        "seed_topics": [
            {
                "topic": "水活性 Aw 與含水量的差別（為何果醬含水高卻耐放）",
                "facts": "水活性（Aw，範圍 0～1）代表微生物可利用的「自由水」比例，而非總含水量。一般細菌需 Aw>0.90、酵母菌>0.88、黴菌>0.80 才能生長；果醬雖含水約 30%–40%，但高糖份抓住自由水使 Aw 降至 0.80 以下，因此不易腐敗。",
            },
            {
                "topic": "巴氏殺菌（鮮奶）與 UHT 超高溫瞬間殺菌（保久乳）差別",
                "facts": "巴氏殺菌（如 LTLT 63°C/30分、HTST 72°C/15秒）只殺滅病原菌、保留風味與部分耐熱菌，故鮮奶須 7°C 以下冷藏且效期短；UHT（130°C–150°C/2–5秒）搭配無菌充填達商業滅菌，故保久乳不加防腐劑也能室溫保存數月。",
            },
            {
                "topic": "冷藏抑菌與冷凍結冰晶對食品組織的影響",
                "facts": "冷藏（0°C–7°C）與冷凍（-18°C 以下）皆為「抑菌」而非「滅菌」。快速冷凍（迅速通過 -1°C～-5°C 最大冰晶生成帶）形成細小冰晶，較不破壞細胞壁、解凍滴水少；慢速冷凍冰晶粗大易造成口感軟爛。",
            },
            {
                "topic": "真空包裝為什麼仍要冷藏（肉毒桿菌厭氧特性）",
                "facts": "抽真空能抑制好氧性黴菌與油脂氧化，但無法殺死厭氧性的「肉毒桿菌」孢子。低酸性（pH>4.6）、高水活性（Aw>0.85）的真空即食食品若放室溫，恐產生致命神經毒素，必須全程冷藏或經高溫商業滅菌。",
            },
            {
                "topic": "食品標示上的成分表排列順序與過敏原強制標示",
                "facts": "依台灣《食安法》，包裝食品內容物名稱須依「含量由高到低」排列，讓消費者一眼看懂主原料；此外台灣強制標示 11 大類過敏原（如甲殼類、芒果、花生、牛奶羊奶、蛋、堅果、芝麻、含麩質穀物、大豆、魚類、亞硫酸鹽類）。",
            },
        ],
        "default_scene": "a charming pastel watercolor kitchen table with glass jars of fruit jam, a milk bottle, thermometer, and fresh ingredients under cozy morning sunlight",
    },
    1: {
        "tag": "週二｜營養學",
        "category": "營養學",
        "focus": "六大類營養素、熱量 4-4-9 計算、維生素保存、蛋白質與脂質特性。",
        "seed_topics": [
            {
                "topic": "熱量 4-4-9 計算公式與營養標示判讀",
                "facts": "三大產熱營養素每公克提供熱量：醣類（碳水化合物）4 大卡、蛋白質 4 大卡、脂肪 9 大卡（酒精 7 大卡但非營養素）。看營養標示時要特別注意「每一份量」與「本包裝含幾份」，整包吃完需乘上份數。",
            },
            {
                "topic": "水溶性維生素與脂溶性維生素烹調流失差異",
                "facts": "水溶性維生素（B 群、維生素 C）易溶於水且怕高溫久煮，蔬菜建議「先洗後切、快炒少水」減少流失；脂溶性維生素（A、D、E、K）需搭配適量油脂才好吸收，且過量容易囤積體內。",
            },
            {
                "topic": "完全蛋白質與不完全蛋白質的胺基酸互補",
                "facts": "含有人體全部必需胺基酸且比例均衡者為「完全蛋白質」（如雞蛋、牛奶、魚肉、黃豆）；穀類缺離胺酸、豆類缺甲硫胺酸，兩者搭配（如五穀飯配豆腐）可產生「蛋白質互補作用」，提升營養價值。",
            },
            {
                "topic": "飽和脂肪、不飽和脂肪與反式脂肪的差異",
                "facts": "飽和脂肪（如豬油、奶油）室溫多為固態、較穩定但攝取過多易升壞膽固醇；不飽和脂肪（如橄欖油、魚油）含雙鍵、室溫多液態但較易氧化；人工部分氫化產生的反式脂肪對心血管風險最高，台灣已禁用不完全氫化油。",
            },
            {
                "topic": "膳食纖維（水溶性 vs 非水溶性）的生理功能",
                "facts": "膳食纖維無法被人體小腸酵素消化，但不等於沒用：水溶性纖維（如燕麥 β-葡聚醣、果膠）可延緩血糖上升與吸附膽固醇；非水溶性纖維（如菜梗、麩皮）能增加糞便體積、促進腸道蠕動。",
            },
        ],
        "default_scene": "a bright pastel illustration of colorful healthy balanced food bowls with eggs, avocado, whole grains, fresh vegetables, and warm sunlight on a wooden table",
    },
    2: {
        "tag": "週三｜烘焙與加工實習",
        "category": "烘焙與加工實習",
        "focus": "麵粉筋度、酵母發酵、蛋白打發、烘焙百分比與麵糰攪拌階段。",
        "seed_topics": [
            {
                "topic": "高筋、中筋、低筋麵粉的蛋白質含量與用途",
                "facts": "麵粉依蛋白質含量分類：高筋麵粉約 11.5%–13.5% 以上，加水攪拌易形成強韌麵筋網（麥穀蛋白＋麥膠蛋白），適合吐司麵包；中筋約 9.5%–11.5%，適合饅頭麵條；低筋約 7%–9%，不易出筋，適合海綿蛋糕與酥脆餅乾。",
            },
            {
                "topic": "烘焙百分比（以麵粉總重為 100%）怎麼算",
                "facts": "烘焙配方使用「烘焙百分比」，固定將「麵粉總重」定為 100%，其餘材料以對麵粉的比例表示（總百分比一定超過 100%）。例如麵粉 500g、水 65%，則水量為 500×65%=325g，方便依產量快速等比縮放。",
            },
            {
                "topic": "酵母發酵最適溫度（27°C–30°C）與失活溫度",
                "facts": "麵包酵母屬於真菌，最適發酵溫度約 27°C–30°C（最終發酵約 35°C–38°C、濕度 75%–85%）；低於 4°C 幾乎休眠，超過 50°C 活性急降，達 60°C 以上即死亡。若水溫太燙會直接把酵母燙死導致發不起來。",
            },
            {
                "topic": "蛋白打發為什麼不能沾到一滴油或蛋黃",
                "facts": "蛋白打發靠蛋白質包覆空氣形成氣泡膜；油脂或蛋黃中的脂肪會破壞氣泡表面張力導致消泡打不發。戚風蛋糕常打到「濕性發泡（微彎勾）」或「硬性發泡（直立尖角）」，加少許塔塔粉或檸檬汁可讓泡沫更穩定。",
            },
            {
                "topic": "麵糰攪拌四階段（拾起、捲起、擴展、完成）",
                "facts": "麵包攪拌依序經歷：拾起階段（成糰粗糙）→捲起階段（離開缸壁）→擴展階段（可拉膜但破口呈鋸齒，適合甜麵包或中種）→完成階段（可拉出光滑透光薄膜、破口圓滑，適合吐司）。攪拌過度則麵筋斷裂變黏塌。",
            },
        ],
        "default_scene": "a warm cozy Japanese bakery workbench with freshly baked golden bread loaves, flour sifter, whisk, measuring scale, and dough rising in a ceramic bowl",
    },
    3: {
        "tag": "週四｜生活食品科學",
        "category": "生活食品科學",
        "focus": "梅納反應與焦糖化、酵素性褐變、澱粉糊化與老化、乳化作用與蛋白質變性。",
        "seed_topics": [
            {
                "topic": "梅納反應與焦糖化反應的差別（為何刷蛋液更好上色）",
                "facts": "兩者都是「非酵素性褐變」：梅納反應需要「還原糖＋胺基酸（蛋白質）」共同參與（約 140°C 以上反應劇烈），產生焦褐與烤麵包堅果香；焦糖化只需「純糖」高溫加熱（蔗糖約 160°C 以上）即可發生，不需蛋白質。",
            },
            {
                "topic": "蘋果切開為什麼會變黑（酵素性褐變與防褐變法）",
                "facts": "蘋果、馬鈴薯切開後，細胞內的「多酚類物質」接觸空氣中的氧氣，在「多酚氧化酶（PPO）」催化下氧化成褐色醌類。防止方式包含：泡維生素 C／檸檬酸水（降 pH 與抗氧化）、泡鹽水隔絕氧氣，或殺菁熱燙讓酵素失活。",
            },
            {
                "topic": "澱粉糊化與老化回生（為何麵包放冷藏反而變硬）",
                "facts": "生澱粉（β-澱粉）加水加熱會吸水膨脹糊化成柔軟好消化的 α-澱粉；但冷卻放久澱粉分子重新排列變硬即「老化（回生）」。澱粉在 2°C–4°C 冷藏溫度老化最快！所以麵包短期放室溫、長期要放 -18°C 冷凍而非冷藏。",
            },
            {
                "topic": "乳化作用：美乃滋如何讓油跟醋和平共處",
                "facts": "油與水原本互不相溶，但蛋黃富含「卵磷脂」這種天然乳化劑，分子同時具有「親水端」與「親油端」，能把微小油滴穩定包覆分散在醋與水中（水中油型 O/W 乳化液），這就是美乃滋滑順不分層的秘密。",
            },
            {
                "topic": "蛋白質熱變性與凝固（溫泉蛋蛋白嫩、蛋黃濃稠的秘密）",
                "facts": "蛋黃約在 65°C–70°C 開始凝固，蛋白則約在 60°C–65°C 先開始變白、至 80°C 才完全變硬。將雞蛋泡在約 65°C–68°C 溫水中定溫加熱，就能利用蛋黃與蛋白凝固溫度差做出「蛋白半熟滑嫩、蛋黃濃稠」的溫泉蛋。",
            },
        ],
        "default_scene": "a cheerful pastel food science lab desk with golden toasted bread, sliced crisp apples, tiny glass flasks, honey jar, and soft warm studio lighting",
    },
    4: {
        "tag": "週五｜食品安全與衛生",
        "category": "食品安全與衛生",
        "focus": "危險溫度帶、常見食品中毒菌、生熟食交叉污染、食品添加物與 GHP。",
        "seed_topics": [
            {
                "topic": "食品危險溫度帶 7°C–60°C 與熟食 2 小時原則",
                "facts": "多數食品中毒菌在 7°C–60°C（尤其 20°C–50°C）繁殖最快速，稱為「危險溫度帶」。熟食室溫放置不可超過 2 小時（夏天高於 32°C 縮短為 1 小時），熱存須高於 60°C、冷藏須低於 7°C。",
            },
            {
                "topic": "腸炎弧菌（海鮮嗜鹽菌）與金黃色葡萄球菌差別",
                "facts": "腸炎弧菌常見於生鮮海產，屬嗜鹽菌（2%–5% 鹽水長最好）、怕清水與高溫，清水洗淨並徹底加熱即可殺滅；金黃色葡萄球菌常來自手部化膿傷口，會產生「耐熱腸毒素」，煮沸也難以破壞，故傷口務必包紮戴手套。",
            },
            {
                "topic": "隔夜飯常見的仙人掌桿菌為何復熱仍可能中毒",
                "facts": "仙人掌桿菌常附著於米飯、澱粉類，能形成耐熱芽孢。若煮熟米飯在室溫放太久，芽孢會萌發繁殖並產生「耐熱嘔吐毒素」，即使隔天重新炒熱或微波，毒素仍可能殘留，所以米飯冷卻後應儘速分裝冷藏。",
            },
            {
                "topic": "預防交叉污染：砧板分色與冰箱由上而下擺放",
                "facts": "交叉污染指生食病原菌透過雙手、刀具或砧板沾染到熟食。廚房應落實生熟食分開處理（不同顏色砧板），冰箱內「即食熟食放上層、生肉海鮮密封放下層」，避免生鮮血水滴落污染熟食。",
            },
            {
                "topic": "合法食品添加物的正面表列原則與常見分類",
                "facts": "台灣對食品添加物採「正面表列」管理，只有衛福部核准的品項、範圍與限量才能使用。常見如防腐劑（抑制微生物，如己二烯酸）、抗氧化劑（防油脂酸敗，如維生素 E）、膨脹劑與乳化劑，合法合量使用才安全。",
            },
        ],
        "default_scene": "a clean bright pastel kitchen hygiene illustration with separate color-coded cutting boards, sparkling fresh vegetables, digital food thermometer, and sunny window",
    },
    5: {
        "tag": "週六｜證照常考點",
        "category": "證照常考點",
        "focus": "烘焙食品丙級（麵包／餅乾類）必考學科與術科觀念。",
        "seed_topics": [
            {
                "topic": "小蘇打與泡打粉的產氣原理與使用時機（丙級必考）",
                "facts": "小蘇打（碳酸氫鈉，純鹼性）單獨加熱會殘留碳酸鈉鹼味與黃斑，因此通常要「搭配酸性食材」（如優格、檸檬汁、黑糖、可可粉）酸鹼中和產生 CO2；泡打粉（發粉）則是「小蘇打＋酸性鹽＋澱粉」複方，已自帶酸性成分，只需遇水與受熱就能直接產氣，不需額外加酸！",
            },
            {
                "topic": "鹽在麵包中的 4 大功能（烘焙丙級必背）",
                "facts": "鹽在麵包配方通常佔麵粉重 1.5%–2%，具有 4 大核心功能：1.強化麵筋（增加彈性與韌性）2.調節酵母發酵速度（抑制發酵過快）3.抑制雜菌滋生 4.提味並改善表皮色澤。若完全忘記加鹽，麵糰會發酵過快、軟黏無彈性且表皮蒼白！",
            },
            {
                "topic": "麵包製作「理想水溫」與攪拌摩擦係數觀念",
                "facts": "直接法麵包理想終溫約 26°C–28°C。理想水溫公式＝（理想終溫×3）－（室溫＋粉溫＋摩擦係數）。因為攪拌機轉動會摩擦生熱，夏天常須用冰水降溫，避免麵糰過熱導致酵母過度發酵變酸、組織粗糙。",
            },
            {
                "topic": "烘焙損耗計算與麵糰分割重量（丙級術科陷阱）",
                "facts": "烘烤時水分蒸發與發酵耗糖會造成「烤焙損耗」（吐司約 8%–12%、甜麵包約 10%–12%）。若題目要求成品重 450g、損耗率 10%，分割生麵糰重量須用「450 ÷ (1 - 0.10) = 500g」，不可錯算成 450 × 1.10！",
            },
            {
                "topic": "餅乾糖油拌合法（打發奶油）為何溫度不能過高",
                "facts": "糖油拌合法靠室溫軟化奶油（約 18°C–22°C）與細砂糖攪打拌入微小空氣，使餅乾酥鬆。若奶油過度融化成液態（>28°C），就無法包住空氣，烤出來的餅乾會攤平出油、口感硬而不酥。",
            },
        ],
        "default_scene": "a cute pastel bakery classroom illustration with golden cookies on a baking tray, measuring cups, notebook with star sticker, oven mitts, and warm sunlight",
    },
    6: {
        "tag": "週日｜趣味小測驗",
        "category": "趣味小測驗",
        "focus": "跨單元趣味綜合比較與生活食安／食品科學迷思破解。",
        "seed_topics": [
            {
                "topic": "迷思破解：保久乳可以放半年是因為加了防腐劑嗎？",
                "facts": "不是！依台灣法規保久乳嚴禁添加防腐劑。它能室溫保存數個月，全靠「超高溫瞬間殺菌（UHT 130°C–150°C）」殺滅所有微生物與孢子，再搭配多層鋁箔無菌包裝完全隔絕外界細菌與光線。",
            },
            {
                "topic": "迷思破解：冷凍肉趕時間，可以直接泡溫熱水解凍嗎？",
                "facts": "不可以！泡溫熱水會讓肉的表面快速進入 7°C–60°C 危險溫度帶，表層細菌暴增而中心還沒融化，且肉汁流失嚴重。正確解凍法是：提前移至「冷藏室慢速解凍」、密封泡流動冷水，或使用微波爐解凍鍵後立刻烹調。",
            },
            {
                "topic": "迷思破解：蜂蜜放久出現白色結晶是壞掉或摻假糖嗎？",
                "facts": "不是壞掉！純蜂蜜本來就是高濃度過飽和糖液（主要含葡萄糖與果糖），當溫度低於約 14°C 或葡萄糖比例較高時（如荔枝蜜、百花蜜），葡萄糖自然會析出結晶，反而是常見的正常物理現象，隔溫水（<50°C）即可還原。",
            },
            {
                "topic": "迷思破解：蛋殼顏色（紅殼蛋 vs 白殼蛋）營養差很多嗎？",
                "facts": "沒有差別！蛋殼顏色主要取決於母雞的「品種基因」（殼腺分泌的色素不同），與蛋白質、卵磷脂等核心營養成分幾乎無關；真正影響蛋黃色澤與部分營養素的是母雞的飼料配方與新鮮度。",
            },
            {
                "topic": "迷思破解：包裝標示「無加糖」就代表零熱量、完全不含糖嗎？",
                "facts": "不一定！「無加糖」只代表加工過程沒有額外添加蔗糖或糖漿，但食材本身仍可能含天然糖分（例如 100% 果汁含果糖、無糖豆漿與鮮奶仍含蛋白質與乳糖），所以仍具有熱量，判讀時要看營養標示的「碳水化合物與糖」。",
            },
        ],
        "default_scene": "a playful pastel illustration of a cozy study desk with a warm milk glass, golden honey jar, quiz cards, cute magnifying glass, and sunlit plants",
    },
}

TW_TERM_REPLACEMENTS = [
    ("通過", "透過"),
    ("質量", "品質"),
    ("小貼士", "小撇步"),
    ("視頻", "影片"),
    ("酸奶", "優格"),
    ("土豆", "馬鈴薯"),
    ("奶酪", "起司"),
    ("黃油", "奶油"),
    ("面粉", "麵粉"),
    ("面团", "麵糰"),
    ("麵團", "麵糰"),
    ("发酵", "發酵"),
    ("蛋白质", "蛋白質"),
    ("微生物学", "微生物學"),
]


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def normalize_taiwan_zh(text: str) -> str:
    out = text
    for src, dst in TW_TERM_REPLACEMENTS:
        out = out.replace(src, dst)
    return out


def call_cloudflare_free_llm(system_instruction: str, user_prompt: str, *, model: str = CF_TEXT_MODEL) -> str:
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

    resp = requests.post(url, headers=headers, json={"messages": messages, "max_tokens": 1500}, timeout=75)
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


def call_gemini_rest_json(system_instruction: str, user_prompt: str) -> str:
    """透過免費 Gemini API（REST，免額外套件）產出高準確度食品科學 JSON。"""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未設定 GEMINI_API_KEY。")

    models_to_try = [TEXT_MODEL, "gemini-2.0-flash"]
    last_err: Exception | None = None
    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "responseMimeType": "application/json",
            },
        }
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=75)
            if resp.status_code >= 400:
                last_err = RuntimeError(f"{model_name} HTTP {resp.status_code}: {resp.text[:220]}")
                continue
            candidates = resp.json().get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts") or []
                text = "".join(str(p.get("text") or "") for p in parts).strip()
                if text:
                    return text
            last_err = RuntimeError(f"{model_name} 回傳空內容")
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Gemini REST 呼叫失敗：{last_err}")


def call_groq_free_llm(system_instruction: str, user_prompt: str) -> str:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未設定 GROQ_API_KEY。")
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": user_prompt})
    last_err: Exception | None = None
    model_specs: list[tuple[str, dict[str, Any]]] = [
        ("openai/gpt-oss-120b", {"reasoning_effort": "low"}),
        ("qwen/qwen3.8-27b", {}),
        ("openai/gpt-oss-20b", {"reasoning_effort": "low"}),
    ]
    for model_id, extra in model_specs:
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": model_id, "messages": messages, "max_tokens": 3200, **extra},
                timeout=75,
            )
            r.raise_for_status()
            choices = r.json().get("choices") or []
            if choices:
                raw_txt = str(choices[0].get("message", {}).get("content") or "")
                txt = re.sub(r"<think>[\s\S]*?</think>", "", raw_txt).strip()
                if txt:
                    print(f"✅ 已透過免費 Groq ({model_id}) 生成食品加工小知識（消耗 0 Cloudflare Neurons）！", flush=True)
                    return txt
        except Exception as exc:
            last_err = exc
            print(f"⚠️ Groq ({model_id}) 暫時不可用：{exc}", file=sys.stderr)
    raise RuntimeError(f"Groq 失敗：{last_err}")


def call_free_text_llm(client: Any, system_instruction: str, user_prompt: str) -> str:
    """優先免費 Groq（省 Cloudflare Neurons 給 Flux）→ Cloudflare → Gemini。"""
    groq_err: Exception | None = None
    if os.getenv("GROQ_API_KEY", "").strip():
        try:
            return call_groq_free_llm(system_instruction, user_prompt)
        except Exception as exc:
            groq_err = exc
            print(f"⚠️ Groq 免費通道暫時異常，自動切換 Cloudflare：{exc}", file=sys.stderr)

    cf_err: Exception | None = None
    if os.getenv("CF_ACCOUNT_ID", "").strip() and os.getenv("CF_API_TOKEN", "").strip():
        models = [CF_TEXT_MODEL] if CF_TEXT_MODEL == CF_LIGHT_MODEL else [CF_TEXT_MODEL, CF_LIGHT_MODEL]
        for cf_model in models:
            try:
                return call_cloudflare_free_llm(system_instruction, user_prompt, model=cf_model)
            except Exception as exc:
                cf_err = exc
                print(f"⚠️ Cloudflare 模型 {cf_model} 暫時不可用：{exc}", file=sys.stderr)
                if "429" in str(exc) or "10,000 neurons" in str(exc).lower() or "4006" in str(exc):
                    break

    if os.getenv("GEMINI_API_KEY", "").strip():
        return call_gemini_rest_json(system_instruction, user_prompt)

    raise RuntimeError(f"雲端文字模型皆無法呼叫（Groq: {groq_err}; Cloudflare: {cf_err}）。")


def _parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned, strict=False)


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
    HISTORY_PATH.write_text(
        json.dumps(history, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def get_previous_quiz_entry(history: dict[str, Any], today_str: str) -> dict[str, Any] | None:
    candidates = [
        e
        for e in history.get("entries", [])
        if str(e.get("date", "")) < today_str and e.get("quiz_question") and e.get("quiz_answer")
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda x: str(x.get("date", "")))
    return candidates[-1]


def _pick_seed_topic(theme: dict[str, Any], recent_titles: list[str]) -> dict[str, str] | None:
    """優先挑選尚未使用過的內建 108 課綱驗證主題，確保科學 100% 精準且不重複。"""
    used_blob = " ".join(recent_titles[-60:])
    for item in theme.get("seed_topics", []):
        topic_name = str(item.get("topic", ""))
        key_phrase = re.split(r"[（(:：]", topic_name)[0].strip()[:6]
        if key_phrase and key_phrase not in used_blob:
            return item
    return None


def generate_food_study_content(
    client: Any,
    now_tw: datetime,
    theme: dict[str, Any],
    recent_titles: list[str],
) -> dict[str, Any]:
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8") if PROMPT_PATH.exists() else ""
    recent_block = "\n".join(f"- {t}" for t in recent_titles[-45:]) if recent_titles else "（尚無歷史紀錄）"
    picked = _pick_seed_topic(theme, recent_titles)

    if picked:
        topic_instruction = (
            f"【本日指定單一主題】：{picked['topic']}\n"
            f"【標準課本事實錨點（必須 100% 嚴格遵守，絕不可顛倒因果或自行編造相反化學原理）】：\n"
            f"{picked['facts']}"
        )
    else:
        topic_instruction = (
            f"【本日自由延伸方向】：請依「{theme['focus']}」挑選一個尚未出現在歷史紀錄中的台灣高一食品加工科標準單元，"
            "嚴格確保溫度、數值與化學原理完全符合 108 課綱教科書。"
        )

    user_prompt = f"""
今天是台灣時間 {now_tw.strftime('%Y年%m月%d日')}（{WEEKDAY_NAMES[now_tw.weekday()]}）。
今日排程主題：{theme['tag']}

{topic_instruction}

近期已經寫過的主題（嚴格禁止重複）：
{recent_block}

請只圍繞上述單一主題撰寫，並嚴格回傳單一合法 JSON 物件（字串內換行請用 \\n 表示，不要任何多餘前言或 Markdown 圍欄）：
{{
  "title": "8～14字精煉完整、具體吸睛的繁體中文標題（嚴格不可超過 15 字，確保一行完整顯示不截斷，不加引號或日期）",
  "unit": "高一對應單元簡稱，6～12字",
  "hook": "破題生活現象，22～38字，用貼近日常的疑問句勾起高中生好奇心",
  "core_principle": "核心原理白話解說，45～70字，嚴格依據課本事實錨點，必含正確專有名詞與關鍵機制/數值",
  "concept_comparison": "緊扣今日單一主題的易混淆觀念對照，25～48字（用「A vs. B」清楚比較兩者核心差異）",
  "quiz_question": "今日10秒快問快答題目，25～48字（情境是非題或二選一考題，切勿把整段答案寫進選項暴雷！）",
  "quiz_answer": "此題簡短明確唯一答案，4～18字（供明天中午12點自動揭曉）",
  "quiz_explanation": "明日揭曉用的一句話精準解析，28～55字",
  "card_bullets": [
    "第1條圖卡重點，14～22字，用【關鍵詞】標記核心專有名詞",
    "第2條圖卡重點，14～22字，用【關鍵詞】標記關鍵機制或溫度/數值",
    "第3條圖卡重點，14～22字，用【關鍵詞】標記易混淆觀念對照或考點"
  ],
  "card_tip": "圖卡底部考點速記口訣，12～18字以內完整短句（嚴格不可超過 18 字、不要帶【】符號）",
  "scene_prompt": "Pure English only! A cozy pastel picture-book food science illustration scene matching today's food topic, strictly no text or letters",
  "obsidian_deep_dive": "280～420字台灣繁體中文 Markdown 完整筆記（換行請用 \\n），包含三個小節：### 📖 課本學理延伸、### ⚖️ 易混淆觀念對照、### 📝 高一／丙級常見考題精練（附 2 題簡短選擇或是非題與詳解）"
}}
"""
    raw = call_free_text_llm(client, system_prompt, user_prompt)
    data = _parse_json_object(raw)

    title = fit_complete_text(
        normalize_taiwan_zh(str(data.get("title") or "").strip()),
        target_max=15,
        hard_max=24,
        kind_label="主標題",
        strip_brackets=True,
    )
    if not title:
        title = f"{theme['category']}必懂小知識"

    bullets = [
        clean_bullet_prefix(normalize_taiwan_zh(str(b).strip()))
        for b in (data.get("card_bullets") or [])
        if str(b).strip()
    ][:3]
    if len(bullets) < 3:
        bullets = [
            f"緊扣【{theme['category']}】高一核心原理",
            "善用【關鍵數值】與生活實例加深記憶",
            "釐清【易混淆觀念】丙級考題輕鬆拿分",
        ]

    raw_scene = str(data.get("scene_prompt") or "").strip()
    if not raw_scene or re.search(r"[\u4e00-\u9fff]", raw_scene):
        raw_scene = theme["default_scene"]

    unit_text = fit_complete_text(
        normalize_taiwan_zh(str(data.get("unit") or theme["category"]).strip()),
        target_max=14,
        hard_max=20,
        kind_label="單元簡稱",
        strip_brackets=True,
    ) or theme["category"]
    card_tip_text = fit_complete_text(
        normalize_taiwan_zh(str(data.get("card_tip") or "").strip()),
        target_max=18,
        hard_max=28,
        kind_label="考點速記口訣",
        strip_brackets=True,
    ) or "每天掌握一個核心觀念，輕鬆應對期中考"

    return {
        "title": title,
        "unit": unit_text,
        "hook": normalize_taiwan_zh(str(data.get("hook") or "").strip()),
        "core_principle": normalize_taiwan_zh(str(data.get("core_principle") or "").strip()),
        "concept_comparison": normalize_taiwan_zh(str(data.get("concept_comparison") or "").strip()),
        "quiz_question": normalize_taiwan_zh(str(data.get("quiz_question") or "").strip()),
        "quiz_answer": normalize_taiwan_zh(str(data.get("quiz_answer") or "").strip()),
        "quiz_explanation": normalize_taiwan_zh(str(data.get("quiz_explanation") or "").strip()),
        "card_bullets": bullets,
        "card_tip": card_tip_text,
        "scene_prompt": raw_scene,
        "obsidian_deep_dive": normalize_taiwan_zh(str(data.get("obsidian_deep_dive") or "").strip()),
    }


def compose_line_push_text(
    now_tw: datetime,
    theme: dict[str, Any],
    content: dict[str, Any],
    prev_quiz: dict[str, Any] | None,
) -> str:
    date_zh = f"{now_tw.year}年{now_tw.month}月{now_tw.day}日"
    parts: list[str] = [
        f"📚 高一食品加工每日小知識｜{date_zh}",
        f"🏷️ {theme['tag']}（{content['unit']}）",
    ]

    if prev_quiz:
        parts.append(
            f"\n🔓 昨日快答揭曉（{prev_quiz.get('title', '上一期')}）：\n"
            f"👉 {prev_quiz['quiz_answer']}！{prev_quiz.get('quiz_explanation', '')}"
        )

    parts.append(
        f"\n❓ {content['hook']}\n"
        f"🔬 {content['core_principle']}\n"
        f"⚖️ 觀念對照：{content['concept_comparison']}"
    )

    if content.get("quiz_question"):
        parts.append(
            f"\n⚡ 今日 10 秒快問快答：\n"
            f"{content['quiz_question']}\n"
            f"（明天中午 12:00 準時公布答案！）"
        )

    return "\n".join(parts).strip()


def build_public_image_url(relative_card_path: str) -> str:
    custom_base = os.getenv("IMAGE_BASE_URL", "").strip().rstrip("/")
    if custom_base:
        return f"{custom_base}/{relative_card_path.lstrip('/')}"
    github_repo = os.getenv("GITHUB_REPOSITORY", "").strip() or "EricH2100/fu-day365-health-bot"
    github_ref = os.getenv("GITHUB_REF_NAME", "main").strip() or "main"
    encoded_path = urllib.parse.quote(relative_card_path.lstrip("/"))
    return f"https://raw.githubusercontent.com/{github_repo}/{github_ref}/{encoded_path}"


def wait_for_image_url_ready(url: str, max_attempts: int = 8, delay_seconds: int = 3) -> bool:
    if not url.startswith("https://"):
        return False
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.head(url, timeout=10, allow_redirects=True)
            ctype = resp.headers.get("Content-Type", "")
            if resp.status_code == 200 and ("image" in ctype or "octet-stream" in ctype):
                return True
            print(f"[等待食品圖卡外鏈生效 {attempt}/{max_attempts}] status={resp.status_code}, type={ctype}")
        except requests.RequestException as exc:
            print(f"[等待食品圖卡外鏈生效 {attempt}/{max_attempts}] 請求異常: {exc}")
        time.sleep(delay_seconds)
    return False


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
    admin_id = os.getenv("LINE_ADMIN_USER_ID", "").strip() or os.getenv("LINE_TARGET_ID", "").strip()
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not admin_id or not token:
        return
    try:
        send_line_messages(
            messages=[{"type": "text", "text": f"⚠️ 食品加工每日小知識自動發送異常：\n{error_message[:800]}"}],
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
        print(f"今日（{today_str}）已產生過食品加工小知識，略過重複生成（需重跑請設 FORCE_RUN=true）。")
        PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
        PAYLOAD_PATH.write_text(
            json.dumps({"date": today_str, "skipped": True}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    cf_ready = bool(os.getenv("CF_ACCOUNT_ID", "").strip() and os.getenv("CF_API_TOKEN", "").strip())
    if not api_key and not cf_ready:
        raise RuntimeError("請至少設定 CF_ACCOUNT_ID/CF_API_TOKEN 或 GEMINI_API_KEY。")

    client = genai.Client(api_key=api_key) if (api_key and genai is not None) else None
    recent_titles = [str(e.get("title", "")) for e in history.get("entries", []) if e.get("title")]
    prev_quiz = get_previous_quiz_entry(history, today_str)

    print(f"[{today_str}] 1/2 生成高一食品加工每日小知識（{theme['tag']}）...")
    content = generate_food_study_content(client, now_tw, theme, recent_titles)
    line_text = compose_line_push_text(now_tw, theme, content, prev_quiz)
    print(f"文案生成完成：《{content['title']}》（LINE 文案 {len(line_text)} 字）")

    card_rel_path = ""
    if env_bool("ENABLE_IMAGE", default=True):
        try:
            print(f"[{today_str}] 2/2 雲端合成 3:4 食品加工知識圖卡 ...")
            card_file = CARDS_DIR / f"{today_str}.png"
            _, art_source = render_food_study_card(
                date_str=today_str,
                weekday_idx=now_tw.weekday(),
                header=theme["tag"],
                unit=content["unit"],
                title=content["title"],
                bullets=content["card_bullets"],
                exam_tip=content["card_tip"],
                scene_prompt=content["scene_prompt"],
                output_path=card_file,
            )
            card_rel_path = f"food_cards/{today_str}.png"
            print(f"圖卡渲染完成：{card_rel_path}（插畫來源：{art_source}）")
        except Exception as exc:
            print(f"⚠️ 圖卡製作失敗，降級為純文字推播：{exc}", file=sys.stderr)

    payload: dict[str, Any] = {
        "date": today_str,
        "weekday": WEEKDAY_NAMES[now_tw.weekday()],
        "category": theme["category"],
        "tag": theme["tag"],
        "unit": content["unit"],
        "skipped": False,
        "title": content["title"],
        "hook": content["hook"],
        "core_principle": content["core_principle"],
        "concept_comparison": content["concept_comparison"],
        "quiz_question": content["quiz_question"],
        "quiz_answer": content["quiz_answer"],
        "quiz_explanation": content["quiz_explanation"],
        "prev_quiz_reveal": (
            {
                "date": prev_quiz.get("date", ""),
                "title": prev_quiz.get("title", ""),
                "quiz_question": prev_quiz.get("quiz_question", ""),
                "quiz_answer": prev_quiz.get("quiz_answer", ""),
                "quiz_explanation": prev_quiz.get("quiz_explanation", ""),
            }
            if prev_quiz
            else None
        ),
        "line_text": line_text,
        "card_rel_path": card_rel_path,
        "card_meta": {
            "title": content["title"],
            "unit": content["unit"],
            "bullets": content["card_bullets"],
            "exam_tip": content["card_tip"],
            "scene_prompt": content["scene_prompt"],
        },
        "deep_dive_text": content["obsidian_deep_dive"],
    }

    PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
    PAYLOAD_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    archive_file = ARCHIVE_DIR / f"{today_str}.json"
    archive_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    entries = [e for e in history.get("entries", []) if e.get("date") != today_str]
    entries.append(
        {
            "date": today_str,
            "tag": theme["tag"],
            "category": theme["category"],
            "unit": content["unit"],
            "title": content["title"],
            "quiz_question": content["quiz_question"],
            "quiz_answer": content["quiz_answer"],
            "quiz_explanation": content["quiz_explanation"],
        }
    )
    history["entries"] = entries
    save_history(history)
    print(f"已更新 data/food_history.json 與 {archive_file.relative_to(ROOT_DIR)}。")


def run_send() -> None:
    if not PAYLOAD_PATH.exists():
        raise RuntimeError("找不到 data/latest_food_payload.json，請先執行 --mode generate。")

    payload = json.loads(PAYLOAD_PATH.read_text(encoding="utf-8"))
    if payload.get("skipped"):
        print(f"今日（{payload.get('date')}）已略過，不重複推播。")
        return

    line_text: str = payload["line_text"]
    card_rel_path: str = payload.get("card_rel_path", "")
    dry_run = env_bool("DRY_RUN", default=False)

    messages: list[dict[str, Any]] = []
    if card_rel_path and env_bool("ENABLE_IMAGE", default=True):
        image_url = build_public_image_url(card_rel_path)
        if dry_run:
            print(f"[DRY_RUN] 已產出 3:4 圖卡：{card_rel_path}（上線後外鏈：{image_url}）")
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
            print(f"⚠️ 圖卡外鏈尚未可公開存取（{image_url}），改以純文字推播。")

    messages.append({"type": "text", "text": line_text[:4500]})

    if dry_run:
        print("\n========== [DRY_RUN] 食品加工每日小知識 LINE 推播預覽 ==========\n")
        print(line_text)
        print("\n================================================================\n")
        return

    target_id = os.getenv("LINE_FOOD_TARGET_ID", "").strip() or os.getenv("LINE_TARGET_ID", "").strip() or None
    mode_label = f"Push ({target_id[:6]}...)" if target_id else "Broadcast"
    print(f"正在透過 LINE Messaging API 發送（{mode_label}，共 {len(messages)} 則訊息）...")
    send_line_messages(messages=messages, target_id=target_id)
    print("✅ 高一食品加工每日小知識（3:4 圖卡＋精簡文案）發送成功！")


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    parser = argparse.ArgumentParser(description="高一食品加工科每日小知識雲端圖卡與 LINE 推播腳本")
    parser.add_argument("--mode", choices=["generate", "send", "all"], default="all")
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
