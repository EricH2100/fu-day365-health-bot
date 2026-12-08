# fu日常｜每日粒線體與健康知識報（100% 0 元・全雲端可愛風圖文 LINE 推播）

這套專案將你的 **「fu日常・健康諮詢助手」** 封裝為 **100% 0 元、免綁信用卡、零本地模型** 的 GitHub Actions 雲端全自動可愛圖文推播系統：

| 模組 | 採用的免費雲端服務 | 每月費用 |
| :--- | :--- | :---: |
| **最新醫學文獻檢索** | 美國國家醫學圖書館 **PubMed 官方免費 API**（免 Key、真實論文網址） | **\$0** |
| **每日健康報與摘要** | **Gemini 4 Hydrogen Free Tier**（免費層、免綁卡） | **\$0** |
| **每天換新可愛風插圖** | **Cloudflare Workers AI 免費層 Flux**（4 種可愛日系繪本畫風輪換、無字滿版） | **\$0** |
| **3:4 可愛日曆卡片排版** | **GitHub Actions 雲端 Playwright (HTML/CSS → 1080×1440 PNG)**（100% 繁體零錯字、大字高亮、無印章） | **\$0** |
| **雲端定時排程** | **GitHub Actions**（每天台灣時間 07:55 觸發，約 08:00 送達） | **\$0** |
| **LINE 推播給家人** | **LINE Messaging API** 免費 200 則／月（同次請求 1 圖 + 1 文只算 1 則，6 位家人以內免費） | **\$0** |

---

## 零基礎 4 步上線指南（約 12 分鐘，全程免綁卡）

### 第 1 步：建立 LINE 官方帳號並取得 Token（約 3 分鐘）

> 只給家人看時，最簡單的做法是讓家人各自掃碼加這個官方帳號好友，程式直接用 **Broadcast 群發**（完全不用查 Group ID 或 User ID）。

1. 前往 [LINE Official Account Manager](https://manager.line.biz/)，用你的 LINE 帳號登入並點擊 **「建立」** 新官方帳號（名稱可填 `fu日常｜每日健康報`）。
2. 進入後台，點右上角 **「設定」** ➔ 左側 **「Messaging API」** ➔ 點擊 **「啟用 Messaging API」**（建立 Provider，例如 `FuDailyHealth`）。
3. 到左側 **「回應設定」**，關閉「自動回應訊息」避免干擾家人。
4. 前往 [LINE Developers Console](https://developers.line.biz/console/)，點進剛建好的 Messaging API Channel：
   - 切到 **Messaging API** 分頁，滑到最下方找到 **Channel access token (long-lived)**，點 **Issue** 複製（填入 `LINE_CHANNEL_ACCESS_TOKEN`）。
   - 同頁上方有官方帳號的 **QR Code**，直接傳給家人掃碼加好友即可！
   - *(選填)* 到 **Basic settings** 分頁最下方複製 **Your user ID**（`U` 開頭），作為 `LINE_ADMIN_USER_ID`（異常時私訊通知你）。

---

### 第 2 步：取得免費 Gemini API Key（約 1 分鐘，免綁卡）

1. 前往 [Google AI Studio API Keys](https://aistudio.google.com/apikey)。
2. 點擊 **Create API key**，複製金鑰（填入 `GEMINI_API_KEY`，直接用免費層即可）。

---

### 第 3 步：取得免費 Cloudflare Workers AI Token（約 2 分鐘，讓每天可愛插圖都不同）

> Cloudflare 免費方案每天贈送 10,000 Neurons，每天畫 1 張可愛無字繪本插畫僅耗約 150 Neurons，**永久 0 元免綁卡**。
> *(若暫時不填，程式也會自動切換為內建的超萌小粒線體繪本 SVG 插圖兜底！)*

1. 免費註冊並登入 [Cloudflare Dashboard](https://dash.cloudflare.com/)。
2. 左側點擊 **Workers & Pages**，複製右側的 **Account ID**（填入 `CF_ACCOUNT_ID`）。
3. 點右上角頭像 ➔ **My Profile** ➔ **API Tokens** ➔ **Create Token** ➔ **Create Custom Token**：
   - Permissions 選：`Account` ➔ `Workers AI` ➔ `Read`。
   - 建立後複製 Token（填入 `CF_API_TOKEN`）。

---

### 第 4 步：上傳到 GitHub 並填入 Secrets（約 5 分鐘）

1. 在 [GitHub](https://github.com/new) 建立一個 **Public** 新倉庫（如 `daily-health-line-bot`；所有金鑰皆安全存放於 Secrets，設 Public 讓 LINE 免費直接讀取 `cards/` 裡的公開圖卡網址）。
2. 推送本專案至 GitHub：
   ```bash
   git init
   git add .
   git commit -m "feat: fu日常 0-cost cloud cute daily health LINE bot"
   git branch -M main
   git remote add origin https://github.com/<你的GitHub帳號>/daily-health-line-bot.git
   git push -u origin main
   ```
3. 在倉庫點 **Settings** ➔ **Secrets and variables** ➔ **Actions** ➔ **New repository secret**，新增：

| Secret 名稱 | 是否必填 | 說明 |
| :--- | :---: | :--- |
| `GEMINI_API_KEY` | **必填** | 第 2 步取得的免費 Gemini API Key |
| `LINE_CHANNEL_ACCESS_TOKEN` | **必填** | 第 1 步取得的 LINE 長期 Access Token |
| `CF_ACCOUNT_ID` | **強烈建議** | 第 3 步取得的 Cloudflare Account ID（讓每天可愛插圖天天換新） |
| `CF_API_TOKEN` | **強烈建議** | 第 3 步取得的 Cloudflare Workers AI Token |
| `LINE_ADMIN_USER_ID` | 選填 | 你的個人 LINE User ID（僅在報錯時私訊提醒） |
| `LINE_TARGET_ID` | 選填 | 留空 = 群發給所有加好友的家人；要發特定家庭群組才填 Group ID |

4. **立即手動測試**：
   - 到倉庫上方 **Actions** ➔ 選 **fu日常 Daily Health Newsletter** ➔ 點 **Run workflow**，1～2 分鐘內即可收到第一封 `fu日常` 早安健康報＋3:4 可愛風圖卡！

---

## 日常微調說明

- **調整衛教語氣或飲食習慣**：直接改 [prompts/health_skill.md](prompts/health_skill.md)。
- **調整可愛圖卡樣式、色盤與畫風**：直接改 [scripts/render_health_card.py](scripts/render_health_card.py)。
- **修改發送時間**：編輯 [.github/workflows/daily-health-newsletter.yml](.github/workflows/daily-health-newsletter.yml) 的 `cron`（台灣時間減 8 小時為 UTC）。
