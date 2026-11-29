# Pawabase as code (`.pwa`)

An environment written as files. The dashboard and the files are two views of the same thing:
`GET …/code` writes what is live, `POST …/code/plan` says what your edits would change, and
`POST …/code/deploy` makes the environment match. Studio's **Code** workspace does all three.

## Declarations

```
resource orders {
    description: "Customer orders"
    fields {
        total   integer  required
        status  string   required  default="pending"  enum=["pending", "paid"]
    }
}

policy staff { condition: { role: "staff" } }

route POST "/orders/{id}/pay" { handler: "pay", policy: "authenticated" }
```

Every property is the one the Platform API takes. Kinds: `settings`, `auth`, `secret` (name only),
`role`, `org_permission`, `org_role`, `schema`, `policy`, `resource`, `ai_provider`, `ai_model`,
`mail_kit`, `mail_template`, `flow`, `route`, `bucket`, `subscription`, `webhook`, `inbound_hook`,
`schedule`, `connection`, `knowledge_base`, `agent`, `realtime_channel`, `status_page`, `alarm`,
`machine`, `dashboard`.

Not in code: secret and key values, API keys, your app's users, data rows, logs.

## Flows

Each line is a step and runs after the one above it. A step is named with `name =` when later steps
use it, and its result is just `name` (no `{{ }}`, no `steps.x.output`).

```
flow pay {
    on request
    order = orders.get(input.params.id) else fail 404 "No such order"
    if order.status == "pending" and order.total > 0 {
        paid = orders.update(order.id, { status: "paid" })
        emit "order.paid" { order_id: order.id }
        return 200 paid
    } else {
        fail 409 "Already paid"
    }
}
```

| Write | Means |
|---|---|
| `on request` / `on event "x"` / `on schedule "0 1 * * *"` / `on webhook` / `on manual` | how it starts |
| `orders.get(id)` / `.create({…})` / `.update(id, {…})` / `.delete(id)` / `.increment(id, {…})` | one record |
| `orders.list(where: {…}, sort: "-created_at", limit: 20)` | records: `name.data`, `name.total` |
| `if … { } else { }`, `each list.data { }`, `while … { }` | branches and loops (`item` inside `each`) |
| `return 201 order`, `fail 404 "message"` | answer |
| `emit "order.paid" {…}`, `set {…}` | events, variables |
| `… else fail 404 "x"` | the step's other way out (`missing`, `failed`) |
| `mail.send(to: auth.email, …)` | any other block, by its key |

Values start from `input`, `auth`, `vars`, `item`, `env` or a step's name. Text with values inside
keeps the template form: `"Hello {{ input.body.name }}"`. Branches by output name go in braces after
a step (`x = http.request(…) { failed { … } }`); `connect a.true -> b` draws any other line, and
`start` begins a step that follows nothing. The long form `x = resource.get(resource: "orders", …)`
still works.

## Conditions

In `if`, `while`, policies and anywhere a `condition` or `policy` goes:
`==` `!=` `>` `>=` `<` `<=` `in` `not in` `contains` `starts with` `ends with` `matches`, `x exists`,
`x is empty`, `and`, `or`, `not`, brackets, and `role("staff")`, `owner("owner_id")`, `authenticated`.
There is no arithmetic in a condition: use a `math.calculate` step.

```
policy own_or_staff { condition: record.owner_id == auth.user_id or role("staff") }
```

## Rules of deploying

* Removing a declaration deletes the thing. Deletes and dropped columns need confirming.
  `settings`, `auth`, `secret` and `mail_kit` are never deleted by leaving them out.
* A kind that can't be read right now is left completely alone.
* A deploy is applied step by step; if one is refused, the earlier ones stay. The plan checks
  everything first, and History can put the environment back to before a deploy.
* When a dashboard edit changes something, its declaration is written again: comments above it
  stay, comments inside it don't. Everything else in the files is left as it was.

## From your machine

```
export PAWABASE_URL=… PAWABASE_ENV=… PAWABASE_KEY=…   # a secret key with the Code scope
python -m pawabase_server.pwa.cli pull ./app
python -m pawabase_server.pwa.cli plan ./app
python -m pawabase_server.pwa.cli deploy ./app
```
