/** A small shop's backend, made up the same way each time. Development only: nothing in src/ reads this. */
let seed = 7;
const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
export const pick = <T>(list: readonly T[]): T => list[Math.floor(random() * list.length)]!;
export const between = (low: number, high: number) => Math.floor(low + random() * (high - low + 1));
const hex = (n: number) => Array.from({ length: n }, () => Math.floor(random() * 16).toString(16)).join("");
export const uuid = () => `${hex(8)}-${hex(4)}-4${hex(3)}-a${hex(3)}-${hex(12)}`;
export const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();
const DAY = 86_400;
const ME = "ada@example.com";

const FIRST = ["Ngozi", "Tunde", "Amara", "Kofi", "Zainab", "Emeka", "Yemi", "Fatima", "Chidi", "Aisha", "Kwame", "Halima", "Bola", "Sade", "Ifeanyi", "Nneka"];
const LAST = ["Okafor", "Bello", "Mensah", "Adeyemi", "Ibrahim", "Eze", "Balogun", "Nwosu", "Owusu", "Danjuma"];
const AGENTS = ["Mozilla/5.0 (iPhone; CPU iPhone OS 26_0) Safari/604.1", "Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/143.0 Safari/537.36", "Mozilla/5.0 (Linux; Android 16) Chrome/143.0 Mobile", "Mozilla/5.0 (Windows NT 10.0) Firefox/146.0"];
export type Any = Record<string, any>;

export const users: Any[] = Array.from({ length: 64 }, (_, i) => {
  const name = `${pick(FIRST)} ${pick(LAST)}`;
  return {
    id: uuid(), email: `${name.toLowerCase().replace(" ", ".")}${i || ""}@example.com`, name, roles: i % 9 === 0 ? ["support"] : i % 21 === 1 ? ["admin"] : [], has_password: i % 3 > 0 || i % 2 > 0, identities: i % 3 ? [] : [{ id: `i${i}`, provider: "google", email: null, last_sign_in_at: null }], permissions: [], username: null,
    app_metadata: i % 9 === 0 ? { team: "lagos" } : {}, user_metadata: { locale: "en" }, blocked: i % 17 === 5, email_verified: i % 11 !== 3, mfa_enabled: i % 9 === 0, created_at: ago(DAY * i + between(60, 40_000)), last_sign_in_at: i % 11 === 3 ? null : ago(between(30, DAY * 6)),
  };
});
export const sessions = (user: Any): Any[] => (user.last_sign_in_at ? AGENTS.slice(0, 2).map((user_agent, i) => ({ id: `${user.id}-${i}`, method: i ? "oauth:google" : "password", aal: "aal1", ip: `102.89.${40 + i}.17`, user_agent, created_at: ago(DAY * (i + 2)), last_refreshed_at: ago(400 + i * DAY) })) : []);
export const history: Any[] = Array.from({ length: 140 }, (_, i) => {
  const user = pick(users);
  const success = random() > 0.14;
  return { id: `h${i}`, user_id: user.id, email: user.email, kind: i % 13 === 4 ? "sign_out" : i % 17 === 3 ? "password_changed" : "sign_in", method: pick(["password", "password", "oauth:google", "magic_link", "passkey"]), success, reason: success ? null : pick(["Wrong password", "The link had run out"]), ip: `102.89.${between(1, 200)}.${between(1, 250)}`, user_agent: pick(AGENTS), at: ago(i * 700 + between(0, 300)) };
});
export const roles: Any[] = [{ key: "admin", name: "Admin", permissions: ["*"] }, { key: "support", name: "Support agent", permissions: ["orders.read", "orders.refund", "customers.read"] }, { key: "warehouse", name: "Warehouse", permissions: ["orders.read", "products.*"] }];
export const orgs: Any[] = ["Lagoon Foods", "Harmattan Books", "Palm & Co", "Savanna Labs", "Blue Kiosk"].map((name, i) => ({
  id: uuid(), slug: name.toLowerCase().replace(/[^a-z]+/g, "-"), name, suspended: i === 3, require_mfa: i === 0, max_members: i ? null : 25, created_at: ago(DAY * (i * 9 + 3)), app_metadata: {},
  people: users.slice(i * 5, i * 5 + 3 + i).map((user, j) => ({ user_id: user.id, email: user.email, name: user.name, role: j ? "member" : "owner", joined_at: ago(DAY * (i + j + 1)) })),
}));
export const authSettings: Any = {
  project_name: "Harmattan Store", signup_enabled: true, methods: { password: true, magic_link: true, email_code: false, passkeys: true, anonymous: false }, password_policy: { min_length: 10, upper: false, lower: false, digit: true, symbol: false },
  access_token_seconds: 3600, session_days: 30, email_verification_required: null, email_ready: true, mfa: { enabled: true, email: true, required: false }, site_url: "https://shop.example.com", redirect_urls: ["https://admin.example.com", "http://localhost:3000"], hooks: { before_signup: null, before_token: "add-plan" },
};
export const providers: Any[] = [{ name: "google", enabled: true, client_id: "482910.apps.googleusercontent.com", has_secret: true, scopes: ["email", "profile"] }, { name: "github", enabled: false, client_id: "Iv1.8a61f9b3a7aba766", has_secret: true, scopes: [] }, ...["microsoft", "discord", "apple"].map((name) => ({ name, enabled: false, client_id: "", has_secret: false, scopes: [] }))].map((one) => ({ ...one, configured: one.has_secret, callback_url: `http://localhost:4401/auth/v1/callback/${one.name}` }));
const mail = (title: string, text: string, button: string) => `<div style="background:#f4f5f7;padding:40px 16px;font-family:system-ui,sans-serif">
  <div style="max-width:480px;margin:auto;background:#fff;border-radius:10px;padding:32px;color:#1c1d1f">
    <h1 style="font-size:20px;margin:0 0 12px">${title}</h1>
    <p style="line-height:1.6;margin:0 0 24px">${text}</p>
    ${button}
  </div>
</div>`;
const key = (text: string) => `<a href="{{link}}" style="display:inline-block;background:#202124;color:#fff;border-radius:8px;padding:10px 16px;text-decoration:none">${text}</a>`;
export const templates: Any[] = [
  { name: "verify", subject: "Confirm your email", html: mail("Confirm your email", "Hello {{name}}, one click and your account is ready.", key("Confirm email")), variables: ["name", "link"] },
  { name: "recovery", subject: "Choose a new password", html: mail("Choose a new password", "Someone asked for a new password for {{email}}. If it was not you, leave this email be.", key("Choose a password")), variables: ["email", "link"] },
  { name: "magic", subject: "Your sign-in link", html: mail("Sign in", "This link works once, for 15 minutes.", key("Sign in")), variables: ["link"] },
  { name: "email_code", subject: "{{code}} is your code", html: mail("Your code", "Type it where you are signing in.", '<p style="font:600 28px monospace;letter-spacing:6px;margin:0">{{code}}</p>'), variables: ["code"] },
].map((one) => ({ ...one, text: `${one.subject}\n\n${one.name === "email_code" ? "{{code}}" : "{{link}}"}\n`, changed: one.name === "verify" }));
export const firstTemplates = structuredClone(templates);
export const admins: Any[] = [{ id: "a1", email: ME, created_at: ago(DAY * 40), last_sign_in_at: ago(60) }, { id: "a2", email: "tunde@example.com", created_at: ago(DAY * 12), last_sign_in_at: ago(DAY) }];

const col = (name: string, type: string, more: Any = {}) => ({ name, type, nullable: true, default: null, generated: false, unique: false, comment: null, ...more });
const id = () => col("id", "uuid", { nullable: false, default: "gen_random_uuid()", unique: true });
const made = () => col("created_at", "timestamp with time zone", { nullable: false, default: "now()" });
const settings = (more: Any = {}) => ({ operations: {}, owner_field: null, events: false, search: [], hidden: [], readonly: [], ...more });
const all = (rule: unknown) => ({ list: rule, get: rule, create: rule, update: rule, delete: rule });
export const tables: Any[] = [
  { name: "customers", primary_key: "id", links: [], exposed: true, columns: [id(), col("name", "text", { nullable: false }), col("email", "text", { nullable: false, unique: true }), col("phone", "text"), col("owner_id", "text"), col("notes", "text"), made()], settings: settings({ operations: { ...all("owner"), create: "authenticated", list: { any: [{ owner: "owner_id" }, { role: ["support", "admin"] }] } }, owner_field: "owner_id", events: true, search: ["name", "email"], hidden: ["notes"] }) },
  { name: "orders", primary_key: "id", links: [{ column: "customer_id", table: "customers", to: "id" }], exposed: true, columns: [id(), col("number", "bigint", { nullable: false, unique: true }), col("customer_id", "uuid", { nullable: false }), col("status", "text", { nullable: false, default: "'pending'::text" }), col("total", "numeric(12,2)", { nullable: false }), col("paid", "boolean", { nullable: false, default: "false" }), col("tags", "text[]"), col("details", "jsonb"), col("owner_id", "text"), made()], settings: settings({ operations: { list: "own_or_staff", get: "own_or_staff", create: "authenticated", update: "staff", delete: false }, owner_field: "owner_id", events: true, search: ["status"], readonly: ["paid", "total"] }) },
  { name: "products", primary_key: "id", links: [], exposed: true, columns: [id(), col("name", "text", { nullable: false }), col("slug", "text", { nullable: false, unique: true }), col("price", "numeric(12,2)", { nullable: false }), col("in_stock", "boolean", { nullable: false, default: "true" }), col("description", "text"), col("available_on", "date"), made()], settings: settings({ operations: { list: "public", get: "public", create: "staff", update: "staff", delete: "staff" }, events: true, search: ["name", "description"] }) },
  { name: "order_items", primary_key: "id", links: [{ column: "order_id", table: "orders", to: "id" }, { column: "product_id", table: "products", to: "id" }], exposed: true, columns: [id(), col("order_id", "uuid", { nullable: false }), col("product_id", "uuid", { nullable: false }), col("quantity", "integer", { nullable: false, default: "1" }), col("price", "numeric(12,2)", { nullable: false })], settings: settings({ operations: { list: "authenticated", get: "authenticated" } }) },
  { name: "reviews", primary_key: "id", links: [{ column: "product_id", table: "products", to: "id" }], exposed: true, columns: [id(), col("product_id", "uuid", { nullable: false }), col("stars", "smallint", { nullable: false }), col("body", "text"), col("owner_id", "text"), made()], settings: settings({ operations: { list: "public", get: "public", create: "authenticated", update: "owner", delete: "owner" }, owner_field: "owner_id" }) },
  { name: "exchange_rates", primary_key: "currency", links: [], exposed: false, columns: [col("currency", "text", { nullable: false, unique: true }), col("rate", "double precision", { nullable: false }), col("updated_at", "timestamp with time zone", { nullable: false, default: "now()" })], settings: settings() },
  { name: "drafts", primary_key: "id", links: [], exposed: true, columns: [id(), col("title", "text"), made()], settings: settings({ operations: all("owner") }) },
];
const customers = Array.from({ length: 48 }, (_, i) => { const name = `${pick(FIRST)} ${pick(LAST)}`; return { id: uuid(), name, email: `${name.toLowerCase().replace(" ", ".")}${i}@mail.example`, phone: i % 4 ? `+234 80${between(10, 99)} ${between(100, 999)} ${between(1000, 9999)}` : null, owner_id: users[i % 20]!.id, notes: i % 6 ? null : "Prefers to be called after noon.", created_at: ago(DAY * i) }; });
const goods = ["Ankara tote", "Clay water jar", "Shea butter 200 g", "Adire scarf", "Talking drum", "Palm basket", "Brass bangle", "Kola nut bowl", "Raffia hat", "Aso oke cushion", "Bronze mask", "Beaded necklace"].map((name, i) => ({ id: uuid(), name, slug: name.toLowerCase().replaceAll(" ", "-"), price: (between(20, 900) * 50).toFixed(2), in_stock: i % 5 !== 2, description: i % 3 ? "Made by hand in small batches, so no two are quite the same." : null, available_on: i % 4 ? null : "2027-01-15", created_at: ago(DAY * (60 + i)) }));
const orders = Array.from({ length: 184 }, (_, i) => { const customer = pick(customers); const status = pick(["pending", "paid", "paid", "shipped", "shipped", "delivered", "delivered", "cancelled"]); return { id: uuid(), number: 10_384 - i, customer_id: customer.id, status, total: (between(40, 3000) * 50).toFixed(2), paid: !["pending", "cancelled"].includes(status), tags: i % 5 ? null : ["gift"], details: i % 7 ? null : { note: "Leave with the guard", floor: 3 }, owner_id: customer.owner_id, created_at: ago(i * 5200 + between(0, 4000)) }; });
export const rows: Record<string, Any[]> = {
  customers, orders, products: goods,
  order_items: orders.slice(0, 120).map((order) => { const product = pick(goods); return { id: uuid(), order_id: order.id, product_id: product.id, quantity: between(1, 4), price: product.price }; }),
  reviews: Array.from({ length: 36 }, (_, i) => ({ id: uuid(), product_id: pick(goods).id, stars: between(2, 5), body: pick(["Lovely work.", "Smaller than I thought, but well made.", "Came quickly and well packed.", ""]), owner_id: pick(users).id, created_at: ago(DAY * i) })),
  exchange_rates: [["NGN", 1], ["USD", 0.00068], ["GHS", 0.0081], ["KES", 0.088], ["GBP", 0.00051]].map(([currency, rate]) => ({ currency, rate, updated_at: ago(3600) })), drafts: [],
};
export const indexes: Record<string, Any[]> = { orders: [{ name: "orders_created_at", columns: ["created_at"], unique: false, bytes: 40_960 }, { name: "orders_customer_status", columns: ["customer_id", "status"], unique: false, bytes: 57_344 }] };
export const policies: Any[] = [
  { name: "staff", condition: { role: ["admin", "support"] }, description: "People who work here", updated_at: ago(DAY * 3) },
  { name: "own_or_staff", condition: { any: [{ owner: "owner_id" }, "staff"] }, description: "Who made it, or staff", updated_at: ago(DAY * 3) },
  { name: "open_orders", condition: { all: [{ authenticated: true }, { in: ["$record.status", ["pending", "paid"]] }, { not: { exists: "$record.cancelled_at" } }] }, description: "", updated_at: ago(DAY) },
  { name: "same_org", condition: { all: [{ org: "org_id" }, { org_role: ["owner", "admin"] }] }, description: "Managers of the organisation it belongs to", updated_at: ago(DAY * 9) },
];
export const saved: Any[] = [{ id: "q1", name: "Sales by day", sql: "select date_trunc('day', created_at) as day,\n       count(*) as orders,\n       sum(total) as sales\nfrom orders\nwhere paid\ngroup by 1\norder by 1 desc\nlimit 30;" }, { id: "q2", name: "Best sellers", sql: "select p.name, sum(i.quantity) as sold\nfrom order_items i\njoin products p on p.id = i.product_id\ngroup by p.name\norder by sold desc;" }];

const source = (name: string) => ({
  "send-receipt": `import { db, email, env } from "pawabase";

type Order = { id: string; number: number; total: string; customer_id: string };

export default async function sendReceipt(request: Request): Promise<Response> {
  const { record } = (await request.json()) as { record: Order };
  const customer = await db.from("customers").get(record.customer_id);

  await email.send({
    to: customer.email,
    subject: \`Your order \${record.number}\`,
    text: \`Thank you, \${customer.name}. You paid \${record.total}.\`,
  });
  console.log("receipt sent for", record.number);
  return Response.json({ sent: true });
}
`, "daily-report": `import { sql } from "pawabase";

// what sold since yesterday
export default async function dailyReport() {
  const [row] = await sql\`
    select count(*) as orders, coalesce(sum(total), 0) as sales
    from orders where paid and created_at > now() - interval '1 day'\`;
  console.log("orders", row.orders, "sales", row.sales);
  return Response.json(row);
}
` })[name] ?? `export default async function handler(request: Request): Promise<Response> {
  const body = await request.json().catch(() => ({}));
  return Response.json({ ok: true, received: body });
}
`;
const fn = (name: string, description: string, access: unknown, more: Any = {}) => ({ name, description, access, admin: false, sql: false, timeout: 30, version: between(1, 9), updated_at: ago(between(3000, DAY * 20)), runs_today: between(0, 900), failed_today: 0, source: source(name), ...more });
export const functions: Any[] = [
  fn("send-receipt", "Emails a receipt when an order is paid", ["admin"], { admin: true, failed_today: 3 }), fn("daily-report", "Yesterday's sales, each morning", ["admin", "support"], { sql: true, admin: true, runs_today: 1 }),
  fn("checkout", "Starts a payment for a basket", "signed_in"), fn("paystack-events", "Marks orders as paid", "public", { admin: true }), fn("add-plan", "Adds the customer's plan to their token", "key"), fn("search-suggest", "", "public"),
];
export const triggers: Any[] = [
  { id: "t1", function: "send-receipt", kind: "event", event: "orders.updated", enabled: true },
  { id: "t2", function: "daily-report", kind: "schedule", cron: "0 8 * * *", timezone: "Africa/Lagos", enabled: true, next_at: ago(-30_000), last_run: { id: "r1", state: "done", at: ago(DAY - 30_000) } },
  { id: "t3", function: "search-suggest", kind: "schedule", every: "15m", timezone: "UTC", enabled: true, next_at: ago(-500), last_run: { id: "r2", state: "done", at: ago(400) } },
  { id: "t4", function: "add-plan", kind: "schedule", cron: "30 2 * * 1", timezone: "UTC", enabled: false, next_at: null, last_run: { id: "r3", state: "failed", at: ago(DAY * 6) } },
];
export const values: Any[] = [{ name: "PAYSTACK_SECRET", updated_at: ago(DAY * 14) }, { name: "SENDER_NAME", updated_at: ago(DAY * 30) }];
export const runs: Any[] = Array.from({ length: 160 }, (_, i) => {
  const kind = i % 7 === 3 ? "mail" : i % 11 === 6 ? "webhook" : i % 3 === 1 ? "call" : "job";
  const state = i < 3 ? "waiting" : i === 3 ? "running" : i % 19 === 8 ? "failed" : i % 47 === 40 ? "cancelled" : "done";
  const target = kind === "mail" ? pick(users).email : kind === "webhook" ? "https://erp.example.com/hooks" : pick(["send-receipt", "send-receipt", "checkout", "search-suggest", "paystack-events", "daily-report"]);
  const at = i * 340 + between(0, 200);
  const error = state === "failed" ? pick(["TypeError: Cannot read properties of null (reading 'email')\n    at sendReceipt (send-receipt.ts:9:18)", "It took too long."]) : null;
  return {
    id: uuid(), kind, target, state, started_by: kind === "mail" ? "queue" : kind === "call" ? "call" : pick(["event", "schedule", "queue"]), attempts: state === "waiting" ? 0 : state === "failed" ? 5 : 1, max_attempts: 5, duration_ms: ["waiting", "running"].includes(state) ? null : between(12, 900), error,
    created_at: ago(at), due_at: ago(state === "waiting" ? -120 * (i + 1) : at), started_at: state === "waiting" ? null : ago(at - 1), finished_at: ["waiting", "running"].includes(state) ? null : ago(at - 2),
    payload: kind === "mail" ? { subject: "Your order 10384", text: "Thank you." } : { type: "orders.updated", record: { id: uuid(), number: 10_384 - i, total: "24500.00", paid: true } }, result: state === "done" && ["call", "job"].includes(kind) ? { sent: true } : null,
    logs: !["call", "job"].includes(kind) || state === "waiting" ? [] : [{ level: "info", message: `receipt sent for ${10_384 - i}` }, ...(error ? [{ level: "error", message: error.split("\n")[0] }] : [])],
  };
});
export const outgoing: Any[] = [
  { id: "e1", url: "https://erp.example.com/hooks/pawabase", events: ["orders.*"], description: "Stock and accounts", enabled: true, created_at: ago(DAY * 31), failing_since: null },
  { id: "e2", url: "https://hooks.example.net/T02/B7/9fk2", events: ["orders.created", "reviews.created"], description: "Team chat", enabled: true, created_at: ago(DAY * 8), failing_since: ago(7000) },
  { id: "e3", url: "https://old.example.org/in", events: ["*"], description: "", enabled: false, created_at: ago(DAY * 90), failing_since: null },
];
export const deliveries: Any[] = Array.from({ length: 90 }, (_, i) => { const endpoint = i % 4 === 1 ? outgoing[1]! : outgoing[0]!; const bad = endpoint.id === "e2" && i < 12; return { id: uuid(), endpoint: endpoint.id, url: endpoint.url, event: pick(["orders.created", "orders.updated"]), state: i === 0 ? "waiting" : bad ? "failed" : "done", status: i === 0 ? null : bad ? 503 : 200, attempts: i === 0 ? 0 : bad ? 5 : 1, error: bad ? "They answered 503." : null, ms: i === 0 ? null : between(60, 800), created_at: ago(i * 900 + 40), payload: { type: "orders.created", record: { number: 10_384 - i, status: "paid", total: "24500.00" } }, response: i === 0 ? null : bad ? "Service unavailable" : "ok" }; });
export const incoming: Any[] = [{ name: "paystack", kind: "paystack", function: "paystack-events", created_at: ago(DAY * 40), last_at: ago(620) }, { name: "github", kind: "github", function: null, created_at: ago(DAY * 5), last_at: null }];
export const received: Any[] = Array.from({ length: 40 }, (_, i) => ({ id: uuid(), source: "paystack", event: pick(["charge.success", "transfer.success", "refund.processed"]), state: i % 13 === 5 ? "refused" : i % 9 === 7 ? "failed" : "done", error: i % 13 === 5 ? "The signature does not match." : i % 9 === 7 ? "Order not found" : null, ip: "52.31.139.75", at: ago(i * 1900 + 600), headers: { "content-type": "application/json", "user-agent": "Paystack/2.0" }, body: { event: "charge.success", data: { reference: `ps_${hex(10)}`, amount: between(50, 900) * 5000, currency: "NGN" } } }));
export const channels: Any[] = [{ pattern: "orders", subscribe: "staff", publish: false, presence: false, keep: 0 }, { pattern: "chat:*", subscribe: "authenticated", publish: "authenticated", presence: null, keep: 100 }, { pattern: "stock", subscribe: "public", publish: false, presence: false, keep: 1 }].map((rule) => ({ history: null, keep_seconds: 86_400, description: "", ...rule }));
export const buckets: Any[] = [
  { name: "avatars", public: true, policies: { read: "public", list: "authenticated", write: "owner", delete: "owner" }, max_size: 5 * 1024 * 1024, types: ["image/*"] },
  { name: "invoices", public: false, policies: { read: "own_or_staff", list: "staff", write: "staff", delete: false }, max_size: null, types: ["application/pdf"] },
  { name: "product-photos", public: true, policies: { read: "public", list: "public", write: "staff", delete: "staff" }, max_size: 20 * 1024 * 1024, types: ["image/*", "video/*"] },
];
const picture = (hue: string, word: string) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 400"><rect width="600" height="400" fill="${hue}"/><circle cx="300" cy="180" r="90" fill="#fff" opacity=".35"/><text x="300" y="350" text-anchor="middle" font-family="sans-serif" font-size="28" fill="#fff">${word}</text></svg>`;
export const files: Any[] = [
  ...goods.flatMap((product, i) => [1, 2].map((n) => ({ bucket: "product-photos", key: `${product.slug}/${n}.svg`, content_type: "image/svg+xml", body: picture(["#6b7280", "#7c6f64", "#5f6f65"][i % 3]!, product.name), modified: ago(DAY * (i + n)) }))),
  { bucket: "product-photos", key: "readme.txt", content_type: "text/plain", body: "Photos are 3:2, at least 1200 pixels wide.\n", modified: ago(DAY * 70) },
  { bucket: "product-photos", key: "cover.svg", content_type: "image/svg+xml", body: picture("#4b5563", "Harvest sale"), modified: ago(DAY * 4) },
  ...users.slice(0, 130).map((user, i) => ({ bucket: "avatars", key: `${user.id}.svg`, content_type: "image/svg+xml", body: picture("#6b7280", user.name.split(" ")[0]), modified: ago(DAY * i) })),
].map((file) => ({ ...file, size: file.body.length * 37 }));
export const keys: Any[] = [{ id: "k1", name: "Default", kind: "publishable", shown: "pb_pk_7Qm2vXc9RtKe4WzYb8NpLs3HdGf6Ja", created_at: ago(DAY * 40), created_by: null }, { id: "k2", name: "Default", kind: "secret", shown: "pb_sk_9fKq2L…", created_at: ago(DAY * 40), created_by: null }, { id: "k3", name: "Billing server", kind: "secret", shown: "pb_sk_Xe71Bv…", created_at: ago(DAY * 6), created_by: ME }];
export const project: Any = { name: "Harvest", public_url: "https://api.harvest.example", allowed_origins: ["https://shop.example.com"] };
export const audit: Any[] = Array.from({ length: 60 }, (_, i) => { const [action, target, details] = pick<[string, string, Any]>([["table.changed", "orders", { settings: { events: true } }], ["policy.changed", "own_or_staff", { condition: { any: [{ owner: "owner_id" }, "staff"] } }], ["function.changed", "send-receipt", { version: 4 }], ["key.created", "Billing server", { kind: "secret" }], ["user.blocked", users[5]!.email, {}], ["files.bucket.created", "invoices", { public: false }], ["value.set", "PAYSTACK_SECRET", {}]]); return { id: 900 - i, at: ago(i * 6100 + 300), actor: i % 4 ? ME : "tunde@example.com", action, target, details, ip: "102.89.23.8" }; });
export const logs: Any[] = Array.from({ length: 320 }, (_, i) => {
  const [service, method, path, usual] = pick<[string, string, string, number]>([["rest", "GET", "/rest/v1/products", 200], ["rest", "GET", "/rest/v1/orders", 200], ["rest", "POST", "/rest/v1/orders", 201], ["rest", "PATCH", `/rest/v1/orders/${orders[i % 50]!.id}`, 200], ["auth", "POST", "/auth/v1/token", 200], ["functions", "POST", "/functions/v1/checkout", 200], ["storage", "GET", "/storage/v1/files/product-photos/cover.svg", 200], ["webhooks", "POST", "/webhooks/v1/paystack", 202], ["realtime", "GET", "/realtime/v1/socket", 101]]);
  const luck = random();
  const status = luck < 0.015 ? 500 : luck < 0.08 ? (service === "auth" ? 401 : 403) : usual;
  return { id: `l${i}`, at: ago(i * 23 + 4), method, path, status, request: hex(20), agent: pick(AGENTS), ms: status === 500 ? between(200, 900) : between(2, 60), ip: `102.89.${between(1, 200)}.${between(1, 250)}`, actor: random() > 0.4 ? pick(users).email : null, error: status === 500 ? "Something went wrong on our side." : status === 403 ? "You may not do that." : status === 401 ? "The email or password is wrong." : null, service };
});
export const minutes = () => Array.from({ length: 60 }, (_, i) => { const wave = Math.round(60 + 40 * Math.sin(i / 7) + ((i * 37) % 23)); return { minute: new Date(Math.floor(Date.now() / 60_000) * 60_000 - (59 - i) * 60_000).toISOString(), count: wave, errors: i % 13 === 6 ? 7 : i % 5 === 0 ? 1 : 0, ms: 9 + (i % 9) }; });
