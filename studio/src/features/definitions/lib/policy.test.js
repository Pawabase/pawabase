import { describe, expect, it } from "vitest";
import { PERSONAS, decide, describePolicy, evaluate, resolveRef } from "@/features/definitions/lib/policy";

const as = (id, extra = {}) => {
  const p = PERSONAS.find((x) => x.id === id);
  return { auth: p.auth, credential: p.credential, ...extra };
};
const who = (ref, policies) => PERSONAS.filter((p) => decide(ref, { auth: p.auth, credential: p.credential }, policies).allowed).map((p) => p.id);

describe("deciding a policy the way the server does", () => {
  it("lets your servers through every policy, even deny", () => {
    expect(decide("deny", as("server")).allowed).toBe(true);
    expect(who("deny")).toEqual(["server"]);
  });

  it("knows the built-ins", () => {
    expect(who("public")).toEqual(PERSONAS.map((p) => p.id));
    expect(who("authenticated")).toEqual(["user", "mfa", "admin", "member", "org_admin", "server"]);
    expect(who("mfa")).toEqual(["mfa", "server"]);
    expect(who("org_member")).toEqual(["member", "org_admin", "server"]);
  });

  it("reads parameterised references", () => {
    expect(who("role:admin")).toEqual(["admin", "server"]);
    expect(who("org_role:admin")).toEqual(["org_admin", "server"]);
    expect(who("team:finance")).toEqual(["org_admin", "server"]);
    expect(who("org_permission:read")).toEqual(["member", "org_admin", "server"]);
  });

  it("checks ownership against the record, with ids compared as text", () => {
    const own = as("user", { record: { owner_id: "usr_1" } });
    const other = as("user", { record: { owner_id: "usr_2" } });
    expect(decide("owner", own).allowed).toBe(true);
    expect(decide("owner", other).allowed).toBe(false);
    expect(evaluate({ eq: ["$record.n", "$input.n"] }, { record: { n: 7 }, input: { n: "7" } })).toBe(true);
  });

  it("combines lists and groups", () => {
    expect(who(["authenticated", "role:admin"])).toEqual(["admin", "server"]);
    expect(who({ any: [{ role: "admin" }, { org_role: ["admin", "owner"] }] })).toEqual(["admin", "org_admin", "server"]);
    expect(who({ not: { authenticated: true } })).toEqual(["anonymous", "server"]);
  });

  it("uses the environment's own policies by name", () => {
    expect(who("staff", { staff: { role: ["admin", "staff"] } })).toEqual(["admin", "server"]);
  });

  it("reads names inside a rule, as the server does", () => {
    const record = { owner_id: "usr_1" };
    expect(decide({ any: ["owner", { role: "admin" }] }, as("admin", { record: { owner_id: "x" } })).allowed).toBe(true);
    expect(decide({ any: ["owner", { role: "admin" }] }, as("user", { record })).allowed).toBe(true);
    expect(decide({ not: "staff" }, as("user"), { staff: { role: "staff" } }).allowed).toBe(true);
    expect(decide("a", as("user"), { a: { all: ["b"] }, b: { all: ["a"] } }).reason).toMatch(/circle/);
    expect(describePolicy({ any: ["owner", "staff"] })).toBe("Either the record's owner (owner_id) or whoever the policy “staff” lets in.");
  });

  it("refuses an unknown policy instead of guessing", () => {
    const answer = decide("nope", as("user"));
    expect(answer.allowed).toBe(false);
    expect(answer.reason).toMatch(/unknown policy/);
    expect(() => resolveRef("role:")).toThrow();
  });
});

describe("a policy in plain words", () => {
  it("says who gets through", () => {
    expect(describePolicy("public")).toMatch(/^Anyone/);
    expect(describePolicy("role:admin")).toBe("Users with the admin role.");
    expect(describePolicy({ all: [{ authenticated: true }, { eq: ["$record.author_id", "$auth.user_id"] }] })).toBe("Signed-in users and when the record's author_id is their user id.");
    expect(describePolicy({ any: [{ role: "admin" }, { team: ["finance", "ops"] }] })).toBe("Either users with the admin role or members of the finance or ops team.");
    expect(describePolicy({ all: [{ authenticated: true }, { not: { starts_with: ["$auth.session_id", "key:"] } }] })).toBe("Signed-in users, except when their session id starts with “key:”.");
    expect(describePolicy({ not: { role: "banned" } })).toBe("Anyone but users with the banned role.");
  });
});
