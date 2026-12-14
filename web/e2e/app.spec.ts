import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { API, PDF, ask, mockApi, signIn, uploadManual } from "./helpers";

const QUOTE =
  "The compressed air filter must be inspected every 500 operating hours.";

/** Serious and critical accessibility problems only; the dev-tools badge is not our page. */
async function expectAccessible(page: Page) {
  const result = await new AxeBuilder({ page })
    .exclude("nextjs-portal")
    .analyze();
  const serious = result.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical",
  );
  expect(serious.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
}

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("the sign-in page refuses a wrong password, then lets the account in", async ({
    page,
  }) => {
    await page.goto("/login");
    await expectAccessible(page);
    await page.getByLabel("Email").fill("dev@doclens.test");
    await page.getByLabel("Password").fill("not-the-password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.locator("main [role=alert]")).toHaveText(
      "Wrong email or password.",
    );
    await expect(page).toHaveURL(/\/login/);

    await page.getByLabel("Password").fill("dev-only-password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL("/");
  });

  test("a guest asks about the example manual and can reach nothing else", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/login/);
    await expectAccessible(page);
    await page.getByRole("button", { name: "Try it as a guest" }).click();
    await expect(page).toHaveURL("/");

    await page
      .getByRole("button", {
        name: "What must I do before any service work?",
      })
      .click();
    await expect(page.getByText("From the top passage.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Add PDF" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Remove / })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Eval" })).toHaveCount(0);
    await expectAccessible(page);
    await page.getByRole("button", { name: "Open page" }).click();
    await expect(page.getByText(/Page \d+ of 10/)).toBeVisible();

    // The server refuses, whatever the browser sends.
    expect((await page.request.get(`${API}/chats`)).status()).toBe(403);
    const upload = await page.request.post(`${API}/documents`, {
      multipart: {
        files: {
          name: "manual.pdf",
          mimeType: "application/pdf",
          buffer: Buffer.from("%PDF-1.4"),
        },
      },
    });
    expect(upload.status()).toBe(403);

    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/login/);
  });

  test("an unsigned visitor is sent to the sign-in page", async ({
    page,
    context,
  }) => {
    await context.clearCookies();
    await page.goto("/");
    await expect(page).toHaveURL(/\/login/);
  });
});

test("upload a PDF, ask, check the quote on the page, and the chat is kept", async ({
  page,
}) => {
  await signIn(page);
  await expect(page.getByRole("button", { name: "New chat" })).toBeVisible();
  await uploadManual(page);

  await ask(page, "how often is the air filter inspected");
  await expect(page.getByText("Confidence: High")).toBeVisible();
  await expect(
    page.getByText("1 of 1 claims have an exact quote"),
  ).toBeVisible();
  await expect(
    page.getByRole("listitem").filter({ hasText: "Quote check" }),
  ).toBeVisible();
  await expectAccessible(page);

  await page.getByRole("button", { name: "Similar passages" }).click();
  await expect(
    page.getByRole("button", { name: /manual\.pdf · p\. \d/ }).first(),
  ).toBeVisible();

  await page.getByRole("button", { name: "Open page" }).click();
  await expect(page.getByText(/Page \d of 3/)).toBeVisible();
  await expect(page.getByTestId("highlight").first()).toBeVisible();

  // The chat was saved: it is in the list after a reload, and opens with its answer.
  await page.reload();
  const history = page.getByRole("navigation", { name: "Chats" });
  await history
    .getByRole("button", {
      name: "how often is the air filter inspected",
      exact: true,
    })
    .click();
  await expect(page.getByText("Confidence: High")).toBeVisible();
  await expect(page.getByText(QUOTE)).toBeVisible();
});

test("deleting a chat asks first, then removes it from the list and the server", async ({
  page,
}) => {
  await signIn(page);
  await uploadManual(page);
  await ask(page, "how often is the air filter inspected");
  const history = page.getByRole("navigation", { name: "Chats" });
  await expect(
    history.getByRole("button", { name: /^Delete chat/ }),
  ).toBeAttached();

  await history
    .getByRole("button", { name: /^Delete chat/ })
    .click({ force: true });
  await expect(page.getByText("Delete this chat?")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(
    history.getByRole("button", { name: /^Delete chat/ }),
  ).toBeAttached();

  await history
    .getByRole("button", { name: /^Delete chat/ })
    .click({ force: true });
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("No chats yet")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Ask any PDF, with receipts." }),
  ).toBeVisible();
});

test("a question the documents cannot answer shows an abstain with no confidence", async ({
  page,
}) => {
  await signIn(page);
  await uploadManual(page);
  const retrieval = {
    gate: { status: "off", score: 0.31, floor: null },
    trace: {},
    hits: [],
  };
  await mockApi(page, "**/chat", "POST", {
    status: 200,
    type: "text/event-stream",
    body:
      `event: stage\ndata: ${JSON.stringify({ name: "retrieve", seconds: 0.01 })}\n\n` +
      `event: retrieval\ndata: ${JSON.stringify(retrieval)}\n\n` +
      `event: abstain\ndata: ${JSON.stringify({ reason: "not_in_documents", nearby: [] })}\n\n`,
  });
  await ask(page, "what is the capital of australia");
  await expect(page.getByText("Not found in your documents")).toBeVisible();
  await expect(page.getByText("Confidence: None")).toBeVisible();
  await expect(page.getByText("Model · skipped")).toBeVisible();
  await expectAccessible(page);
});

test("a server failure is shown as an error, not as a blank answer", async ({
  page,
}) => {
  await signIn(page);
  await uploadManual(page);
  await mockApi(page, "**/chat", "POST", {
    status: 503,
    type: "application/json",
    body: JSON.stringify({ detail: "Services are not configured." }),
  });
  await ask(page, "anything");
  await expect(page.locator("main [role=alert]")).toContainText(
    "Services are not configured.",
  );
});

test("Hebrew switches the page to right to left, and stays after a reload", async ({
  page,
}) => {
  await signIn(page);
  await page.getByRole("button", { name: "עב" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("button", { name: "צ׳אט חדש" })).toBeVisible();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await page.getByRole("button", { name: "EN", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
});

test("the eval page runs a JSON file of cases and shows the report", async ({
  page,
}) => {
  await signIn(page);
  await uploadManual(page);
  await page.goto("/eval");
  await page
    .locator('input[type="file"]')
    .setInputFiles(path.join(__dirname, "fixtures", "cases.json"));
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByRole("heading", { name: /e2e smoke/ })).toBeVisible();
  await expect(page.getByRole("cell", { name: "en-1" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Download report" }),
  ).toBeVisible();

  const bad = path.join(__dirname, "fixtures", "not-json.txt");
  fs.writeFileSync(bad, "{ nope");
  await page.locator('input[type="file"]').setInputFiles(bad);
  await expect(page.locator("main [role=alert]")).toHaveText(
    "That file is not valid JSON.",
  );
  fs.unlinkSync(bad);
});

test("a failed first upload says why, even before any document exists", async ({
  page,
}) => {
  await signIn(page);
  await mockApi(page, "**/documents", "POST", {
    status: 503,
    type: "application/json",
    body: JSON.stringify({ detail: "Not configured: GEMINI_API_KEY" }),
  });
  await page.locator('input[type="file"]').first().setInputFiles(PDF);
  await expect(page.locator("main [role=alert]")).toContainText(
    "Upload failed: Not configured: GEMINI_API_KEY",
  );
});

test("the example manual loads with one click and its questions are ready", async ({
  page,
}) => {
  await signIn(page);
  await page.getByRole("button", { name: "Try the example manual" }).click();
  await page
    .getByRole("button", { name: "What must I do before any service work?" })
    .click();
  await expect(page.getByText(/Confidence:/)).toBeVisible();
});

test("uploading the PDF again brings the pages of an old chat back", async ({
  page,
}) => {
  await signIn(page);
  await uploadManual(page);
  await ask(page, "how often is the air filter inspected");
  await expect(page.getByText("Confidence: High")).toBeVisible();

  // The document expires: its quote stays in the chat, its page does not.
  const [doc] = await (await page.request.get(`${API}/documents`)).json();
  await page.request.delete(`${API}/documents/${doc.doc_id}`);
  await page.reload();
  const history = page.getByRole("navigation", { name: "Chats" });
  await history
    .getByRole("button", {
      name: "how often is the air filter inspected",
      exact: true,
    })
    .click();
  await expect(page.getByText(/Page unavailable/)).toBeVisible();
  await expect(page.getByText(/no longer in your library/)).toBeVisible();

  await uploadManual(page); // a new document id, the same name
  await expect(page.getByText(/Page unavailable/)).toBeHidden();
  await expect(page.getByText(/no longer in your library/)).toBeHidden();
  await page.getByRole("button", { name: "Open page" }).click();
  await expect(page.getByTestId("highlight").first()).toBeVisible();
});
