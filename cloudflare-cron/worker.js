/**
 * fu日常｜Cloudflare Workers 免費毫秒級精準定時鬧鐘（0 丟單、永久 $0）
 *
 * 排程（Cron Trigger）：58 23 * * * （= 台灣時間每天早上 07:58 準點觸發）
 * 作用：直接呼叫 GitHub workflow_dispatch 立即啟動生成並於 ~08:00 準時推播 LINE。
 *
 * 需在 Cloudflare Worker Settings -> Variables and Secrets 新增 1 個 Secret：
 *   GH_DISPATCH_TOKEN : 具備 EricH2100/fu-day365-health-bot 的 Actions: Read and write 權限之 GitHub Token
 */

const GITHUB_OWNER = "EricH2100";
const GITHUB_REPO = "fu-day365-health-bot";
const WORKFLOW_FILE = "daily-health-newsletter.yml";

async function triggerGitHubWorkflow(env) {
  const url = `https://api.github.com/repos/${GITHUB_OWNER}/${GITHUB_REPO}/actions/workflows/${WORKFLOW_FILE}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "fu-daily-cloudflare-cron",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      ref: "main",
      inputs: {
        dry_run: false,
        force_run: false,
        enable_image: true,
      },
    }),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`GitHub dispatch failed (${resp.status}): ${errText}`);
  }
  return { ok: true, status: resp.status, triggeredAt: new Date().toISOString() };
}

export default {
  // 每天台灣時間 07:58（UTC 23:58）由 Cloudflare 全球邊緣節點準點觸發
  async scheduled(event, env, ctx) {
    ctx.waitUntil(triggerGitHubWorkflow(env));
  },

  // 開啟網址時只顯示健康狀態，不誤觸發推播
  async fetch(request, env) {
    return new Response(
      JSON.stringify({ service: "fu日常 07:58 精準鬧鐘", status: "ready", schedule_taipei: "07:58 daily" }),
      { headers: { "Content-Type": "application/json; charset=utf-8" } }
    );
  },
};
