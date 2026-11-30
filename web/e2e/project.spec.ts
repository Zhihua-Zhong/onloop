import path from "node:path";
import { expect, test } from "@playwright/test";
import { demoDir } from "./demo";

// The New-project wizard and a project's page (0.8.0, decision 0022), clicked through as a person would, against the
// demo server's projects API. Its registry is the demo's own, and a stand-in claude answers (web/e2e/fake_claude.py):
// no real session, no model call. The project made here lives in the demo's own folder and goes with it.

test("the wizard: create from the template, pick the team, accept a roadmap, then look at the project", async ({ page }, info) => {
  const folder = path.join(await demoDir(), `wizard-${info.project.name}-${Date.now()}`);
  const name = `notes ${info.project.name}`;
  await page.goto("/#/new");
  await page.getByTestId("folder").fill(folder);
  await page.getByTestId("name").fill(name);
  await page.getByTestId("look").click();
  await expect(page.getByTestId("found")).toContainText("does not exist yet");
  await page.getByTestId("connect-go").click();

  await expect(page).toHaveURL(/step=team/);
  await expect(page.getByTestId("role-builder")).toContainText("builds what each milestone asks");
  await page.getByTestId("team-go").click();
  await expect(page.getByTestId("team-result")).toContainText("builder: session ready");
  await expect(page.getByTestId("team-result")).toContainText("reviewer: session ready");
  await page.getByTestId("team-next").click();

  await page.getByTestId("goal").fill("add tasks with due dates, list the overdue ones, with tests");
  await page.getByTestId("propose").click();
  await expect(page.getByTestId("milestone-edit")).toHaveCount(3);
  await page.getByLabel("m1 title").fill("every task can carry a due date");
  await page.getByTestId("accept").click();

  await expect(page.getByTestId("view-project")).toBeVisible();
  await expect(page.getByTestId("looking")).toContainText(`Looking at ${name}, read-only`);
  await expect(page.getByTestId("project-progress")).toContainText("0 of 3 milestones closed");
  await expect(page.getByTestId("milestone").first()).toContainText("every task can carry a due date");
  await expect(page.getByTestId("milestone").first()).toContainText("ready when this project is driven");
  await expect(page.locator('[data-testid="checklist-step"][data-done="1"]')).toHaveCount(3);
  await expect(page.locator('[data-testid="checklist-step"][data-next="1"]')).toContainText("See the first hand-off");

  // driving it is one confirm away, and the confirm says what stops being driven
  await page.getByTestId("drive-this").click();
  await expect(page.getByTestId("drive-confirm")).toContainText("website refresh stops being driven; its work waits until you drive it again.");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("drive-confirm")).toHaveCount(0);
});

test("a folder with files in it is for Import, not the template", async ({ page }) => {
  const folder = path.join(await demoDir(), "second"); // the demo's other project: it has files
  await page.goto("/#/new");
  await page.getByTestId("folder").fill(folder);
  await page.getByTestId("look").click();
  await expect(page.getByTestId("has-files")).toContainText("the template needs a new or empty folder");
  await expect(page.getByTestId("connect-go")).toBeDisabled();
  await page.getByRole("button", { name: "Import it instead" }).click();
  await expect(page.getByTestId("connect-import")).toHaveAttribute("aria-checked", "true");
});

test("the switcher lists the projects and opens the wizard", async ({ page }, info) => {
  test.skip(info.project.name === "phone", "the switcher is in the drawer on a phone; the desktop run covers it");
  await page.goto("/#/");
  await page.getByTestId("project-switcher").click();
  await expect(page.getByTestId("project-menu")).toContainText("website refresh");
  await page.getByTestId("new-project").click();
  await expect(page.getByTestId("view-new")).toBeVisible();
});
