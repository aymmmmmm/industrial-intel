import { test, expect } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

const directory = resolve("../artifacts/digest-validation-20261103");

test("正式库空期次和工作日日程不会发布未审核内容", async ({ page }) => {
  const credentials = JSON.parse(
    readFileSync(resolve("../data/local-admin-credentials.json"), "utf8"),
  );
  await page.goto("/");
  await page.getByLabel("账号", { exact: true }).fill(credentials.username);
  await page.getByLabel("密码", { exact: true }).fill(credentials.password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await page.getByRole("button", { name: /日报与周报/ }).click();
  await expect(page.getByRole("heading", { name: "日报与周报" })).toBeVisible();
  await page.locator(".digest-schedule summary").click();
  await expect(page.getByLabel("日报包含周末")).not.toBeChecked();
  await expect(page.getByLabel("日报时间", { exact: true })).toHaveValue(
    "08:30",
  );
  await expect(page.getByLabel("周报时间", { exact: true })).toHaveValue(
    "17:00",
  );
  await page.getByRole("button", { name: "查看收录文章", exact: true }).click();
  await expect(
    page.getByText("没有符合窗口的已审核发布文章，不会调用模型。"),
  ).toBeVisible();
  await page.locator(".digest-list-item").first().click();
  await expect(
    page.getByText(
      "本期没有符合条件的已审核发布文章，未调用模型。已有版本不会被空结果覆盖。",
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "审核并发布", exact: true }),
  ).toHaveCount(0);
  mkdirSync(directory + "/browser", { recursive: true });
  await page.screenshot({
    path: directory + "/browser/live-empty-desktop.png",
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
    path: directory + "/browser/live-empty-mobile.png",
    fullPage: true,
  });
});

test.describe("隔离测试库的真实模型汇总", () => {
  test.use({
    baseURL: process.env.INTEL_DIGEST_VALIDATION_URL || "http://127.0.0.1:8770",
  });
  test.skip(
    !process.env.INTEL_DIGEST_VALIDATION_URL,
    "仅在明确提供隔离测试地址时执行模拟审核",
  );
  test("周报预览、引用版本、编辑、审核及已发布版本隔离", async ({ page }) => {
    expect(process.env.INTEL_DIGEST_VALIDATION_URL).toBe(
      "http://127.0.0.1:8770",
    );
    const credentials = JSON.parse(
      readFileSync("/tmp/intel-digests/credentials.json", "utf8"),
    );
    const original = JSON.parse(
      readFileSync(directory + "/weekly.json", "utf8"),
    );
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("/");
    await page.getByLabel("账号", { exact: true }).fill(credentials.username);
    await page.getByLabel("密码", { exact: true }).fill(credentials.password);
    await page.getByRole("button", { name: "登录", exact: true }).click();
    await page.getByRole("button", { name: /日报与周报/ }).click();
    await page.getByRole("button", { name: "每周汇总", exact: true }).click();
    await page.locator(".digest-list-item").first().click();
    await expect(page.locator(".digest-preview h1")).toHaveText(
      original.content.title,
    );
    await expect(page.locator(".digest-theme")).toHaveCount(
      original.content.themes.length,
    );
    await page.locator(".digest-sources>summary").click();
    await page.locator(".digest-frozen-source>summary").first().click();
    await expect(page.locator(".digest-frozen-source[open]")).toContainText(
      original.sources[0].content.reading.lead,
    );
    await page.locator(".digest-frozen-source>summary").first().click();
    await page.evaluate(() => {
      const el = document.createElement("div");
      el.textContent = "独立测试库 · 审核发布操作仅用于流程验证";
      el.style.cssText =
        "position:fixed;top:0;right:0;z-index:9999;background:#fff3cd;padding:6px;font-size:12px";
      document.body.append(el);
    });
    mkdirSync(directory + "/browser", { recursive: true });
    await page.screenshot({
      path: directory + "/browser/isolated-weekly-desktop.png",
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
      path: directory + "/browser/isolated-weekly-mobile.png",
      fullPage: true,
    });
    await expect(
      page.getByRole("button", { name: "审核并发布", exact: true }),
    ).toBeDisabled();
    expect(
      (await page.request.get("/api/digests/" + original.id)).status(),
    ).toBe(404);
    await page
      .getByRole("checkbox", {
        name: "已核对主题结论、原文引用、适用条件及来源版本变化",
      })
      .check();
    await page.getByRole("button", { name: "审核并发布", exact: true }).click();
    await expect(page.locator(".digest-toolbar .badge")).toHaveText("已发布");
    const published = await (
      await page.request.get("/api/digests/" + original.id)
    ).json();
    expect(published.content).toEqual(original.content);
    await page.getByRole("button", { name: "编辑汇总", exact: true }).click();
    await page
      .getByLabel("汇总标题", { exact: true })
      .fill(original.content.title + "（隔离编辑验证）");
    await expect(
      page.getByRole("button", { name: "审核并发布", exact: true }),
    ).toBeDisabled();
    await page.getByRole("button", { name: "保存修改", exact: true }).click();
    await expect(
      page.getByRole("button", { name: "保存修改", exact: true }),
    ).toBeDisabled();
    expect(
      (await (await page.request.get("/api/digests/" + original.id)).json())
        .content,
    ).toEqual(original.content);
    await page.getByRole("button", { name: "撤回汇总", exact: true }).click();
    await expect(page.locator(".digest-toolbar .badge")).toHaveText("已撤回");
    expect(
      (await page.request.get("/api/digests/" + original.id)).status(),
    ).toBe(404);
    expect(errors).toEqual([]);
  });
});
