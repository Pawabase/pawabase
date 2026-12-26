import { expect, test } from "@playwright/test";
import { toCondition, toGroup, type Condition } from "../src/lib/policy";

// what the editor reads and writes again must mean the same
const SAME: Condition[] = [
  true, false, "own_or_staff", { authenticated: true }, { authenticated: false }, { owner: "author" }, { org: "team_id" }, { role: ["admin", "support"] }, { permission: ["orders.read"] }, { org_role: ["owner"] }, { team: ["night"] },
  { all: [{ authenticated: true }, { eq: ["$record.owner_id", "$auth.user_id"] }] }, { any: [{ owner: "owner_id" }, { all: [{ role: ["admin"] }, { not: { eq: ["$record.locked", true] } }] }] },
  { in: ["$record.status", ["paid", 5, "5", true]] }, { not_in: ["$record.status", ["a"]] }, { eq: ["$record.code", "007"] }, { eq: ["$record.code", "7"] }, { eq: ["$record.note", "$$cash"] }, { eq: ["$record.note", "$$now"] }, { gt: ["$record.ends_at", "$now"] }, { eq: ["$record.gone", null] },
  { exists: "$record.paid_at" }, { not: { exists: "$record.paid_at" } }, { matches: ["$record.code", "^\\d+$"] }, { contains: ["$record.tags", "sale"] }, { eq: ["$input.kind", "$record.kind"] },
  // not drawn, but never lost
  { truthy: "$record.live" }, { service: true }, { grants: ["$auth.permissions", "a.b"] }, { eq: ["$request.method", "GET"] }, { in: ["$record.x", ["a,b"]] }, { eq: ["paid", "$record.status"] }, { not: { not: true } }, { eq: ["$record.x", { a: 1 }] },
];
for (const condition of SAME) test(`keeps ${JSON.stringify(condition)}`, () => expect(toCondition(toGroup(condition))).toEqual(condition));
test("names become conditions of the same meaning", () => {
  expect(toCondition(toGroup("public"))).toEqual(true);
  expect(toCondition(toGroup("owner"))).toEqual({ owner: "owner_id" });
  expect(toCondition(toGroup({ role: "admin" }))).toEqual({ role: ["admin"] });
  expect(toCondition(toGroup({ policy: "staff" }))).toEqual("staff");
});
