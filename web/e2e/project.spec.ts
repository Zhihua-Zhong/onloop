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
  // each card says plainly what the role does and when to pick it (the lead's guided run)
  await expect(page.getByTestId("role-reviewer").getByTestId("role-does")).toHaveText("· only reads: never edits a file");
  await expect(page.getByTestId("role-tester").getByTestId("role-pick")).toContainText("tests written by someone other than the builder");
  // a role of your own, kept as a template, picked for this team
  await page.getByTestId("add-role").click();
  await page.getByTestId("role-name").fill("designer");
  await page.getByTestId("role-responsibility").fill("turns each page into a plain, accessible layout");
  await page.getByTestId("role-temperament").fill("calm; one change at a time");
  await page.getByTestId("role-pattern").fill("Write the layout in docs/layout.md first, then hand the milestone to the builder.");
  await page.getByTestId("role-save").click();
  await expect(page.getByTestId("role-designer")).toContainText("turns each page into a plain, accessible layout");
  await expect(page.getByTestId("role-designer").locator("input[type=checkbox]")).toBeChecked();
  await page.getByTestId("team-go").click();
  await expect(page.getByTestId("team-result")).toContainText("designer: session ready");
  await expect(page.getByTestId("team-result")).toContainText("builder: session ready");
  await expect(page.getByTestId("team-result")).toContainText("reviewer: session ready");
  await page.getByTestId("team-next").click();

  // a goal and a title in the person's own language (the lead's guided run, item 12): nothing cut badly at 390 px.
  // The two strings below are Chinese on purpose (a small product site; every task with a due date), written as escapes
  // so the repository's text stays English only; the browser gets the characters themselves
  const goalZh = "\u505a\u4e00\u4e2a\u5c0f\u578b\u7684\u5546\u54c1\u7ba1\u7406\u7f51\u7ad9\uff1a\u53ef\u4ee5\u6dfb\u52a0\u3001\u7f16\u8f91\u3001\u5220\u9664\u548c\u641c\u7d22\u5546\u54c1\uff0c\u5e76\u9644\u5e26\u6d4b\u8bd5";
  const titleZh = "\u6bcf\u4e2a\u4efb\u52a1\u90fd\u53ef\u4ee5\u5e26\u4e00\u4e2a\u5230\u671f\u65e5\uff0c\u5e76\u4e14\u5728\u5217\u8868\u91cc\u6309\u5230\u671f\u65e5\u6392\u5e8f\u663e\u793a\u51fa\u6765";
  await page.getByTestId("goal").fill(goalZh);
  await page.getByTestId("propose").click();
  await expect(page.getByTestId("milestone-edit")).toHaveCount(3);
  await page.getByLabel("m1 title").fill(titleZh);
  await page.getByTestId("accept").click();

  await expect(page.getByTestId("view-project")).toBeVisible();
  await expect(page.getByTestId("project-state")).toHaveText(`${name}· not driven`);
  await expect(page.getByTestId("project-progress")).toContainText("0 of 3 milestones closed");
  await expect(page.getByTestId("milestone").first()).toContainText(titleZh);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await expect(page.getByTestId("project-left")).toContainText("by the plan");
  await expect(page.getByTestId("milestone").first()).toContainText("ready when this project is driven");
  await expect(page.locator('[data-testid="checklist-step"][data-done="1"]')).toHaveCount(3);
  // the switcher names the project being looked at, with its own state: never another's
  if (info.project.name !== "phone") await expect(page.getByTestId("project-switcher")).toContainText(`${name}not driven`);

  // set up, so it can be driven: one confirm, then Home's overview shows it
  await page.getByTestId("start-driving").click();
  await expect(page.getByTestId("drive-confirm")).toContainText("within one budget shared by every project you drive");
  await page.getByTestId("drive-confirm-go").click();
  await expect(page.getByTestId("project-state")).toHaveText(`${name}· driven`);
  await page.goto("/#/");
  await expect(page.getByTestId("overview-row")).toHaveCount(1);
  await expect(page.getByTestId("overview")).toContainText(name);
  await expect(page.getByTestId("project-card")).toHaveCount(0); // one project, one place
  await expect(page.getByTestId("home-week-of")).toHaveText(`${name}, this week`);
  await expect(page.getByTestId("brief")).toBeVisible(); // the brief and the numbers are still Home's
  // undo: the specs after this one expect Home as the demo has it
  await page.getByTestId("overview").getByRole("link", { name }).click();
  await page.getByTestId("stop-driving").click();
  await expect(page.getByTestId("drive-confirm")).toContainText(`${name} stops being driven; its work waits until you drive it again.`);
  await page.getByTestId("drive-confirm-go").click();
  await expect(page.getByTestId("project-state")).toHaveText(`${name}· not driven`);
});

test("a project not yet set up says what it needs before it can be driven", async ({ page }) => {
  const list = await (await page.request.get("/api/projects")).json();
  const other = list.projects.find((p: { name: string }) => p.name === "website refresh");
  await page.goto(`/#/project/${other.id}`);
  await expect(page.getByTestId("to-drive")).toHaveText("Set the goal to start driving");
  await expect(page.getByTestId("start-driving")).toHaveCount(0);
  await expect(page.getByTestId("agents-now-title")).toContainText("website refresh");
  // looked at, so the switcher names it; then back to the demo's own project for the specs after this one
  await page.evaluate(() => (document.cookie = "onloop_project=; path=/; max-age=0"));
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
