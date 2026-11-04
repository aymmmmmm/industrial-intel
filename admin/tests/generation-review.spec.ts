import { openImportTask } from "./import-navigation";
import { expect, test } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

test("真实生成草稿的后台查看、引用、编辑入口与成员隔离", async ({ page }) => {
  const credential = JSON.parse(
    readFileSync(resolve("../data/local-admin-credentials.json"), "utf8"),
  );
  const article = JSON.parse(
    readFileSync(resolve("../artifacts/generation/article.json"), "utf8"),
  );
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByLabel("账号", { exact: true }).fill(credential.username);
  await page.getByLabel("密码", { exact: true }).fill(credential.password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(
    page.getByRole("navigation", { name: "后台导航" }),
  ).toBeVisible();
  const imports = await (
    await page.request.get("/api/admin/imports?limit=100")
  ).json();
  const sourceTask = imports.items.find(
    (item: { version_id: string }) =>
      item.version_id === article.sources[0].document_version_id,
  );
  await openImportTask(page, sourceTask.id);
  const panel = page.getByRole("region", { name: "解读与洞察生成" });
  await expect(
    panel.getByText("已保存待审核草稿", { exact: true }),
  ).toBeVisible();
  await panel.getByRole("button", { name: "打开待审核草稿" }).click();
  await expect(page.getByLabel("一句话解读", { exact: true })).toHaveValue(
    article.content.reading.lead,
  );
  await expect(page.getByLabel("一句话洞察", { exact: true })).toHaveValue(
    article.content.insight.lead,
  );
  await page.getByRole("button", { name: "预览文章", exact: true }).click();
  await expect(page.locator(".article-preview h1")).toHaveText(
    article.content.title,
  );
  await expect(page.locator(".article-preview .eyebrow")).toContainText(
    "日期未知",
  );
  const citation = page.locator(".article-preview .citation").first();
  await citation.locator("summary").click();
  await expect(
    citation.getByRole("link", { name: "原文链接" }),
  ).toHaveAttribute("href", article.sources[0].url);
  const output = resolve("../artifacts/generation/browser");
  mkdirSync(output, { recursive: true });
  await page.screenshot({
    path: `${output}/draft-desktop.png`,
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    ),
  ).toBeTruthy();
  await page.screenshot({ path: `${output}/draft-mobile.png`, fullPage: true });
  await page.getByRole("button", { name: "返回编辑", exact: true }).click();
  await page
    .getByLabel("一句话洞察", { exact: true })
    .fill(article.content.insight.lead + " 临时编辑");
  const dialog = page.waitForEvent("dialog");
  const navigation = page.getByRole("button", { name: "运行状态" }).click();
  await (await dialog).accept();
  await navigation;
  await expect(page.getByText("已接入 Codex", { exact: true })).toBeVisible();
  const stored = await page.request.get(`/api/admin/articles/${article.id}`);
  expect(stored.status()).toBe(200);
  const body = await stored.json();
  expect(body.content).toEqual(article.content);
  expect(body.status).toBe("draft");
  expect(body.published_version).toBeNull();
  expect((await page.request.get(`/api/articles/${article.id}`)).status()).toBe(
    404,
  );
  expect(errors).toEqual([]);
});
