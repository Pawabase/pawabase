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

```

Every property is the one the Platform API takes. Kinds: `settings`, `auth`, `secret` (name only),
`role`, `org_permission`, `org_role`, `schema`, `policy`, `resource`, `mail_kit`, `mail_template`,
`bucket`, `realtime_channel`, `status_page`, `alarm`, `machine`, `dashboard`.

Not in code: functions, their schedules and webhooks, secret and key values, API keys, your app's users, data rows, logs.

## Conditions

In policies and anywhere a `condition` or `policy` goes:
`==` `!=` `>` `>=` `<` `<=` `in` `not in` `contains` `starts with` `ends with` `matches`, `x exists`,
`x is empty`, `and`, `or`, `not`, brackets, and `role("staff")`, `owner("owner_id")`, `authenticated`.
There is no arithmetic in a condition: keep the result in a column and compare that.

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
pawabase pull ./app
pawabase plan ./app
pawabase deploy ./app
```

The `pawabase` command is https://github.com/Pawabase/pawabase-cli.
