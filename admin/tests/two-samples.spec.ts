import { openImportTask } from "./import-navigation";
import { expect, test } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

for (const key of ["phm", "agent"]) {
  test(`${key} 真实草稿内容、日期、引用和未发布状态`, async ({ page }) => {
    const directory = resolve("../artifacts/generation-validation-20261103");
    const article = JSON.parse(
      readFileSync(`${directory}/${key}-article.json`, "utf8"),
    );
    const sample = JSON.parse(
      readFileSync(`${directory}/samples.json`, "utf8"),
    ).find((s: { key: string }) => s.key === key);
    const credential = JSON.parse(
      readFileSync(resolve("../data/local-admin-credentials.json"), "utf8"),
    );
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("/");
    await page.getByLabel("账号", { exact: true }).fill(credential.username);
    await page.getByLabel("密码", { exact: true }).fill(credential.password);
    await page.getByRole("button", { name: "登录", exact: true }).click();
    await openImportTask(page, sample.import_task_id);
    await page
      .getByRole("button", { name: "打开待审核草稿", exact: true })
      .click();
    await expect(page.getByLabel("一句话洞察", { exact: true })).toHaveValue(
      article.content.insight.lead,
    );
    const tableBlock = article.content.reading.blocks.find(
      (b: { type: string }) => b.type === "table",
    );
    if (tableBlock) {
      await expect(
        page.getByLabel("解读正文 5 说明", { exact: true }),
      ).toHaveValue(tableBlock.text);
    }
    await page.getByRole("button", { name: "预览文章", exact: true }).click();
    const preview = page.locator(".article-preview");
    await expect(preview.locator("h1")).toHaveText(article.content.title);
    await expect(preview.locator(".eyebrow")).toContainText(
      article.content.source_date,
    );
    if (key === "phm") {
      await expect(
        preview.getByText(tableBlock.text, { exact: true }),
      ).toBeVisible();
      await expect(preview.locator("tbody tr")).toHaveCount(4);
      await expect(preview.locator("tbody tr").nth(1)).toContainText("1/3");
      await expect(
        preview.getByText(/双侧峭度单指标表现与Z-CHI相当/),
      ).toBeVisible();
      await expect(
        preview.getByText(/现阶段不宜输出可用的剩余寿命数值/),
      ).toBeVisible();
    } else {
      await expect(
        preview.getByText(/没有说明方案会自动下发执行/),
      ).toBeVisible();
      await expect(preview.getByText(/不能合并为整厂收益/)).toBeVisible();
    }
    const citation = preview.locator(".citation").first();
    await citation.locator("summary").click();
    await expect(
      citation.getByRole("link", { name: "原文链接" }),
    ).toHaveAttribute("href", article.sources[0].url);
    mkdirSync(`${directory}/browser`, { recursive: true });
    await page.screenshot({
      path: `${directory}/browser/${key}-desktop.png`,
      fullPage: true,
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect
      .poll(() =>
        page.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth + 1,
        ),
      )
      .toBeTruthy();
    await page.screenshot({
      path: `${directory}/browser/${key}-mobile.png`,
      fullPage: true,
    });
    const saved = await (
      await page.request.get(`/api/admin/articles/${article.id}`)
    ).json();
    expect(saved.content).toEqual(article.content);
    expect(saved.revision).toBe(1);
    expect(saved.status).toBe("draft");
    expect(saved.published_version).toBeNull();
    expect(
      (await page.request.get(`/api/articles/${article.id}`)).status(),
    ).toBe(404);
    expect(errors).toEqual([]);
  });
}
