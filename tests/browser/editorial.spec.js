const { test, expect } = require("@playwright/test");

async function login(page) {
  await page.goto("/studio");
  await page.getByLabel("Username", { exact: true }).fill("bst");
  await page.getByLabel("Studio password").fill("browser-test-password");
  await page.getByRole("button", { name: "Enter writing studio" }).click();
  await expect(
    page.getByRole("heading", {
      name: "A little progress, one fieldnote at a time.",
    }),
  ).toBeVisible();
}

async function noOverflow(page) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
  ).toBeTruthy();
}

test("studio requires both username and password", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username", { exact: true }).fill("another-user");
  await page.getByLabel("Studio password").fill("browser-test-password");
  await page.getByRole("button", { name: "Enter writing studio" }).click();
  await expect(page.getByRole("alert")).toHaveText("Username or password did not match.");
  expect((await page.request.get("/api/state")).status()).toBe(401);
  await page.getByLabel("Username", { exact: true }).fill("bst");
  await page.getByLabel("Studio password").fill("browser-test-password");
  await page.getByRole("button", { name: "Enter writing studio" }).click();
  await expect(page.getByRole("button", { name: "Sign out", exact: true })).toBeVisible();
  await noOverflow(page);
});

test("public journal, search, and article reading", async ({
  page,
}, testInfo) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Things built. Lessons kept." }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "When a backup became a recovery plan" }),
  ).toBeVisible();
  await expect(page.getByText("Small tools, fewer repeated steps")).toHaveCount(
    0,
  );
  await noOverflow(page);
  await page.screenshot({
    path: testInfo.outputPath("journal.png"),
    fullPage: true,
  });
  await page
    .getByRole("link", { name: "When a backup became a recovery plan" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Start with the restore" }),
  ).toBeVisible();
  await noOverflow(page);
  await page.goto("/?q=nothing-matches-this-phrase");
  await expect(
    page.getByRole("heading", { name: "No matching fieldnotes" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("write, preview, approve, publish, and keep revisions private", async ({
  page,
}, testInfo) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await login(page);
  await page.screenshot({
    path: testInfo.outputPath("studio.png"),
    fullPage: true,
  });
  const title = `A useful browser experiment ${testInfo.project.name}`;
  await page.getByLabel("Title", { exact: true }).fill(title);
  await page
    .getByLabel("Short introduction")
    .fill("A complete editorial workflow from a blank page.");
  const body = `## A reproducible note\n\nWe write down a concrete idea, add context, and check the result before it goes live. This ${testInfo.project.name} browser exercise verifies that the approved content is the version readers receive.`;
  await page.getByLabel("Your article Markdown").fill(body);
  await page.getByRole("button", { name: "Preview writing" }).click();
  await expect(
    page
      .locator("#preview-panel")
      .getByRole("heading", { name: "A reproducible note" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Fieldnote saved.");
  await page.getByRole("button", { name: "Check overlap" }).click();
  await expect(page.locator("#overlap-report")).toContainText("Checks wording");
  // The two responsive projects intentionally write related articles; explicitly
  // record the original contribution and acknowledge that known overlap.
  await page
    .getByText("Sources & your original contribution", { exact: true })
    .click();
  await page
    .getByLabel("What do you bring to this article?")
    .fill(`An independent end-to-end check on ${testInfo.project.name}.`);
  await page.getByLabel("I reviewed any flagged overlap").check();
  await page.getByRole("button", { name: "Approve revision" }).click();
  await expect(page.getByRole("status")).toContainText(
    "This revision is approved.",
  );
  await page.getByRole("button", { name: "Publish now" }).click();
  await expect(page.getByRole("status")).toContainText(
    "Your fieldnote is live.",
  );
  const slug = await page.getByLabel("Article URL").inputValue();
  await page
    .getByLabel("Your article Markdown")
    .fill(body + "\n\nA private revision must stay private.");
  await page.getByRole("button", { name: "Save draft", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Fieldnote saved.");
  await expect(
    page.getByText(
      "Your published version stays live while you edit this revision.",
    ),
  ).toBeVisible();
  await noOverflow(page);
  const reader = await page.context().newPage();
  await reader.goto("/articles/" + slug);
  await expect(
    reader.getByText("A private revision must stay private."),
  ).toHaveCount(0);
  await expect(reader.getByRole("heading", { name: title })).toBeVisible();
  await reader.close();
  await page.getByRole("button", { name: "Niches & sources" }).click();
  await expect(
    page.getByRole("heading", { name: "Good ideas need a little context." }),
  ).toBeVisible();
  await noOverflow(page);
  await page.getByRole("button", { name: "Activity", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "A clear view of every draft job." }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Publication", exact: true }).click();
  await expect(page.getByLabel("Publication name")).toHaveValue(
    "Chris's fieldnotes",
  );
  await noOverflow(page);
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByLabel("Studio password")).toBeVisible();
  expect(errors).toEqual([]);
});
