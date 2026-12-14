import { expect, type Page } from "@playwright/test";
import path from "node:path";

export const API = "http://localhost:8001";
export const PDF = path.join(__dirname, "fixtures", "manual.pdf");

/** Starts from an empty library, signed in with the session from global-setup. */
export async function signIn(page: Page): Promise<void> {
  await page.goto("/login"); // any page on the site, so the request context has its cookies
  for (const kind of ["documents", "chats"]) {
    const items = await (await page.request.get(`${API}/${kind}`)).json();
    for (const item of items)
      await page.request.delete(`${API}/${kind}/${item.doc_id ?? item.id}`);
  }
  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());
  await page.reload();
}

export async function uploadManual(page: Page): Promise<void> {
  await page.locator('input[type="file"]').first().setInputFiles(PDF);
  await expect(page.getByText("3 pages")).toBeVisible();
}

export async function ask(page: Page, question: string): Promise<void> {
  await page.getByRole("textbox").fill(question);
  await page.keyboard.press("Enter");
}

/** Answers one API route with a canned reply, so states the fake server cannot produce can be seen. */
export async function mockApi(
  page: Page,
  glob: string,
  method: "GET" | "POST",
  reply: { status: number; body: string; type: string },
) {
  const cors = {
    "Access-Control-Allow-Origin": "http://localhost:3100",
    "Access-Control-Allow-Credentials": "true",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET, POST",
  };
  await page.route(glob, (route) => {
    const request = route.request();
    if (request.method() === "OPTIONS")
      return route.fulfill({ status: 204, headers: cors });
    if (request.method() !== method) return route.fallback();
    return route.fulfill({
      status: reply.status,
      contentType: reply.type,
      headers: cors,
      body: reply.body,
    });
  });
}
