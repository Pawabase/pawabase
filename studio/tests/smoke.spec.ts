import { expect, test, type Page } from "@playwright/test";

const PAGES: [path: string, shows: string][] = [
  ["", "Requests in the last hour"], ["tables", "exchange_rates"], ["tables?new=1", "New table"], ["tables/orders", "customer_id"], ["tables/exchange_rates", "NGN"], ["tables/orders?tab=columns", "Indexes"], ["tables/orders?tab=access", "Read one row"], ["sql", "Sales by day"],
  ["policies", "own_or_staff"], ["policies?policy=open_orders", "Try it"], ["users", "@example.com"], ["roles", "Support agent"], ["organisations", "Lagoon Foods"], ["sign-in", "Ways to sign in"], ["emails", "Reset password"], ["sign-ins", "Sign-in"],
  ["files", "product-photos"], ["files/product-photos", "ankara-tote"], ["functions", "send-receipt"], ["functions?tab=values", "PAYSTACK_SECRET"], ["functions/send-receipt", "sendReceipt"], ["functions/send-receipt?tab=triggers", "orders.updated"], ["functions/send-receipt?tab=runs", "Done"], ["functions/send-receipt?tab=versions", "Live"], ["functions/send-receipt?tab=settings", "Full access to data"],
  ["jobs", "waiting"], ["jobs?tab=schedules", "Every day at 08:00"], ["webhooks", "erp.example.com"], ["webhooks?tab=deliveries", "Delivered"], ["webhooks?tab=incoming", "paystack-events"], ["webhooks?tab=received", "charge.success"],
  ["realtime", "chat:*"], ["realtime?tab=live", "Send a message"], ["logs", "/rest/v1/"], ["api", "Connect"], ["api?on=table:orders", "Add a row"], ["settings", "Websites that may use the API"], ["settings?tab=keys", "Billing server"], ["settings?tab=team", "tunde@example.com"], ["settings?tab=activity", "Table changed"],
];
function watch(page: Page) {
  const wrong: string[] = [];
  page.on("console", (message) => { if (message.type() === "error" || message.type() === "warning") wrong.push(message.text()); });
  page.on("pageerror", (error) => wrong.push(String(error)));
  return wrong;
}
async function signedIn(page: Page) {
  await page.addInitScript(() => window === top && sessionStorage.setItem("pb_studio", JSON.stringify({ token: "mock.test", made: Date.now(), ends: Date.now() + 3_600_000, admin: { id: "a1", email: "ada@example.com" } })));
}
for (const [path, shows] of PAGES) {
  test(`/${path}`, async ({ page }) => {
    const wrong = watch(page);
    await signedIn(page);
    await page.goto(path);
    await expect(page.getByText(shows).filter({ visible: true }).first()).toBeVisible();
    await page.waitForLoadState("networkidle").catch(() => undefined);
    expect(wrong).toEqual([]);
    // nothing makes the page itself scroll sideways
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });
}
test("signing in, and the token stays out of the address", async ({ page }) => {
  const wrong = watch(page);
  const addresses: string[] = [];
  page.on("request", (request) => addresses.push(request.url()));
  await page.goto("policies");
  await page.getByLabel("Email").fill("ada@example.com");
  await page.getByLabel("Password", { exact: true }).fill("a long password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("own_or_staff").first()).toBeVisible();
  expect(addresses.filter((address) => address.includes("mock."))).toEqual([]);
  expect(wrong).toEqual([]);
});
test("writing in a cell", async ({ page }) => {
  await signedIn(page);
  await page.goto("tables/products");
  await page.getByRole("cell", { name: "Raffia hat", exact: true }).dblclick();
  await page.getByRole("textbox", { name: "name" }).fill("Raffia sun hat");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("cell", { name: "Raffia sun hat", exact: true })).toBeVisible();
});
