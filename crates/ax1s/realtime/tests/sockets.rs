//! WebSocket routes on a real port, asked by the client of another library.
#![cfg(feature = "http")]

use ax1s_http::{Axis, Error, HeaderMap, OrError, Sse, get, options};
use ax1s_realtime::{Action, Ask, Live, Result, Socket, everyone, ws};
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use std::{net::SocketAddr, time::Duration};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::oneshot,
    task::JoinHandle,
    time::timeout,
};
use tokio_tungstenite::{
    MaybeTlsStream, WebSocketStream, connect_async,
    tungstenite::{self, Message, client::IntoClientRequest, protocol::CloseFrame},
};

type Client = WebSocketStream<MaybeTlsStream<TcpStream>>;

#[ws("/echo", max_message = "100kb", origins = ["https://friend.example"])]
async fn echo(mut socket: Socket) {
    while let Some(frame) = socket.next().await {
        socket.send(frame).await.unwrap();
    }
}

/// Reads its arguments like any other route, and refuses before a socket is open.
#[ws("/rooms/{room}")]
async fn room(
    room: String,
    name: Option<String>,
    headers: HeaderMap,
    mut socket: Socket,
    live: Live,
) -> Result {
    let name = name.or_unauthorized("Say who you are.")?;
    drop(headers);
    socket.subscribe(&live, &room).await?;
    socket.watch(&live, &room).await?;
    socket.enter(&live, &room, &name, &()).await?;
    while let Some(text) = socket.read::<String>().await? {
        if text == "bye" {
            break;
        }
        live.publish(&room, &json!({ "name": name, "text": text })).await?;
    }
    Ok(())
}

#[ws("/numbers/{n}")]
async fn numbers(n: u8, mut socket: Socket) -> Result {
    socket.json(&n).await?;
    Err(Error::conflict("Enough."))
}

#[ws("/live")]
async fn live(mut socket: Socket, live: Live, user: Option<String>) -> Result {
    if let Some(user) = user {
        socket.introduce(&user, &json!({ "name": user }))?;
    }
    socket
        .serve(&live, async |ask: Ask| {
            ask.topic != "secret" && (ask.action != Action::Publish || ask.member.is_some())
        })
        .await
}

#[ws("/open")]
async fn open(mut socket: Socket, live: Live) -> Result {
    socket.serve(&live, everyone).await
}

#[get("/events")]
async fn events(live: Live) -> Result<Sse> {
    Ok(Sse::new(live.subscribe(["news"]).await?))
}

struct App {
    at: SocketAddr,
    live: Live,
    stop: oneshot::Sender<()>,
    server: JoinHandle<Result>,
}

async fn app() -> App {
    let shared = Live::memory();
    let app = Axis::new(options! {
        routes: [echo, room, numbers, live, open, events],
        share: [shared.clone()],
    });
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let at = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel::<()>();
    let server = tokio::spawn(app.serve_until(listener, async { drop(stopped.await) }));
    App { at, live: shared, stop, server }
}

impl App {
    async fn open(&self, path: &str) -> Client {
        self.ask(path, None).await.unwrap()
    }

    async fn ask(&self, path: &str, origin: Option<&str>) -> Result<Client, tungstenite::Error> {
        let mut req = format!("ws://{}{path}", self.at).into_client_request()?;
        if let Some(origin) = origin {
            req.headers_mut().insert("origin", origin.parse().unwrap());
        }
        connect_async(req).await.map(|(client, _)| client)
    }
}

async fn next(client: &mut Client) -> Message {
    loop {
        match timeout(Duration::from_secs(2), client.next()).await.unwrap().unwrap().unwrap() {
            Message::Ping(_) | Message::Pong(_) => {}
            message => return message,
        }
    }
}

async fn json(client: &mut Client) -> Value {
    serde_json::from_str(next(client).await.to_text().unwrap()).unwrap()
}

async fn say(client: &mut Client, says: Value) {
    client.send(Message::text(says.to_string())).await.unwrap();
}

async fn closed(client: &mut Client) -> (u16, String) {
    match next(client).await {
        Message::Close(Some(CloseFrame { code, reason })) => (code.into(), reason.to_string()),
        other => panic!("{other:?}"),
    }
}

fn status(result: Result<Client, tungstenite::Error>) -> u16 {
    match result {
        Err(tungstenite::Error::Http(answer)) => answer.status().as_u16(),
        Err(other) => panic!("{other}"),
        Ok(_) => 101,
    }
}

#[tokio::test]
async fn text_and_bytes_of_every_size_come_back() {
    let app = app().await;
    let mut client = app.open("/echo").await;
    for size in [0, 5, 125, 126, 70_000] {
        for message in [Message::text("ü".repeat(size / 2)), Message::binary(vec![7; size])] {
            client.send(message.clone()).await.unwrap();
            assert_eq!(next(&mut client).await, message);
        }
    }
    // Many at once, before any answer is read.
    for n in 0..500 {
        client.feed(Message::text(n.to_string())).await.unwrap();
    }
    client.flush().await.unwrap();
    for n in 0..500 {
        assert_eq!(next(&mut client).await.to_text().unwrap(), n.to_string());
    }
    client.send(Message::binary(vec![0; 101 << 10])).await.unwrap();
    assert_eq!(closed(&mut client).await.0, 1009);
}

#[tokio::test]
async fn a_socket_is_refused_with_a_status() {
    let app = app().await;
    let own = format!("http://{}", app.at);
    assert_eq!(status(app.ask("/echo", Some(&own)).await), 101);
    assert_eq!(status(app.ask("/echo", Some("https://friend.example")).await), 101);
    // A page of another site would bring its visitor's cookies.
    assert_eq!(status(app.ask("/echo", Some("https://evil.example")).await), 403);
    assert_eq!(status(app.ask("/numbers/x", None).await), 400);
    assert_eq!(status(app.ask("/nowhere", None).await), 404);
}

#[tokio::test]
async fn a_route_ends_with_a_reason() {
    let app = app().await;
    let mut client = app.open("/numbers/7").await;
    assert_eq!(json(&mut client).await, 7);
    assert_eq!(closed(&mut client).await, (1008, "Enough.".into()));
    let mut client = app.open("/rooms/a?name=ada").await;
    assert_eq!(json(&mut client).await["joined"]["id"], "ada");
    say(&mut client, json!({ "not": "text" })).await;
    let (code, reason) = closed(&mut client).await;
    assert!(code == 1008 && reason.contains("JSON"), "{code} {reason}");
}

#[tokio::test]
async fn people_in_a_room_hear_each_other() {
    let app = app().await;
    let (mut ada, mut bob) =
        (app.open("/rooms/a?name=ada").await, app.open("/rooms/b?name=bob").await);
    assert_eq!(json(&mut ada).await["joined"]["id"], "ada");
    assert_eq!(json(&mut bob).await["joined"]["id"], "bob");
    let mut eve = app.open("/rooms/a?name=eve").await;
    assert_eq!(json(&mut ada).await["joined"]["id"], "eve");
    assert_eq!(json(&mut eve).await["joined"]["id"], "eve");
    say(&mut eve, json!("Hello")).await;
    // Exactly what was published.
    assert_eq!(json(&mut ada).await, json!({ "name": "eve", "text": "Hello" }));
    assert_eq!(json(&mut eve).await, json!({ "name": "eve", "text": "Hello" }));
    say(&mut eve, json!("bye")).await;
    assert_eq!(closed(&mut eve).await.0, 1000);
    say(&mut bob, json!("alone")).await;
    assert_eq!(json(&mut bob).await["text"], "alone");
}

#[tokio::test]
async fn a_page_chooses_its_topics() {
    let app = app().await;
    let mut ada = app.open("/live?user=ada").await;
    let mut guest = app.open("/live").await;
    say(&mut guest, json!({ "subscribe": "news" })).await;
    let answer = json(&mut guest).await;
    assert_eq!((&answer["topic"], &answer["subscribed"]), (&json!("news"), &json!(true)));
    say(&mut ada, json!({ "publish": "news", "data": [1], "name": "added", "ref": 5 })).await;
    assert_eq!(json(&mut ada).await, json!({ "topic": "news", "done": true, "ref": 5 }));
    let news = json(&mut guest).await;
    assert_eq!(
        (&news["data"], &news["name"], &news["from"]),
        (&json!([1]), &json!("added"), &json!("ada"))
    );

    say(&mut guest, json!({ "publish": "news", "data": 1 })).await;
    assert_eq!(json(&mut guest).await["error"], "forbidden");
    say(&mut guest, json!({ "subscribe": "secret" })).await;
    assert_eq!(json(&mut guest).await["error"], "forbidden");
    say(&mut guest, json!({})).await;
    assert_eq!(json(&mut guest).await["error"], "invalid");

    // Gone, and back with the last id.
    drop(guest);
    app.live.publish("news", &2).await.unwrap();
    let mut guest = app.open("/live").await;
    say(&mut guest, json!({ "subscribe": "news", "after": news["id"] })).await;
    assert_eq!(json(&mut guest).await["subscribed"], true);
    assert_eq!(json(&mut guest).await["data"], 2);
    say(&mut guest, json!({ "unsubscribe": "news" })).await;
    say(&mut guest, json!({ "subscribe": "news", "after": "nonsense" })).await;
    assert_eq!(json(&mut guest).await["subscribed"], true);
    assert_eq!(json(&mut guest).await["missed"], true);

    say(&mut ada, json!({ "subscribe": "room", "members": true })).await;
    let answer = json(&mut ada).await;
    assert_eq!(answer["members"], json!([{ "id": "ada", "info": { "name": "ada" } }]));
}

#[tokio::test]
async fn someone_who_floods_is_told_to_stop() {
    let app = app().await;
    let mut client = app.open("/open").await;
    for _ in 0..300 {
        client.feed(Message::text(r#"{"publish":"x","data":1,"ref":1}"#)).await.unwrap();
    }
    client.flush().await.unwrap();
    let mut refused = 0;
    for _ in 0..300 {
        refused += usize::from(json(&mut client).await["error"] == "too_many");
    }
    assert!((50..=100).contains(&refused), "{refused}");
}

#[tokio::test]
async fn one_who_reads_nothing_does_not_hold_up_the_others() {
    let app = app().await;
    let mut slow = app.open("/rooms/big?name=slow").await;
    let mut fast = app.open("/rooms/big?name=fast").await;
    assert_eq!(json(&mut fast).await["joined"]["id"], "fast");
    let text = "x".repeat(50_000);
    for n in 0..600 {
        app.live.publish("big", &(n, &text)).await.unwrap();
        assert_eq!(json(&mut fast).await[0], n);
    }
    // 30 MB later the slow one is let go, and may connect again.
    loop {
        if let Message::Close(Some(frame)) = next(&mut slow).await {
            assert_eq!(u16::from(frame.code), 1013);
            break;
        }
    }
}

#[tokio::test]
async fn sockets_and_events_end_when_the_app_stops() {
    let app = app().await;
    let mut client = app.open("/echo").await;
    client.send(Message::text("x")).await.unwrap();
    next(&mut client).await;
    app.stop.send(()).unwrap();
    assert_eq!(closed(&mut client).await.0, 1001);
    timeout(Duration::from_secs(1), app.server).await.unwrap().unwrap().unwrap();
}

#[tokio::test]
async fn someone_who_takes_nothing_is_still_heard() {
    use ax1s_http::{Axis, get, options};
    use ax1s_realtime::Opening;
    use futures_util::{SinkExt, StreamExt, stream};
    use tokio_tungstenite::{connect_async, tungstenite::Message};

    let (tell, mut told) = tokio::sync::mpsc::unbounded_channel();
    let app = Axis::new(options! {
        routes: [get("/flood", move |opening: Opening| {
            let tell = tell.clone();
            async move {
                opening.silence("1s").start(async move |mut socket| {
                    // More than the network holds between the two.
                    socket.send_all(stream::iter(vec!["x".repeat(60_000); 400]));
                    while let Some(frame) = socket.next().await {
                        let _ = tell.send(frame.text().unwrap_or_default().to_owned());
                    }
                    Ok(())
                })
            }
        })],
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(app.serve(listener));
    let (mut line, _) = connect_async(format!("ws://{address}/flood")).await.unwrap();
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    line.send(Message::text("still here")).await.unwrap();
    assert_eq!(told.recv().await.unwrap(), "still here");

    let (mut got, mut end) = (0, None);
    while let Some(Ok(message)) = line.next().await {
        match message {
            Message::Text(text) => got += text.len(),
            Message::Close(why) => end = why,
            _ => {}
        }
        if got == 400 * 60_000 {
            // It answers no ping any more, because nobody reads.
            tokio::time::sleep(std::time::Duration::from_millis(1600)).await;
            got += 1;
        }
    }
    assert_eq!(got, 400 * 60_000 + 1);
    assert_eq!(end.map(|why| u16::from(why.code)), Some(1001));
}
