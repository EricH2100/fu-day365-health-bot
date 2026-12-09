# Privacy Policy / 隱私權政策 — fu日常 (coach fu api)

Last updated: 2026-12-09

## 1. Purpose / 應用程式用途
**coach fu api** is a private, personal automation tool built exclusively for the channel owner of **「fu日常」** (`https://github.com/EricH2100/fu-day365-health-bot`). Its sole purpose is to automatically upload daily health education YouTube Shorts drafts and assign them to the owner's designated playlist (`每日健康報`).

## 2. Data Accessed & Stored / 資料存取與保存
- This application uses Google OAuth 2.0 (`https://www.googleapis.com/auth/youtube`) strictly on behalf of the authorized channel owner.
- It only uploads owner-generated video files (`videos.insert`), looks up or creates the owner's playlist (`playlists.list` / `playlists.insert`), and adds uploaded videos to that playlist (`playlistItems.insert`).
- OAuth credentials (`YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`) are stored exclusively in the owner's private GitHub Actions Secrets and local environment.
- No third-party user data is collected, shared, sold, or transferred to any external party.

## 3. Data Deletion & Revocation / 資料刪除與撤銷授權
- The channel owner may revoke access at any time from Google Account Security Settings: https://myaccount.google.com/permissions
- Upon revocation, all stored tokens become immediately invalid and can be deleted from GitHub Actions Secrets and local `.env`.

## 4. Contact / 聯絡方式
Repository & Owner: https://github.com/EricH2100/fu-day365-health-bot
