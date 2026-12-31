// Policies in Studio: what a policy reference means in plain words, and how it decides for a given caller. It mirrors the server's
// engine (pawabase_server/policies/engine.py): the same built-ins, shorthands, comparisons and the rule that service credentials
// always pass, so trying a policy here gives the answer the server would.

export const BUILTIN_POLICIES = {
  public: { condition: true, description: "Anyone, including people who are not signed in." },
  deny: { condition: false, description: "Nobody, except your servers." },
  authenticated: { condition: { authenticated: true }, description: "Any signed-in user." },
  service: { condition: { service: true }, description: "Only your servers (secret keys) and Studio." },
  owner: { condition: { owner: "owner_id" }, description: "The user whose id is in the record's owner_id." },
  mfa: { condition: { all: [{ authenticated: true }, { aal: "aal2" }] }, description: "Signed in with a second factor." },
  org_member: { condition: { exists: "$auth.org_id" }, description: "Signed in to an organization." },
  org: { condition: { org: "org_id" }, description: "Rows of the organization the caller is signed in to." },
};
export const PARAMETERISED = ["role", "permission", "owner", "scope", "kind", "org", "org_role", "org_permission", "team"];

const BINARY = new Set(["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "contains", "starts_with", "ends_with", "matches"]);
const SHORTHANDS = new Set(["authenticated", "role", "permission", "owner", "service", "kind", "scope", "aal", "org", "org_role", "org_permission", "team"]);

// ── resolving and evaluating ────────────────────────────────────────────

/** The condition a reference stands for: a built-in, `role:admin`, one of the environment's policies, an inline condition, or a list (all). */
export function resolveRef(ref, policies = {}) {
  if (ref === null || ref === undefined) return BUILTIN_POLICIES.authenticated.condition;
  if (typeof ref === "boolean" || (ref && typeof ref === "object" && !Array.isArray(ref))) return ref;
  if (Array.isArray(ref)) return { all: ref.map((r) => resolveRef(r, policies)) };
  if (typeof ref === "string") {
    if (policies[ref] !== undefined) return policies[ref];
    if (BUILTIN_POLICIES[ref]) return BUILTIN_POLICIES[ref].condition;
    const at = ref.indexOf(":");
    if (at > 0) {
      const kind = ref.slice(0, at);
      const arg = ref.slice(at + 1);
      if (arg && PARAMETERISED.includes(kind)) return { [kind]: arg };
    }
    throw new Error(`unknown policy “${ref}”`);
  }
  throw new Error("not a policy");
}

/** A condition with the names inside it (`{any: ["owner", {role: "admin"}]}`) replaced by what they stand for, as the server reads it. */
export function spelled(condition, policies = {}, depth = 0) {
  if (depth > 20) throw new Error("policies that use each other in a circle");
  if (typeof condition === "string") return spelled(resolveRef(condition, policies), policies, depth + 1);
  const [[op, arg] = []] = condition && typeof condition === "object" && !Array.isArray(condition) ? Object.entries(condition) : [];
  if ((op === "all" || op === "any") && Array.isArray(arg)) return { [op]: arg.map((c) => spelled(c, policies, depth + 1)) };
  if (op === "not") return { not: spelled(arg, policies, depth + 1) };
  if (op === "policy") return spelled(String(arg), policies, depth + 1);
  return condition;
}

function lookup(context, path) {
  if (path === "now") return new Date();
  let current = context;
  for (const part of path.split(".")) {
    if (current === null || current === undefined) return undefined;
    if (Array.isArray(current) && /^\d+$/.test(part)) current = current[Number(part)];
    else if (typeof current === "object") current = current[part];
    else return undefined;
  }
  return current;
}
function resolve(operand, context) {
  if (typeof operand === "string" && operand.startsWith("$")) return operand.startsWith("$$") ? operand.slice(1) : lookup(context, operand.slice(1));
  return operand;
}
// ids arrive as numbers from the database and as strings from tokens: compare them the same
const norm = (v) => (typeof v === "number" && Number.isInteger(v) ? String(v) : v);
const nil = (v) => v === null || v === undefined;
const same = (a, b) => {
  const x = norm(a), y = norm(b);
  if (nil(x) && nil(y)) return true;
  return typeof x === "object" && x !== null ? JSON.stringify(x) === JSON.stringify(y) : x === y;
};

function compare(op, left, right) {
  switch (op) {
    case "eq": return same(left, right);
    case "ne": return !same(left, right);
    case "gt": return !nil(left) && !nil(right) && left > right;
    case "gte": return !nil(left) && !nil(right) && left >= right;
    case "lt": return !nil(left) && !nil(right) && left < right;
    case "lte": return !nil(left) && !nil(right) && left <= right;
    case "in": return !nil(right) && Array.isArray(right) && right.some((v) => same(left, v));
    case "not_in": return nil(right) || !Array.isArray(right) || !right.some((v) => same(left, v));
    case "contains": return Array.isArray(left) ? left.some((v) => same(v, right)) : !nil(left) && String(left).includes(String(right));
    case "starts_with": return !nil(left) && String(left).startsWith(String(right));
    case "ends_with": return !nil(left) && String(left).endsWith(String(right));
    case "matches": try { return !nil(left) && new RegExp(String(right)).test(String(left)); } catch { return false; }
    default: throw new Error(`unknown operator “${op}”`);
  }
}

/** A shorthand spelled out, as the server expands it. */
export function expandShorthand(op, arg) {
  const list = (v) => (Array.isArray(v) ? v : [v]);
  switch (op) {
    case "authenticated": return { eq: ["$auth.authenticated", Boolean(arg)] };
    case "role": return { any: list(arg).map((r) => ({ contains: ["$auth.roles", r] })) };
    case "permission": return { all: list(arg).map((p) => ({ any: [{ contains: ["$auth.permissions", p] }, { contains: ["$auth.permissions", "*"] }] })) };
    case "owner": return { all: [{ authenticated: true }, { eq: [`$record.${typeof arg === "string" ? arg : "owner_id"}`, "$auth.user_id"] }] };
    case "service": return { eq: ["$credential.is_service", Boolean(arg)] };
    case "kind": return { eq: ["$auth.kind", arg] };
    case "scope": return { contains: ["$credential.scopes", arg] };
    case "aal": return { eq: ["$auth.aal", arg] };
    case "org": return { all: [{ exists: "$auth.org_id" }, { eq: [`$record.${typeof arg === "string" ? arg : "org_id"}`, "$auth.org_id"] }] };
    case "org_role": return { all: [{ exists: "$auth.org_id" }, { in: ["$auth.org_role", list(arg)] }] };
    case "org_permission": return { all: [{ exists: "$auth.org_id" }, ...list(arg).map((p) => ({ any: [{ contains: ["$auth.org_permissions", p] }, { contains: ["$auth.org_permissions", "*"] }] }))] };
    case "team": return { any: list(arg).map((t) => ({ contains: ["$auth.org_teams", t] })) };
    default: throw new Error(`unknown shorthand “${op}”`);
  }
}

export function evaluate(condition, context) {
  if (typeof condition === "boolean") return condition;
  if (!condition || typeof condition !== "object") throw new Error("a rule must be true, false or an object");
  const entries = Object.entries(condition);
  if (entries.length !== 1) throw new Error("a rule has exactly one operator");
  const [[op, arg]] = entries;
  if (op === "all") return arg.every((c) => evaluate(c, context));
  if (op === "any") return arg.some((c) => evaluate(c, context));
  if (op === "not") return !evaluate(arg, context);
  if (BINARY.has(op)) return compare(op, resolve(arg[0], context), resolve(arg[1], context));
  if (op === "exists") return !nil(resolve(arg, context));
  if (op === "truthy") return Boolean(truthy(resolve(arg, context)));
  if (op === "empty") return !truthy(resolve(arg, context));
  if (SHORTHANDS.has(op)) return evaluate(expandShorthand(op, arg), context);
  throw new Error(`unknown operator “${op}”`);
}
// Python's truth: empty lists and objects are false too
const truthy = (v) => (Array.isArray(v) ? v.length > 0 : v && typeof v === "object" ? Object.keys(v).length > 0 : Boolean(v));

/** May this caller do it? `{allowed, reason}`; service credentials pass before any rule is read, as on the server. */
export function decide(ref, context, policies = {}) {
  if (lookup(context, "credential.is_service")) return { allowed: true, reason: "Your servers' keys always pass." };
  try {
    return { allowed: evaluate(spelled(resolveRef(ref, policies), policies), context), reason: null };
  } catch (error) {
    return { allowed: false, reason: error.message };
  }
}

// ── who might be asking ─────────────────────────────────────────────────

const anonymousAuth = { authenticated: false, kind: "anonymous", user_id: null, email: null, roles: [], permissions: [], org_id: null, org_role: null, org_permissions: [], org_teams: [], aal: null };
const user = (extra) => ({ ...anonymousAuth, authenticated: true, kind: "user", user_id: "usr_1", email: "ada@example.com", aal: "aal1", ...extra });
const appKey = { is_service: false, role: "publishable", scopes: [], key_id: "key_pub" };

/** Callers to try a policy against. Each is the `auth` and `credential` parts of the server's policy context. */
export const PERSONAS = [
  { id: "anonymous", label: "Someone not signed in", auth: anonymousAuth, credential: appKey },
  { id: "user", label: "A signed-in user", auth: user(), credential: appKey },
  { id: "mfa", label: "A user with a second factor", auth: user({ aal: "aal2" }), credential: appKey },
  { id: "admin", label: "A user with the admin role", auth: user({ roles: ["admin"], permissions: ["*"] }), credential: appKey },
  { id: "member", label: "A member of an organization", auth: user({ org_id: "org_1", org_role: "member", org_permissions: ["read"], org_teams: [] }), credential: appKey },
  { id: "org_admin", label: "An organization's admin", auth: user({ org_id: "org_1", org_role: "admin", org_permissions: ["*"], org_teams: ["finance"] }), credential: appKey },
  { id: "server", label: "Your server (secret key)", auth: anonymousAuth, credential: { is_service: true, role: "secret", scopes: ["*"], key_id: "key_sec" } },
];

// ── in plain words ──────────────────────────────────────────────────────

const LIST = (v) => (Array.isArray(v) ? v : [v]).map(String);
const or = (items) => (items.length <= 1 ? items[0] || "" : `${items.slice(0, -1).join(", ")} or ${items[items.length - 1]}`);
const and = (items) => {
  // "except …" parts read as a tail: "signed-in users, except when …"
  const main = items.filter((t) => !t.startsWith("except "));
  const tail = items.filter((t) => t.startsWith("except "));
  const head = main.length <= 1 ? main[0] || "" : `${main.slice(0, -1).join(", ")} and ${main[main.length - 1]}`;
  return [head, ...tail].filter(Boolean).join(", ");
};
const PATH_WORDS = {
  "$auth.user_id": "their user id", "$auth.email": "their email", "$auth.roles": "their roles", "$auth.permissions": "their permissions",
  "$auth.org_id": "their organization", "$auth.org_role": "their organization role", "$auth.org_teams": "their teams", "$auth.aal": "their sign-in level",
  "$auth.kind": "what kind of caller they are", "$credential.scopes": "their key's scopes", "$request.ip": "their IP address", "$request.method": "the request method",
};
const OP_WORDS = { eq: "is", ne: "is not", gt: "is more than", gte: "is at least", lt: "is less than", lte: "is at most", in: "is one of", not_in: "is none of", contains: "contains", starts_with: "starts with", ends_with: "ends with", matches: "matches" };
function operandWords(v) {
  if (typeof v === "string" && v.startsWith("$")) {
    if (PATH_WORDS[v]) return PATH_WORDS[v];
    const [root, ...rest] = v.slice(1).split(".");
    const field = rest.join(".");
    if (root === "auth") return `their ${field.replace(/_/g, " ")}`;
    if (root === "credential") return `their key's ${field.replace(/_/g, " ")}`;
    if (root === "record") return `the record's ${field}`;
    if (root === "input") return `the input's ${field}`;
    if (root === "request") return `the request's ${field.replace(/^params\./, "").replace(/^query\./, "query ")}`;
    return v.slice(1);
  }
  if (Array.isArray(v)) return or(v.map((x) => `“${x}”`));
  return typeof v === "string" ? `“${v}”` : String(v);
}

/** A condition in a short sentence: who it lets through. */
export function describeCondition(c, depth = 0) {
  if (c === true) return "anyone";
  if (c === false) return "nobody";
  if (typeof c === "string") {
    const known = BUILTIN_POLICIES[c] ?? (c.includes(":") ? { condition: resolveRef(c) } : null);
    return known ? describeCondition(known.condition, depth + 1) : `whoever the policy “${c}” lets in`;
  }
  if (!c || typeof c !== "object" || depth > 4) return "a custom rule";
  const [[op, arg] = []] = Object.entries(c);
  switch (op) {
    case "all": return and(arg.map((x) => describeCondition(x, depth + 1)));
    case "any": return arg.length ? `either ${or(arg.map((x) => describeCondition(x, depth + 1)))}` : "nobody";
    case "not": {
      const inner = describeCondition(arg, depth + 1);
      return inner.startsWith("when ") ? `except ${inner}` : `anyone but ${inner}`;
    }
    case "policy": return describeCondition(String(arg), depth);
    case "authenticated": return arg ? "signed-in users" : "people who are not signed in";
    case "role": return `users with the ${or(LIST(arg))} role`;
    case "permission": return `users allowed to ${and(LIST(arg))}`;
    case "owner": return `the record's owner (${typeof arg === "string" ? arg : "owner_id"})`;
    case "service": return arg ? "your servers" : "anyone but your servers";
    case "kind": return `${arg} callers`;
    case "scope": return `keys with the ${arg} scope`;
    case "aal": return arg === "aal2" ? "users signed in with a second factor" : `sign-in level ${arg}`;
    case "org": return `rows of their own organization (${typeof arg === "string" ? arg : "org_id"})`;
    case "org_role": return `organization ${or(LIST(arg))}s`;
    case "org_permission": return `organization members allowed to ${and(LIST(arg))}`;
    case "team": return `members of the ${or(LIST(arg))} team`;
    case "exists": return `when ${operandWords(arg)} is set`;
    case "truthy": return `when ${operandWords(arg)} is true`;
    case "empty": return `when ${operandWords(arg)} is empty`;
    default:
      if (BINARY.has(op) && Array.isArray(arg)) return `when ${operandWords(arg[0])} ${OP_WORDS[op]} ${operandWords(arg[1])}`;
      return "a custom rule";
  }
}

/** A whole reference in words, starting with a capital. */
export function describePolicy(ref, policies = {}) {
  if (ref === null || ref === undefined) return "Signed-in users (the default).";
  if (typeof ref === "string" && BUILTIN_POLICIES[ref] && policies[ref] === undefined) return BUILTIN_POLICIES[ref].description;
  let text;
  try { text = describeCondition(resolveRef(ref, policies)); } catch (e) { return `Unknown: ${e.message}.`; }
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}
