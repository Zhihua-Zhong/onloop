import { expect, test } from "@playwright/test";

// The New-project wizard's folder browser (the lead's guided run: typing a path is not acceptable). The demo server
// offers temporary folders only, never the person's own.

test("Browse… finds a folder, makes a new one inside it, and fills in the path", async ({ page }) => {
  await page.goto("/#/new");
  await page.getByTestId("browse").click();
  const picker = page.getByTestId("folder-picker");
  await expect(picker.getByTestId("picker-places")).toContainText("Demo folders");
  const folders = picker.getByTestId("picker-folders");
  await expect(folders.getByTestId("picker-folder")).toHaveText(["notes", "work"]); // no hidden folder, no file
  await folders.getByTestId("picker-folder").filter({ hasText: "work" }).click();
  await expect(folders.getByTestId("picker-folder")).toHaveText(["demo-shop"]);
  await picker.getByTestId("picker-new").click();
  await picker.getByTestId("picker-new-name").fill("my shop");
  await picker.getByTestId("picker-new-go").click();
  await expect(picker.getByTestId("picker-path")).toContainText("my shop");
  await expect(folders).toContainText("No folders in here.");
  await picker.getByTestId("picker-use").click();
  await expect(page.getByTestId("folder")).toHaveValue(/[\\/]work[\\/]my shop$/);
});
