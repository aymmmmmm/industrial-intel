import { expect, test } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

test("固定采集真实配置、候选及草稿入口", async ({ page }) => {
  const credential = JSON.parse(
    readFileSync(resolve("../data/local-admin-credentials.json"), "utf8"),
  );
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByLabel("账号", { exact: true }).fill(credential.username);
  await page.getByLabel("密码", { exact: true }).fill(credential.password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await page.getByRole("button", { name: /固定采集/ }).click();
  await expect(
    page.getByRole("heading", { name: "固定来源采集" }),
  ).toBeVisible();
  await expect(page.locator(".collection-plan")).toHaveCount(6);
  await expect(page.getByText(/自动生成每天最多 6 篇/)).toContainText(
    "gpt-6.1-sol / medium",
  );
  const plans = (
    await (await page.request.get("/api/admin/collection/plans")).json()
  ).items;
  expect(plans.filter((p: { enabled: boolean }) => p.enabled)).toHaveLength(5);
  const arxiv = plans.find((p: { name: string }) => p.name.startsWith("arXiv"));
  await expect(
    page
      .locator(`[data-plan-id="${arxiv.id}"]`)
      .getByRole("button", { name: "立即检查" }),
  ).toBeDisabled();
  const directory = resolve(
    "../artifacts/collection-validation-20261103/browser",
  );
  mkdirSync(directory, { recursive: true });
  await page.screenshot({ path: `${directory}/desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth + 1,
      ),
    )
    .toBeTruthy();
  await page.screenshot({ path: `${directory}/mobile.png`, fullPage: true });
  const items = await (
    await page.request.get("/api/admin/collection/items?limit=100")
  ).json();
  const draft = items.items.find(
    (i: { article_id: string | null }) => i.article_id,
  );
  if (draft) {
    await page.getByLabel("查看来源").selectOption(draft.plan_id);
    const row = page.locator(`[data-item-id="${draft.id}"]`);
    await row.getByRole("button", { name: "打开草稿" }).click();
    await expect(page.getByLabel("文章标题", { exact: true })).toBeVisible();
    const a = await (
      await page.request.get(`/api/admin/articles/${draft.article_id}`)
    ).json();
    expect(a.status).toBe("draft");
    expect(a.published_version).toBeNull();
    expect(
      (await page.request.get(`/api/articles/${draft.article_id}`)).status(),
    ).toBe(404);
  }
  expect(errors).toEqual([]);
});
