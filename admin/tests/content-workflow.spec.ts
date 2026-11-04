import { expect, test } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

test("真实原文导入、证据、编辑、发布与撤回", async ({ page }) => {
  const credential = JSON.parse(
    readFileSync(resolve("../data/local-admin-credentials.json"), "utf8"),
  );
  const output = resolve("../artifacts/browser");
  mkdirSync(output, { recursive: true });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto("/");
  await page.getByLabel("账号", { exact: true }).fill(credential.username);
  await page.getByLabel("密码", { exact: true }).fill(credential.password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("heading", { name: "原文导入" })).toBeVisible();
  await page
    .getByLabel("原文链接")
    .fill("https://docs.litmus.io/litmusedge/product-features/digital-twins");
  const newImportResponse = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/admin/imports") &&
      response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "导入原文", exact: true }).click();
  const newImport = await (await newImportResponse).json();
  const task = page.locator(`[data-task-id="${newImport.id}"]`);
  await expect(task.locator(".badge")).toHaveText("解析完成", {
    timeout: 80000,
  });
  await task.getByRole("button", { name: "查看原文" }).click();
  await expect(page.locator(".source-block").first()).toBeVisible();
  await page.screenshot({ path: output + "/import.png" });
  const candidates = await page.locator(".source-block").all();
  let chosen = candidates[0];
  for (const candidate of candidates) {
    const text = await candidate.innerText();
    if (/model/i.test(text) && text.length > 130) {
      chosen = candidate;
      break;
    }
  }
  await chosen.getByRole("button", { name: "提取证据" }).click();
  const claim = `联调验证证据 ${Date.now()}：原文描述设备模型。`;
  await page.getByLabel("支持的事实").fill(claim);
  await page
    .getByLabel("适用条件与限制")
    .fill("用于界面与引用流程检查，正式文章仍需内容审核。");
  await page.getByRole("button", { name: "保存证据", exact: true }).click();
  await expect(page.locator(".evidence-item").first()).toContainText(claim);
  await page.getByRole("button", { name: "整理为文章" }).click();
  const title = `联调验证 · Litmus 设备模型 ${Date.now()}`;
  await page.getByLabel("文章标题").fill(title);
  await page
    .getByLabel("事件标识", { exact: true })
    .fill(`test:browser:${Date.now()}`);
  await page.getByLabel("发布机构或期刊").fill("Litmus");
  await page.getByLabel("证据性质说明").fill("依据厂商技术文档；联调验证文章");
  await page
    .getByLabel("短版解读", { exact: true })
    .fill("文档介绍了设备模型与实例的数据组织方式。");
  await page
    .getByLabel("短版洞察", { exact: true })
    .fill("统一设备背景有助于数据复用，实际效果取决于现场映射。");
  await page
    .getByLabel("一句话解读", { exact: true })
    .fill("设备数据可以通过模型与实例组织。");
  await page
    .getByLabel("解读正文 1", { exact: true })
    .fill("文档说明模型与实例的组织方式。本篇仅验证导入、证据引用与发布流程。");
  await page
    .locator(".section-editor.reading .evidence-picker summary")
    .click();
  await page
    .locator(".section-editor.reading .checkbox")
    .filter({ hasText: claim })
    .getByRole("checkbox")
    .check();
  await page
    .getByLabel("一句话洞察", { exact: true })
    .fill("统一设备背景有助于减少数据适配工作。");
  await page
    .getByLabel("洞察正文 1", { exact: true })
    .fill(
      "应用仍需要正确建立设备与测点映射，不能把数据结构能力等同于已经获得生产收益。",
    );
  await page.getByRole("button", { name: "保存草稿", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText("草稿已保存");
  await page.getByRole("button", { name: "预览文章", exact: true }).click();
  await expect(page.locator(".article-preview")).toContainText(title);
  await page.locator(".article-preview").scrollIntoViewIfNeeded();
  await page.screenshot({ path: output + "/article-preview.png" });
  await page.getByRole("button", { name: "检查已保存的文章" }).click();
  await expect(page.locator(".publish-panel .success")).toContainText(
    "检查通过",
  );
  await page
    .getByLabel("已人工核对事实、数字、实验条件及洞察的适用边界")
    .check();
  await page.getByRole("button", { name: "发布给团队", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText(
    "文章已发布，团队成员可以阅读",
  );
  const publicResult = await page.request.get(
    "/api/articles?q=" + encodeURIComponent(title),
  );
  expect((await publicResult.json()).total).toBe(1);
  await page.screenshot({ path: output + "/published.png" });
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "撤回文章", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText("文章已撤回");
  expect(
    (
      await (
        await page.request.get("/api/articles?q=" + encodeURIComponent(title))
      ).json()
    ).total,
  ).toBe(0);
  await page.getByRole("button", { name: "新建文章", exact: true }).click();
  await page.getByLabel("文章标题").fill("未保存的内容");
  page.once("dialog", (dialog) => dialog.dismiss());
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "运行状态" })
    .click();
  await expect(
    page.getByRole("heading", { name: "文章管理", exact: true }),
  ).toBeVisible();
  page.once("dialog", (dialog) => dialog.accept());
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "运行状态" })
    .click();
  await expect(
    page.getByRole("heading", { name: "运行状态", exact: true }),
  ).toBeVisible();
  await page.screenshot({ path: output + "/overview.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: output + "/overview-mobile.png" });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
});
