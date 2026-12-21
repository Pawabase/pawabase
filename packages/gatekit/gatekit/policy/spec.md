# Vetto: the policy format

Vetto decides whether a request may do something. Every Pawabase service that guards data installs this package; a
service written in another language implements this document and must pass every case in `vectors/`.

## Conditions

A condition is JSON. One of:

| Form | Allowed when |
| --- | --- |
| `"public"` | always |
| `"authenticated"` | the caller is signed in (`auth.sub` set) |
| `"anonymous"` | the caller is not signed in |
| `"owner"` | shorthand for `{"owner": "owner_id"}` |
| `"mfa"` | shorthand for `{"aal": "aal2"}` |
| `"service"` | the call carries a secret key (`auth.kind == "service"`) |
| `"deny"` | never |
| any other string | the named policy of that name (see below) |
| `{"all": [c, …]}` | every condition holds (an empty list holds) |
| `{"any": [c, …]}` | at least one holds (an empty list does not) |
| `{"not": c}` | `c` does not hold |
| `{"owner": "field"}` | signed in, and `record[field] == auth.sub` |
| `{"org": "field"}` | `auth.org` is set and `record[field] == auth.org` |
| `{"role": "r"}` / `{"role": ["a", "b"]}` | the caller holds the role, or any of them |
| `{"permission": "p"}` / `{"permission": ["p", "q"]}` | the caller holds every one (patterns below) |
| `{"org_role": "r"}` / list | the caller's role in their organization is one of them |
| `{"aal": "aal2"}` | the caller's assurance level is at least this |
| `{"scope": "s"}` | the key the caller used carries scope `s` |
| `{"compare": {"left": ref, "op": op, "right": value-or-ref}}` | the comparison holds |
| `{"policy": "name"}` | the named policy holds |

`ref` is a dotted path: `auth.sub`, `auth.org`, `record.<field>`, `data.<field>`, `request.method`, `request.ip`. Where the right
side is a reference it is written `{"ref": "auth.sub"}`. `op` is one of `eq neq gt gte lt lte in nin contains is_null not_null`.

**Permissions** match by pattern: a held `orders.*` covers `orders.refund`, and `*` covers everything.

**The service rule:** a caller of kind `service` (a secret key) passes every condition except `deny`.

**Named policies** are a map `name → condition`. A reference to a missing name, or a cycle, denies.

## Deciding one record

`evaluate(condition, context, policies) → {allowed, reason}`. `context` holds `auth`, `record`, `data` and `request`. A reference to
something absent is `null`; a comparison with `null` is false except `is_null`/`neq`.

## Lists

`compile_filter(condition, auth, policies)` decides before any rows are read:

- `{"kind": "all"}`: every row may be read,
- `{"kind": "none"}`: no row may be read,
- `{"kind": "sql", "sql": "...", "params": [...]}`: a WHERE fragment with `$1`, `$2`… placeholders.

Parts that don't depend on the record are decided from `auth` at once; record parts become SQL. Columns are written
`"field"` (double quoted, `"` doubled). A condition on `data.*` can't apply to a list and is false.
