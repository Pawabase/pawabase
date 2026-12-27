//! A chat with everything: `cargo run -p ax1s-realtime --example chat`, then open
//! http://127.0.0.1:3000 in two windows. With `REDIS=redis://…` (and `--features redis`) it can run
//! on many servers.

use ax1s_http::{Axis, Html, get, options};
use ax1s_realtime::{CLIENT, Live, Result, Socket, everyone, ws};

#[ws("/live")]
async fn live(mut socket: Socket, live: Live, name: String) -> Result {
    socket.introduce(&name, &name)?;
    socket.serve(&live, everyone).await
}

const PAGE: &str = r#"<!doctype html><title>Chat</title>
<p id=who></p><ul id=all></ul><form><input autofocus><button>Send</button></form>
<script type=module>
  import { Realtime } from "/realtime.js"
  const live = new Realtime("/live?name=" + encodeURIComponent(prompt("Your name?") || "guest"))
  const room = live.subscribe("room", (text, { from }) => {
    const line = document.createElement("li")
    line.textContent = `${from}: ${text}`
    all.append(line)
  }, { onMembers: (members) => (who.textContent = members.map((m) => m.info).join(", ")) })
  document.forms[0].onsubmit = (event) => {
    event.preventDefault()
    const input = event.target.elements[0]
    room.publish(input.value)
    input.value = ""
  }
</script>"#;

async fn shared() -> Result<Live> {
    #[cfg(feature = "redis")]
    if let Ok(url) = std::env::var("REDIS") {
        return Live::redis(&url).await;
    }
    Ok(Live::memory())
}

#[tokio::main]
async fn main() -> Result {
    let address = std::env::var("ADDRESS").unwrap_or_else(|_| "127.0.0.1:3000".into());
    let script = async || ([("content-type", "text/javascript")], CLIENT);
    Axis::new(options! {
        routes: [live, get("/", async || Html(PAGE)), get("/realtime.js", script)],
        share: [shared().await?],
    })
    .listen(address)
    .await
}
