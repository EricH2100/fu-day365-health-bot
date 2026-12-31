#!/usr/bin/env python3
"""國一（七年級）全科｜0 元全雲端每日知識圖卡與 LINE 推播腳本（中午 12:00・不生成影片）。"""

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
    from zoneinfo import ZoneInfo

    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from render_junior_card import render_junior_study_card  # noqa: E402
from text_fit import clean_bullet_prefix, fit_complete_text  # noqa: E402

PROMPT_PATH = ROOT_DIR / "prompts" / "junior_study_skill.md"
HISTORY_PATH = ROOT_DIR / "data" / "junior_history.json"
PAYLOAD_PATH = ROOT_DIR / "data" / "latest_junior_payload.json"
ARCHIVE_DIR = ROOT_DIR / "junior_archive"
CARDS_DIR = ROOT_DIR / "junior_cards"

TEXT_MODEL = "gemini-2.5-flash"
CF_TEXT_MODEL = os.getenv("CF_STUDY_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip() or "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
CF_LIGHT_MODEL = "@cf/meta/llama-3.1-8b-instruct-fast"
WEEKDAY_NAMES = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

WEEKDAY_THEMES: dict[int, dict[str, Any]] = {
    0: {
        "tag": "週一｜國文",
        "category": "國文",
        "focus": "國一常考修辭（譬喻、轉化、誇飾、借代）、易誤用成語辨析、文言文高頻字詞（之、其、而、以）與古詩絕句格律。",
        "seed_topics": [
            {
                "topic": "段考常考修辭：譬喻 vs. 轉化（擬人、擬物）怎麼分？",
                "facts": "「譬喻」有本體與喻體，常見「像、如、彷彿、是」把甲比成乙（如：月亮像白玉盤）；「轉化」則是直接改變本質，把物當人寫（擬人：春風溫柔地吻著臉頰）或把人當物寫（擬物：他像野獸般咆哮若無『像』字直接說『他張牙舞爪撲向敵人』）。關鍵：轉化不出現『像、如』喻詞，而是直接套用動作或特質！",
            },
            {
                "topic": "國一最常寫錯的成語：差強人意、首當其衝、炙手可熱",
                "facts": "「差強人意」意思是「勉強讓人滿意」（正面偏中性），不是「很差不滿意」；「首當其衝」指「最先承受災難或衝擊」（多用於負面困境），不是「搶第一當先鋒」；「炙手可熱」指「權勢極大、氣焰囂張」（負面），不可拿來形容商品很熱賣！",
            },
            {
                "topic": "絕句與律詩怎麼分？近體詩格律 3 大重點",
                "facts": "唐代近體詩分「絕句（4 句）」與「律詩（8 句）」，每句 5 字稱五言、7 字稱七言。共通規則：偶數句（二、四、六、八句）必押韻且一韻到底不可換韻；第一句可押可不押；律詩「頷聯（三、四句）」與「頸聯（五、六句）」必須對仗，絕句則不強制對仗！",
            },
            {
                "topic": "文言文大魔王「之」字 3 大用法一眼秒殺",
                "facts": "國一文言文常考「之」的詞性：1.當「代名詞」（翻作他、它、這件事，常放動詞後，如「學而時習之」）2.當「介詞／助詞」（翻作「的」，放名詞中間，如「物外之趣」）3.當「動詞」（翻作「往、到」，如「送孟浩然之廣陵」）。看前後詞性就能秒判！",
            },
            {
                "topic": "借代修辭：為什麼「紅顏」代表美女、「千金」代表女兒？",
                "facts": "「借代」是不直接說出人或事物本名，改用與它高度相關的特徵或部分取代。段考常考：白丁／布衣（平民）、巾幗（女子）、鬚眉（男子）、杏林（醫界，留意「杏壇」才是教育界！）、桑梓（故鄉）、祝融（火災）。",
            },
        ],
        "default_scene": "a cozy warm pastel study desk with classic Chinese poetry scrolls, an open notebook, ink brush, and warm desk lamp in soft sunlight",
    },
    1: {
        "tag": "週二｜英文",
        "category": "英文",
        "focus": "國一英文核心文法：be 動詞與一般動詞不可同時出現、第三人稱單數、現在進行式、頻率副詞位置、時間介系詞 in/on/at。",
        "seed_topics": [
            {
                "topic": "國一英文最大地雷：be 動詞跟一般動詞不能同時出現！",
                "facts": "英文簡單現在式裡，be 動詞（am/is/are）與一般動詞原形不能直接並排，例如不可寫「I am like apples」，要寫「I like apples」。問句與否定句更是分家：be 動詞自己往前移或加 not（Are you happy?）；一般動詞必須找助動詞 do/does 幫忙（Do you like apples? / He doesn't play basketball.），且助動詞後面動詞一定要還原回原形！",
            },
            {
                "topic": "時間介系詞 in / on / at 口訣秒記不搞混",
                "facts": "時間範圍由大到小用「in > on > at」：in 接大時間（年、月、季節、早上/下午/晚上，如 in 2026, in May, in the morning）；on 接「特定某一天」或星期幾（如 on Monday, on May 5, on Sunday morning）；at 接精準時刻點（如 at 7:30, at noon, at night）。注意：只要前面加了星期或日期，即使是 morning 也要用 on（on Monday morning）！",
            },
            {
                "topic": "頻率副詞（always / usually / often / sometimes / never）放哪裡？",
                "facts": "口訣：「be 動助動之後，一般動詞之前」！例如：He is always late.（在 be 動詞 is 後面）；He always walks to school.（在一般動詞 walks 前面）；但簡答時頻率副詞必須放在 be 動詞或助動詞「前面」，例如：Yes, he always is.（不可寫 Yes, he is always.）這是段考超級陷阱！",
            },
            {
                "topic": "現在進行式（be + V-ing）動詞變化與不可用進行式的動詞",
                "facts": "現在進行式表「正在發生」（常見關鍵字 now, Look!, Listen!），結構是 am/is/are + V-ing。拼字規則：字尾不發音 e 去 e 加 ing（write→writing）；短母音＋單子音重複字尾加 ing（run→running, swim→swimming）。但表狀態或情感的動詞（如 know, like, love, have 表擁有）通常不用進行式！",
            },
            {
                "topic": "How many vs. How much 與可數／不可數名詞判斷",
                "facts": "詢問數量：How many + 複數可數名詞（How many apples do you have?）；How much + 不可數名詞（How much water do you need?），且 How much 也可問價錢（How much is the book?）。國一常考不可數名詞：water, milk, bread, rice, money, homework, chicken（指雞肉時不可數，指活雞可數）！",
            },
        ],
        "default_scene": "a bright pastel study desk with English flashcards, colorful sticky notes, fountain pen, coffee mug, and sunlit window",
    },
    2: {
        "tag": "週三｜數學",
        "category": "數學",
        "focus": "國一數學核心：正負數四則與絕對值、指數律與括號陷阱、科學記號、質因數分解與最大公因數／最小公倍數、一元一次方程式移項。",
        "seed_topics": [
            {
                "topic": "指數律最大陷阱：(-2)⁴ 跟 -2⁴ 答案差在哪？",
                "facts": "有括號跟沒括號差很多！(-2)⁴ 代表「(-2)×(-2)×(-2)×(-2) = +16」，負號一起乘了 4 次；但 -2⁴ 沒有括號包住負號，次方只管 2，代表「-(2×2×2×2) = -16」！另外切記：任何非零數的 0 次方都等於 1（如 (-5)⁰ = 1，但 -5⁰ = -1）。",
            },
            {
                "topic": "科學記號 a × 10ⁿ：為什麼 a 一定要在 1 ≤ a < 10？",
                "facts": "科學記號標準形式為 a × 10ⁿ，規定 1 ≤ a < 10 且 n 為整數。大數看小數點往左移幾位（如 35000 = 3.5 × 10⁴）；小於 1 的小數看小數點往右移幾位加負號（如 0.0042 = 4.2 × 10⁻³）。段考常考兩數比大小：先比 10 的次方 n（次方大就大），次方相同再比前面的 a！",
            },
            {
                "topic": "質數與合數常考觀念：1 不是質數，2 是唯一的偶數質數！",
                "facts": "大於 1 的整數中，除了 1 和本身沒有其他因數叫「質數」（如 2, 3, 5, 7, 11, 13...）；還有其他因數叫「合數」（如 4, 6, 8, 9）。國一段考必考兩大陷阱：1 既不是質數也不是合數；2 是最小的質數，也是唯一一個偶數質數！",
            },
            {
                "topic": "絕對值與數線距離：|a - b| 就是兩點的距離！",
                "facts": "一個數的絕對值 |x| 代表數線上該點到原點 0 的距離，所以結果一定大於等於 0（絕不可能是負數）。更進階地，數線上兩點 A(a) 與 B(b) 的距離等於 |a - b|；且若 |x| = 5，則 x 有兩個解：+5 或 -5，漏寫負解是段考最常見失分點！",
            },
            {
                "topic": "一元一次方程式去分母陷阱：每一項都要同乘最小公倍數！",
                "facts": "解含分數的一元一次方程式（如 x/2 + 1 = x/3）時，等號兩邊要同乘分母的最小公倍數（此例為 6）。最大陷阱是忘記幫「沒有分母的常數項（像 +1）」也乘上 6，正確為 3x + 6 = 2x，移項變號得 x = -6！另外注意：化簡式子（沒等號）只能通分，不能直接乘掉分母！",
            },
        ],
        "default_scene": "a neat pastel math study workspace with geometric wooden shapes, ruler, compass, graph paper notebook, and bright morning light",
    },
    3: {
        "tag": "週四｜自然生物",
        "category": "自然生物",
        "focus": "國一生物核心：複式顯微鏡成像與倍率、動植物細胞構造比較、擴散與滲透作用、酵素特性、光合作用與呼吸作用、人體消化與循環。",
        "seed_topics": [
            {
                "topic": "複式顯微鏡成像口訣：上下顛倒、左右相反（轉 180 度）！",
                "facts": "複式顯微鏡看到的影像與實物「上下顛倒、左右相反」（等同紙張旋轉 180 度，例如玻片寫 p 會看到 d）。若想把偏在「右上方」的細胞移到視野中央，玻片要往同方向「右上方」推！且切換高倍物鏡後：視野變暗、細胞變大、看到的細胞數目變少，這時只能轉「細調節輪」不可轉粗調節輪！",
            },
            {
                "topic": "植物細胞 vs. 動物細胞差在哪？3 個關鍵構造比較",
                "facts": "動植物細胞都有細胞膜、細胞質、細胞核與粒線體（發電廠）。差別在於：植物細胞多了「細胞壁（保護支持）」、大型液胞，以及行光合作用的「葉綠體」；注意陷阱：不是所有植物細胞都有葉綠體！像「洋蔥表皮細胞」和「保衛細胞以外的表皮細胞」就沒有葉綠體，但仍有細胞壁！",
            },
            {
                "topic": "紅血球放進濃鹽水 vs. 清水會怎樣？（滲透作用必考）",
                "facts": "水分通過細胞膜由「水多（低濃度）往水少（高濃度）」移動稱滲透作用。紅血球（動物細胞無細胞壁）放入「清水」會吸水脹破；放入「濃食鹽水」會失水萎縮；而植物細胞因有「細胞壁」保護，放清水只會膨脹不會破裂！",
            },
            {
                "topic": "光合作用 vs. 呼吸作用：植物晚上只行呼吸作用嗎？",
                "facts": "光合作用在「葉綠體」進行，需光照，吸收二氧化碳與水、產生葡萄糖與氧氣（白天有光才進行）；呼吸作用在「粒線體」進行，分解葡萄糖釋放能量並產生二氧化碳與水，不論白天黑夜「24 小時都在進行」！所以植物白天同時行光合＋呼吸，晚上無光只行呼吸作用。",
            },
            {
                "topic": "酵素（酶）的 3 大特性：專一性、怕高溫變性、可重複使用",
                "facts": "酵素主成分為蛋白質，能加速體內化學反應且反應前後自身不消耗（可重複使用）。具「專一性」（如唾液澱粉酶只分解澱粉、不分解蛋白質）；對溫度與 pH 敏感：低溫只是活性降低（回溫可恢復），但「高溫煮沸」會讓蛋白質結構永久變性、降溫也無法恢復活性！",
            },
        ],
        "default_scene": "a bright pastel biology lab desk with a cute classic microscope, lush green potted leaf plant, glass slides, and soft warm morning sunlight",
    },
    4: {
        "tag": "週五｜歷史地理",
        "category": "歷史地理",
        "focus": "台灣史（史前文化、荷西時期、鄭氏時期、清領前期與開港）與台灣地理（經緯度時區、五大地形、季風氣候、河川水文特徵）。",
        "seed_topics": [
            {
                "topic": "台灣史前三大文化比較：長濱、大坌坑、十三行文化",
                "facts": "舊石器時代「長濱文化（台東）」：打製石器、已知用火、採集漁獵、尚無農業與陶器；新石器時代「大坌坑文化」：磨製石器、粗繩紋陶、開始農耕定居；金屬器時代「十三行文化（新北八里）」：已懂煉鐵、與外界貿易（出土中國銅錢與玻璃珠）。口訣：舊打石、新磨陶農、金煉鐵！",
            },
            {
                "topic": "荷蘭與西班牙在台灣：南荷北西與主要據點",
                "facts": "17 世紀大航海時代，荷蘭占領台灣南部（1624–1662），建「熱蘭遮城（安平古堡）」與「普羅民遮城（赤崁樓）」，出口蔗糖與鹿皮，並創「新港文書」傳教；西班牙則占領台灣北部（1626–1642），建聖薩爾瓦多城（基隆）與聖多明哥城（淡水紅毛城前身），後被荷蘭驅逐。",
            },
            {
                "topic": "台灣為什麼「北回歸線」經過很重要？氣候分界一眼懂",
                "facts": "北回歸線（北緯 23.5°）橫越台灣嘉義水上、花蓮瑞穗與豐濱，將台灣分為北邊的「副熱帶季風氣候」與南邊的「熱帶季風氣候」。因受東北季風（冬）與西南季風（夏）影響，北部基隆／宜蘭冬天多迎風雨（全年有雨），南部高雄／屏東則呈現明顯「夏雨冬乾」！",
            },
            {
                "topic": "台灣五大山脈位置口訣：從西到東怎麼排？",
                "facts": "台灣五大山脈大致呈南北走向，由東向西依序為：海岸山脈（最東、花蓮台東沿海）→中央山脈（脊梁最長）→雪山山脈（北）＆玉山山脈（中南，玉山主峰 3952 公尺為東亞第一高峰）→阿里山山脈（較西側）。板塊（菲律賓海板塊與歐亞板塊）擠壓讓台灣多地震與高山！",
            },
            {
                "topic": "清領前期治台政策演變：從消極渡台禁令到開山撫番",
                "facts": "1683 年施琅攻台後清朝採消極治台，頒布「渡台禁令」（須申請照單、禁攜家眷，導致『羅漢腳』多、男女失衡與分類械鬥頻傳）。直到 1874 年「牡丹社事件」後，沈葆楨來台改採積極建設，廢除渡台禁令、推行「開山撫番」、興建億載金城！",
            },
        ],
        "default_scene": "a cozy pastel geography and history study desk with a cute globe, vintage rolled map, compass, small green island model, and golden sunlight",
    },
    5: {
        "tag": "週六｜公民素養",
        "category": "公民素養",
        "focus": "國一公民核心：人性尊嚴與人權、性別平權與刻板印象、家庭型態與家暴防治、校園民主與學生自治、部落與多元文化。",
        "seed_topics": [
            {
                "topic": "公民必考分辨：性別刻板印象 vs. 性別偏見 vs. 性別歧視",
                "facts": "三者層次遞進：「性別刻板印象」是對男女的固定看法（如認為男生就該堅強、女生擅長家務，屬於『想法』）；「性別偏見」是帶有好惡評價的態度（如認為女生當主管不夠果斷）；「性別歧視」則是落實成不公平的『具體行為或差別待遇』（如公司以懷孕為由拒聘女性）！",
            },
            {
                "topic": "現代家庭型態比較：核心家庭、折衷家庭、大家庭",
                "facts": "「核心家庭（小家庭）」只有父母與未婚子女（兩代），是台灣目前最常見型態；「折衷家庭（三代同堂）」由祖父母、一對已婚子女與孫子女組成，兼顧長輩照顧與隱私；「大家庭（擴展家庭）」則是多對已婚兄弟姊妹與父母同住。另有頂客家庭（夫妻無子女）、單親與重組家庭。",
            },
            {
                "topic": "法律保護底線：遇到家庭暴力時 113 專線與保護令",
                "facts": "家暴不只限身體毆打，還包含「精神暴力（長期辱罵威脅）」與「經濟控制」！台灣《家庭暴力防治法》保障所有家庭成員（含同居伴侶與前配偶）。求助管道：緊急報警 110、24 小時婦幼保護專線 **113**，可向法院聲請「保護令」（通常、暫時、緊急三種）保障安全！",
            },
            {
                "topic": "校園民主與學生自治：班會的「多數決」可以欺負少數嗎？",
                "facts": "民主社會遵循「少數服從多數，多數尊重少數」。班會投票決定班服或校慶活動時，雖然採多數決提高效率，但決議絕不能侵害少數同學的基本人權或違反校規法律（例如多數人投票霸凌或強制高額收費都是無效的），這就是「法治與人權界線」！",
            },
            {
                "topic": "多元文化觀念：我族中心主義 vs. 文化相對論",
                "facts": "「我族中心主義」是以自己文化為標準去評斷甚至貶低其他文化（如嘲笑異國飲食習慣）；「文化相對論」則是站在對方文化脈絡中去理解與尊重差異（但底線是不得違反普世人權）。台灣鼓勵多元文化交流，彼此尊重才能讓社會更豐富！",
            },
        ],
        "default_scene": "a cheerful warm pastel illustration of a school community bulletin board, balanced golden justice scale, diverse smiling icons, and sunny plants",
    },
    6: {
        "tag": "週日｜跨科易錯總複習",
        "category": "跨科總複習",
        "focus": "國一段考與會考超高頻陷阱觀念辨析（跨國英數自然社會，一次掃雷）。",
        "seed_topics": [
            {
                "topic": "段考掃雷：生物「細胞壁」vs.「細胞膜」誰決定物質進出？",
                "facts": "超高頻陷阱題！植物細胞最外層雖是「細胞壁」，但細胞壁具有全透性（像鐵絲網），只負責「保護與維持形狀」；真正具有選擇通透性、負責「控制物質進出細胞」的門戶是「細胞膜」！動植物細胞都靠細胞膜把關！",
            },
            {
                "topic": "段考掃雷：國文「杏壇」vs.「杏林」到底哪個是老師？",
                "facts": "只差一個字，意思完全不同！「杏壇」指孔子講學的地方，借代「教育界／學校」；「杏林」典故出自三國名醫董奉治病種杏樹，借代「醫界／醫院」（如『杏林春暖』是送給醫生的賀詞，千萬別送給老師！）。口訣：講「壇」是老師，醫「林」看醫生！",
            },
            {
                "topic": "段考掃雷：英文「借入 borrow」vs.「借出 lend」介系詞別寫反！",
                "facts": "國一英文必考配對：borrow 是「向別人借進來」，搭配 **from**（I borrowed a pen from Tom.）；lend 是「把東西借出去給別人」，搭配 **to**（Tom lent a pen to me.）。口訣：borrow from（拿進來），lend to（送出去）！",
            },
            {
                "topic": "段考掃雷：數學「兩數互質」就代表它們都是質數嗎？",
                "facts": "錯！這是超大陷阱！「互質」的定義是兩個正整數的「最大公因數等於 1」，並不要求兩數本身是質數！例如 8（合數）和 9（合數），因為最大公因數 (8, 9) = 1，所以 8 和 9 照樣互質！而且任何兩個相鄰的正整數（如 14 與 15）一定互質！",
            },
            {
                "topic": "段考掃雷：地理「緯度」看南北、「經度」看東西與時差！",
                "facts": "赤道是 0° 緯線，往北是北緯（N）、往南是南緯（S），緯度主要決定「氣溫與氣候帶」（低緯熱、高緯冷）；本初經線（英國格林威治）是 0° 經線，往東是東經（E）、往西是西經（W），經度每差 15° 時差差 1 小時（東邊時間比西邊早）！台灣位在東經 120°–122°、北緯 22°–25°。",
            },
        ],
        "default_scene": "a cozy bright pastel study table with colorful subject notebooks, highlighters, golden star stickers, magnifying glass, and warm morning sunshine",
    },
}

TW_TERM_REPLACEMENTS = [
    ("通過", "透過"),
    ("質量", "品質"),
    ("小貼士", "小撇步"),
    ("視頻", "影片"),
    ("概率", "機率"),
    ("方程", "方程式"),
    ("方程式式", "方程式"),
    ("細胞壁膜", "細胞膜"),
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
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未設定 GEMINI_API_KEY。")

    last_err: Exception | None = None
    for model_name in (TEXT_MODEL, "gemini-2.0-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"},
        }
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=75)
            if resp.status_code >= 400:
                last_err = RuntimeError(f"{model_name} HTTP {resp.status_code}: {resp.text[:200]}")
                continue
            candidates = resp.json().get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts") or []
                text = "".join(str(p.get("text") or "") for p in parts).strip()
                if text:
                    return text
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
                    print(f"✅ 已透過免費 Groq ({model_id}) 生成國一各科小知識（消耗 0 Cloudflare Neurons）！", flush=True)
                    return txt
        except Exception as exc:
            last_err = exc
            print(f"⚠️ Groq ({model_id}) 暫時不可用：{exc}", file=sys.stderr)
    raise RuntimeError(f"Groq 失敗：{last_err}")


def call_free_text_llm(system_instruction: str, user_prompt: str) -> str:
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
    HISTORY_PATH.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
    used_blob = " ".join(recent_titles[-60:])
    for item in theme.get("seed_topics", []):
        topic_name = str(item.get("topic", ""))
        key_phrase = re.split(r"[（(:：？?]", topic_name)[0].strip()[:6]
        if key_phrase and key_phrase not in used_blob:
            return item
    return None


def generate_junior_study_content(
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
            f"【標準 108 課綱課本事實錨點（必須 100% 嚴格遵守，絕不可顛倒觀念或編造錯誤公式／定義）】：\n"
            f"{picked['facts']}"
        )
    else:
        topic_instruction = (
            f"【本日自由延伸方向】：請依「{theme['focus']}」挑選一個尚未出現在歷史紀錄中的台灣國一（七年級）標準段考核心單元，"
            "嚴格確保定義、文法、公式與年代完全符合 108 課綱。"
        )

    user_prompt = f"""
今天是台灣時間 {now_tw.strftime('%Y年%m月%d日')}（{WEEKDAY_NAMES[now_tw.weekday()]}）。
今日排程科目：{theme['tag']}

{topic_instruction}

近期已經寫過的主題（嚴格禁止重複）：
{recent_block}

請只圍繞上述單一主題撰寫，並嚴格回傳單一合法 JSON 物件（字串內換行請用 \\n 表示，不要任何多餘前言或 Markdown 圍欄）：
{{
  "title": "8～14字精煉完整、具體吸睛的繁體中文標題（嚴格不可超過 15 字，確保一行完整顯示不截斷，不加引號或日期）",
  "unit": "國一對應單元簡稱，6～12字（例：七上公民・性別平權）",
  "hook": "破題生活情境或疑問句，22～38字，讓國一生一眼有感",
  "core_principle": "核心觀念白話解說，45～70字，嚴格依據事實錨點，講透段考關鍵",
  "concept_comparison": "緊扣今日單一主題的易混淆觀念對照，25～48字（清楚列出 A vs. B 核心差異）",
  "quiz_question": "今日10秒快問快答題目，25～50字（情境判斷題或是非／二選一考題，切勿在題目暴雷答案！）",
  "quiz_answer": "此題簡短明確唯一答案，4～18字（供明天中午12點自動揭曉）",
  "quiz_explanation": "明日揭曉用的一句話精準解析，28～55字",
  "card_bullets": [
    "第1條圖卡重點，14～22字，用【關鍵詞】標記核心概念",
    "第2條圖卡重點，14～22字，用【關鍵詞】標記關鍵規則或判別方式",
    "第3條圖卡重點，14～22字，用【關鍵詞】標記段考易錯陷阱或對照"
  ],
  "card_tip": "圖卡底部段考必背口訣，12～18字以內完整短句（嚴格不可超過 18 字、不要帶【】符號）",
  "scene_prompt": "Pure English only! A cheerful pastel picture-book junior high study scene matching today's subject topic, strictly no text or letters",
  "obsidian_deep_dive": "280～420字台灣繁體中文 Markdown 完整筆記（換行請用 \\n），包含三個小節：### 📖 課本核心整理、### ⚖️ 易混淆觀念對照、### 📝 國一段考／會考模擬精練（附 2 題簡短選擇或是非題與詳解）"
}}
"""
    raw = call_free_text_llm(system_prompt, user_prompt)
    data = _parse_json_object(raw)

    title = fit_complete_text(
        normalize_taiwan_zh(str(data.get("title") or "").strip()),
        target_max=15,
        hard_max=24,
        kind_label="主標題",
        strip_brackets=True,
    )
    if not title:
        title = f"國一{theme['category']}必考重點"

    bullets = [
        clean_bullet_prefix(normalize_taiwan_zh(str(b).strip()))
        for b in (data.get("card_bullets") or [])
        if str(b).strip()
    ][:3]
    if len(bullets) < 3:
        bullets = [
            f"鎖定【國一{theme['category']}】段考高頻考點",
            "釐清【關鍵規則】與常見判別方式",
            "避開【易錯陷阱】會考穩穩拿分",
        ]

    raw_scene = str(data.get("scene_prompt") or "").strip()
    if not raw_scene or re.search(r"[\u4e00-\u9fff]", raw_scene):
        raw_scene = theme["default_scene"]

    unit_text = fit_complete_text(
        normalize_taiwan_zh(str(data.get("unit") or f"國一・{theme['category']}").strip()),
        target_max=14,
        hard_max=20,
        kind_label="單元簡稱",
        strip_brackets=True,
    ) or f"國一・{theme['category']}"
    card_tip_text = fit_complete_text(
        normalize_taiwan_zh(str(data.get("card_tip") or "").strip()),
        target_max=18,
        hard_max=28,
        kind_label="段考必背口訣",
        strip_brackets=True,
    ) or "每天 1 分鐘釐清易錯點，段考輕鬆拿高分"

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
        f"🎒 國一各科每日小知識｜{date_zh}",
        f"🏷️ {theme['tag']}（{content['unit']}）",
    ]

    if prev_quiz:
        parts.append(
            f"\n🔓 昨日快答揭曉（{prev_quiz.get('title', '上一期')}）：\n"
            f"👉 {prev_quiz['quiz_answer']}！{prev_quiz.get('quiz_explanation', '')}"
        )

    parts.append(
        f"\n❓ {content['hook']}\n"
        f"💡 {content['core_principle']}\n"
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
            print(f"[等待國一圖卡外鏈生效 {attempt}/{max_attempts}] status={resp.status_code}, type={ctype}")
        except requests.RequestException as exc:
            print(f"[等待國一圖卡外鏈生效 {attempt}/{max_attempts}] 請求異常: {exc}")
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
            messages=[{"type": "text", "text": f"⚠️ 國一各科每日小知識自動發送異常：\n{error_message[:800]}"}],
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
        print(f"今日（{today_str}）已產生過國一各科小知識，略過重複生成。")
        PAYLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
        PAYLOAD_PATH.write_text(
            json.dumps({"date": today_str, "skipped": True}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return

    recent_titles = [str(e.get("title", "")) for e in history.get("entries", []) if e.get("title")]
    prev_quiz = get_previous_quiz_entry(history, today_str)

    print(f"[{today_str}] 1/2 生成國一各科每日小知識（{theme['tag']}）...")
    content = generate_junior_study_content(now_tw, theme, recent_titles)
    line_text = compose_line_push_text(now_tw, theme, content, prev_quiz)
    print(f"文案生成完成：《{content['title']}》（LINE 文案 {len(line_text)} 字）")

    card_rel_path = ""
    if env_bool("ENABLE_IMAGE", default=True):
        try:
            print(f"[{today_str}] 2/2 雲端合成 3:4 國一知識圖卡 ...")
            card_file = CARDS_DIR / f"{today_str}.png"
            _, art_source = render_junior_study_card(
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
            card_rel_path = f"junior_cards/{today_str}.png"
            print(f"圖卡渲染完成：{card_rel_path}（插畫來源：{art_source}）")
        except Exception as exc:
            print(f"⚠️ 國一圖卡製作失敗，降級為純文字推播：{exc}", file=sys.stderr)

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
    print(f"已更新 data/junior_history.json 與 {archive_file.relative_to(ROOT_DIR)}。")


def run_send() -> None:
    if not PAYLOAD_PATH.exists():
        raise RuntimeError("找不到 data/latest_junior_payload.json，請先執行 --mode generate。")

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
            print(f"[DRY_RUN] 已產出國一 3:4 圖卡：{card_rel_path}（上線後外鏈：{image_url}）")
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
        print("\n========== [DRY_RUN] 國一各科每日小知識 LINE 推播預覽 ==========\n")
        print(line_text)
        print("\n================================================================\n")
        return

    target_id = os.getenv("LINE_JUNIOR_TARGET_ID", "").strip() or os.getenv("LINE_TARGET_ID", "").strip() or None
    mode_label = f"Push ({target_id[:6]}...)" if target_id else "Broadcast"
    print(f"正在透過 LINE Messaging API 發送（{mode_label}，共 {len(messages)} 則訊息）...")
    send_line_messages(messages=messages, target_id=target_id)
    print("✅ 國一各科每日小知識（3:4 圖卡＋精簡文案）發送成功！")


def main() -> None:
    load_dotenv(ROOT_DIR / ".env")
    parser = argparse.ArgumentParser(description="國一（七年級）各科每日小知識雲端圖卡與 LINE 推播腳本")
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
