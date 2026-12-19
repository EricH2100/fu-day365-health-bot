/**
 * fu日常｜Cloudflare Workers 免費毫秒級精準定時鬧鐘（0 丟單、永久 $0）
 *
 * 排程（Cron Trigger）：58 21 * * * （= 台灣時間每天早上 05:58 準點觸發）
 * 作用：直接呼叫 GitHub workflow_dispatch 立即啟動生成並於 ~06:00 準時推播 LINE。
 *
 * 需在 Cloudflare Worker Settings -> Variables and Secrets 新增 1 個 Secret：
 *   GH_DISPATCH_TOKEN : 具備 EricH2100/fu-day365-health-bot 的 Actions: Read and write 權限之 GitHub Token
 */

const GITHUB_OWNER = "EricH2100";
const GITHUB_REPO = "fu-day365-health-bot";
const HEALTH_WORKFLOW_FILE = "daily-health-newsletter.yml";
const FINANCE_WORKFLOW_FILE = "daily-finance-newsletter.yml";
const FOOD_WORKFLOW_FILE = "daily-food-study.yml";
const JUNIOR_WORKFLOW_FILE = "daily-junior-study.yml";

async function triggerGitHubWorkflow(env, workflowFile) {
  const url = `https://api.github.com/repos/${GITHUB_OWNER}/${GITHUB_REPO}/actions/workflows/${workflowFile}/dispatches`;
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
    throw new Error(`GitHub dispatch failed (${workflowFile}, ${resp.status}): ${errText}`);
  }
  return { ok: true, workflowFile, status: resp.status, triggeredAt: new Date().toISOString() };
}

export default {
  // 支援多排程：
  //   58 21 * * * = 台灣時間每天 05:58 -> fu日常每日健康報 ＋ fu日常每日理財報（約 06:00 準時推播）
  //   58 3 * * *  = 台灣時間每天 11:58 -> 高一食品加工 ＋ 國一各科每日小知識（約 12:00 準時推播）
  async scheduled(event, env, ctx) {
    if (event.cron === "58 3 * * *") {
      ctx.waitUntil(
        Promise.all([
          triggerGitHubWorkflow(env, FOOD_WORKFLOW_FILE),
          triggerGitHubWorkflow(env, JUNIOR_WORKFLOW_FILE),
        ])
      );
      return;
    }
    ctx.waitUntil(
      Promise.all([
        triggerGitHubWorkflow(env, HEALTH_WORKFLOW_FILE),
        triggerGitHubWorkflow(env, FINANCE_WORKFLOW_FILE),
      ])
    );
  },

  // 開啟網址時只顯示健康狀態，不誤觸發推播
  async fetch(request, env) {
    return new Response(
      JSON.stringify({
        service: "fu日常（健康報＋理財報）& 食品加工 & 國一全科 精準鬧鐘",
        status: "ready",
        schedules_taipei: [
          "05:58 daily (fu日常每日健康報 + fu日常每日理財報)",
          "11:58 daily (食品加工小知識 + 國一各科小知識)",
        ],
      }),
      { headers: { "Content-Type": "application/json; charset=utf-8" } }
    );
  },
};
