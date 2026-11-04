import { expect, type Page } from "@playwright/test";

export async function openImportTask(page: Page, taskId: string) {
  await expect(page.locator("[data-task-id]").first()).toBeVisible();
  const task = page.locator(`[data-task-id="${taskId}"]`);
  for (let index = 0; index < 20 && (await task.count()) === 0; index++) {
    const previous = await page
      .locator("[data-task-id]")
      .first()
      .getAttribute("data-task-id");
    const next = page.getByRole("button", { name: "下一页", exact: true });
    await expect(next).toBeEnabled();
    await next.click();
    await expect(page.locator("[data-task-id]").first()).not.toHaveAttribute(
      "data-task-id",
      previous!,
    );
  }
  await task.getByRole("button", { name: "查看原文", exact: true }).click();
}
