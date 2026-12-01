import { readFile } from "node:fs/promises";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { demoDir } from "./demo";

// The Notifications page (decision 0023): sign in with the provider, come back to onloopd's own port, verify the
// address with the code, sign out. Against the demo server's fake provider (tools/fake_oauth.py): no real provider,
// and a secure store in memory.

const ADDRESS = "person@example.test"; // scan:allow - a reserved test domain (RFC 2606); no such mailbox exists

async function sentCode(): Promise<string> {
  const base = (await readFile(path.join(await demoDir(), "fake-oauth.url"), "utf8")).trim();
  const sent = (await (await fetch(`${base}/sent`)).json()) as { to: string; text: string }[];
  const last = sent.filter((m) => m.to === ADDRESS).at(-1);
  const code = last?.text.match(/\b(\d{6})\b/)?.[1];
  if (!code) throw new Error("no code was sent");
  return code;
}

// 0.8.0 ships with email off (email_signin.enabled): the sign-in runs only against a demo started with
// ONLOOP_DEMO_EMAIL=on, and the default demo shows what the release shows, below.
const EMAIL_ON = process.env.ONLOOP_DEMO_EMAIL === "on";

test("0.8.0: email is coming, and nothing on the page can be clicked to set it up", async ({ page }) => {
  test.skip(EMAIL_ON, "the demo has email on");
  await page.goto("/#/notifications");
  await expect(page.getByTestId("notify-answer")).toHaveText("onloop reaches you here only: on Home and under the bell.");
  await expect(page.getByTestId("email-coming")).toContainText("Email: coming");
  await expect(page.getByTestId("view-notifications").getByRole("button")).toHaveCount(0);
  await expect(page.getByTestId("email-card")).toHaveCount(0);
  const posted = await page.request.post("/ui/notify/begin", { data: { address: "x@example.test" }, failOnStatusCode: false }); // scan:allow - a reserved test domain
  expect(posted.status()).toBeGreaterThanOrEqual(400); // no sign-in route behind the page either
});

test("email: signed in, verified with the code, then signed out; nothing secret on the page", async ({ page }) => {
  test.skip(!EMAIL_ON, "email is off in 0.8.0; ONLOOP_DEMO_EMAIL=on runs this");
  await page.goto("/#/notifications");
  await expect(page.getByTestId("notify-answer")).toHaveText("onloop reaches you here only: on Home and under the bell.");
  await expect(page.getByTestId("email-badge")).toHaveText("Off");
  await expect(page.getByTestId("email-begin")).toBeDisabled();
  await page.getByTestId("email-address").fill(ADDRESS);
  await page.getByTestId("email-begin").click(); // to the provider, which consents at once and sends the browser back
  await expect(page).toHaveURL(/\/oauth\/callback|#\/notifications\?signin=ok/);
  await expect(page.getByTestId("email-unverified")).toContainText(`Signed in as ${ADDRESS}`);
  await expect(page.getByTestId("signin-words")).toHaveCount(0); // the card says it: no second line
  await expect(page.getByTestId("email-badge")).toHaveText("Not verified");
  await expect(page.getByTestId("email-unverified")).toContainText("sends nothing to it until you type the code");

  await page.getByTestId("email-send-code").click();
  await expect(page.getByTestId("email-code")).toBeVisible();
  const code = await sentCode();
  const wrong = code === "000000" ? "111111" : "000000";
  await page.getByTestId("email-code").fill(wrong);
  await page.getByTestId("email-verify").click();
  await expect(page.getByTestId("email-error")).toContainText("that code is not the one onloop sent");
  await expect(page.getByTestId("email-badge")).toHaveText("Not verified");
  await page.getByTestId("email-code").fill(code);
  await page.getByTestId("email-verify").click();
  await expect(page.getByTestId("email-badge")).toHaveText("Verified");
  await expect(page.getByTestId("notify-answer")).toHaveText(`Email is set up for ${ADDRESS}. Nothing is sent to it yet: onloop reaches you here only.`);
  const html = await page.content();
  expect(html).not.toMatch(/fake-(refresh|access)-/); // no token ever reaches the page

  await page.getByTestId("email-sign-out").click();
  await expect(page.getByTestId("email-badge")).toHaveText("Off");
  await expect(page.getByTestId("email-address")).toBeVisible();
});

test("the bell leads to Notifications", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("bell").click();
  await page.getByTestId("bell-notifications").click();
  await expect(page.getByTestId("view-notifications")).toBeVisible();
});
