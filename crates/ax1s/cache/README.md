# ax1s-cache

A cache in memory, Redis or a database, that loads each missing value once.

```sh
cargo add ax1s-cache                      # in memory
cargo add ax1s-cache --features redis     # and Redis (`tls` for rediss://…)
cargo add ax1s-cache --features postgres  # and a database: postgres, mysql or sqlite
```

```rust
use ax1s_cache::Cache;

let cache = Cache::memory(10_000).ttl("5m");

cache.set("user:42", &user).await?;
let user: Option<User> = cache.get("user:42").await?;
cache.remove("user:42").await?;
```

Values are anything `serde` can write as JSON.

## Load what is missing

```rust
let user = cache
    .get_or("user:42", async || db.one(sql!("select * from users where id = 42")).await)
    .await?;
```

A hundred that ask at once load it one time. Servers that share a store also wait for each other, for
up to ten seconds.

- An error is not kept. Whoever waited gets a copy of it, and the next one to ask loads again.
- If the one that loads is dropped, another takes over.
- If the key is set or removed during the load, what was loaded is not kept.
- If the store fails, the value is loaded anyway and a warning is logged. A store that cannot be
  reached is then left alone for a second.

## Where it keeps things

```rust
Cache::memory(10_000);                      // this many entries, in this process
Cache::memory_up_to("64mb");                // or about this much memory
Cache::redis("redis://localhost").await?;   // under the prefix `cache:`
Cache::db(&db).await?;                      // an ax1s_db::Db; makes its own two tables
Cache::custom(MyStore);                     // anything that implements `Store`
```

Everything else is the same for all of them. A small memory in front saves most of the trips:

```rust
let cache = Cache::redis(url).await?.near(1_000, "5s").ttl("5m");
```

What another server changes is then seen after at most five seconds.

## Options

```rust
let cache = cache
    .ttl("5m")                              // how long values stay
    .prefix("app:")                         // in front of every key and tag
    .stale("1m");                           // see below

let codes = cache.clone().prefix("app:codes:").ttl("30s");   // the same cache, other options
```

`stale` lets `get_or` use a value a little longer: one caller loads the new one while the others go on
with the old one, and if loading fails, the old one is used. `get` never gives an old value.

## More

```rust
cache.set_for("code:42", code, "30s").await?;            // a time of its own
cache.add("mail:42", true, "1d").await?;                 // true for the first one only
cache.increment("tries:42", 1, "1m").await?;             // counts per minute
cache.contains("user:42").await?;

cache.set_many([("a", 1), ("b", 2)]).await?;             // one trip
cache.get_many::<i32>(["a", "b"]).await?;                // [Some(1), Some(2)]
cache.remove_many(["a", "b"]).await?;

cache.tag("user:42").set("posts:42", &posts).await?;     // mark it
cache.remove_tag("user:42").await?;                      // remove everything with this mark

cache.clear().await?;                                    // only what is under its prefix
cache.stats();                                           // hits, misses, loads, failures, size
```

## The quickest: `Memory`

One type of value, in this process, with no JSON and no `await`:

```rust
use ax1s_cache::Memory;

let users: Memory<u64, Arc<User>> = Memory::new(10_000).ttl("5m");

users.set(42u64, user);
users.get(&42);                             // Option<Arc<User>>
users.get_or(&42, async || load_user(42).await).await?;

let pages = Memory::<String, String>::new(100_000)
    .max_weight("64mb", |url, page| url.len() + page.len());
```

Reads happen side by side. When it is full, it lets go of what was not used lately. Measure it on your
own computer:

```sh
cargo run --release -p ax1s-cache --all-features --example speed
```

## Good to know

- A key can be at most 500 bytes, with its prefix.
- Without `ttl`, values stay until they are removed. In Redis and databases that means for ever.
- When another server removes a key while this one loads it, the old value may still be kept until its
  time is over. So always give a `ttl`.
- The server's own clock decides when something is over in a database, and for `stale`. Keep clocks in time.
- `increment` works on whole numbers, also those written with `set`. `stale` does nothing for them.
- `remove_tag` may also remove a key that was kept with the tag once and later without it.
- `clear` looks at every key in the store, so it is slow in a large one.
- For a Redis Cluster, write `redis-cluster://one:7000,two:7000`. All keys are on one of its servers, so that tags work.
- In Postgres the tables are `unlogged`: quick, but empty after a crash and not on replicas.
- A loader must not ask for its own key. It would wait for itself.
