# ax1s-realtime

WebSockets as routes. And when you want them on top: topics, history, and who is there, on one server or on many.

```sh
cargo add ax1s-http ax1s-realtime
```

```rust
use ax1s_http::{Axis, options};
use ax1s_realtime::{Result, Socket, ws};

#[ws("/echo")]
async fn echo(mut socket: Socket) -> Result {
    while let Some(frame) = socket.next().await {
        socket.send(frame).await?;
    }
    Ok(())
}

let app = Axis::new(options! { routes: [echo] });
```

## A socket is a route

Everything a route with `#[get]` can have as an argument, this one can too: a part of the path, something after the `?`, a header, a database, the person who is signed in. It is read before the socket opens, so what is wrong is a normal answer such as `401`.

```rust
use ax1s_http::{Error, OrError};
use ax1s_realtime::{Result, Socket, ws};
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "lowercase")]
enum Says { Move { x: i32, y: i32 }, Stop }

#[derive(Serialize)]
struct Position { x: i32, y: i32 }

#[ws("/robots/{id}", max_message = "10kb")]
async fn robot(id: u32, key: Option<String>, mut socket: Socket) -> Result {
    key.or_unauthorized("Send your key.")?;

    while let Some(says) = socket.read::<Says>().await? {
        match says {
            Says::Move { x, y } => socket.json(&Position { x, y }).await?,
            Says::Stop => break,
        }
    }
    Ok(())
}
```

| | |
| --- | --- |
| `socket.next()` | the next text or bytes, `None` when it is over |
| `socket.read::<T>()` | the next one as JSON |
| `socket.send("text")`, `socket.json(&value)` | sends |
| `socket.close(4000, "reason")` | closes; so does returning, and an error says why |

Pings, pieces, limits, people who vanish and the end of the app are taken care of. Pages of other sites cannot connect, unless you name them: `#[ws("/live", origins = ["https://app.example.com"])]`.

## Topics

Share a `Live`, and a socket can subscribe. What is published goes out by itself while you wait for the next frame:

```rust
use ax1s_http::{Axis, options};
use ax1s_realtime::{Live, Result, Socket, ws};

#[ws("/chat/{room}")]
async fn chat(room: String, name: String, mut socket: Socket, live: Live) -> Result {
    socket.subscribe(&live, &room).await?;

    while let Some(text) = socket.read::<String>().await? {
        live.publish(&room, &(&name, text)).await?;
    }
    Ok(())
}

let app = Axis::new(options! { routes: [chat], share: [Live::memory()] });
```

Publish from anywhere: a route, a job, a timer.

| | |
| --- | --- |
| `live.publish("orders:42", &order).await?` | to everyone who subscribed; `.name("paid")` and `.from("ada")` say more |
| `socket.subscribe(&live, topic)`, `socket.unsubscribe(topic)` | as many as you like |
| `socket.resume(&live, topic, last)` | from after a message on; `false` if some are not kept any more |
| `socket.enter(&live, topic, id, &info)` | others see that someone is there |
| `socket.watch(&live, topic)` | who comes and goes |
| `live.members(topic)`, `live.recent(topic)`, `live.listeners(topic)` | who is there, what was said, how many listen here |
| `live.subscribe([topic])` | without a socket: `.next().await` gives each update |

A topic keeps its last 256 messages for two minutes, for those who are slow or come back. `Live::memory().history(1000, "10m")` keeps more. Someone slower than that is let go, so nobody holds up the others.

For a page that only listens, the same topics are an event stream: `Sse::new(live.subscribe(["prices"]).await?)`.

## Many servers

```rust,ignore
let live = Live::redis("redis://localhost").await?;          // feature `redis`; `rediss://` needs `tls`
let live = Live::redis("redis-cluster://one,two").await?;
```

Nothing else changes. Everyone gets the same messages in the same order, whichever server they are on. When the connection to Redis breaks, what was missed is fetched. When a server dies, its members are gone from every topic within half a minute.

## Let the page choose

`serve` lets a page subscribe and publish itself, over one socket. You say what is allowed:

```rust
use ax1s_http::get;
use ax1s_realtime::{Action, Ask, CLIENT, Live, Result, Socket, ws};

#[ws("/live")]
async fn live(user: String, mut socket: Socket, live: Live) -> Result {
    socket.introduce(&user, &user)?;
    socket.serve(&live, async |ask: Ask| ask.topic.starts_with("room:")).await
}

let client = get("/realtime.js", async || ([("content-type", "text/javascript")], CLIENT));
```

```js
import { Realtime } from "/realtime.js"

const live = new Realtime("/live?user=ada")
const room = live.subscribe("room:1", (data, { from }) => show(from, data), {
  onMembers: (members) => showWho(members),
  onMissed: () => location.reload(),
})
await room.publish({ text: "Hello" })
```

The client has no dependencies. It connects again by itself and gets what it missed.

## How it is fast

A message is written as JSON once. Nobody gets a copy in a queue of their own: a listener only remembers how far in the topic it is, so publishing sets one flag for each, and ten messages wake it once. `cargo run --release -p ax1s-realtime --example speed` measures it.

`cargo run -p ax1s-realtime --example chat` is a chat to look at.

## Good to know

- Do long work in a task of its own. Topics and pings wait while your route does not wait for the next frame.
- At the end of a break the same message can come twice, if you `resume` from an older id than you have. Its `id` tells.
- Topics carry JSON. Bytes go over a socket with `send`.
- Not here yet: compression of frames, and WebSockets over HTTP/2.
