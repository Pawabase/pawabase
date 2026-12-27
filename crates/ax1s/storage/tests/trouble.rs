//! What S3 does on a bad day.

mod common;

use ax1s_storage::*;
use common::{Trouble::*, line, noise, s3, server};
use std::{
    sync::{
        Arc,
        atomic::{AtomicU32, Ordering},
    },
    time::{Duration, SystemTime},
};

const BROKEN: &str =
    "HTTP/1.1 500 Internal Server Error\r\nconnection: close\r\ncontent-length: 0\r\n\r\n";
const BUSY: &str = "HTTP/1.1 503 Slow Down\r\nconnection: close\r\ncontent-length: 0\r\n\r\n";
const EXPIRED: &str = "HTTP/1.1 400 Bad Request\r\nconnection: close\r\ncontent-length: 81\r\n\r\n\
    <Error><Code>ExpiredToken</Code><Message>The token has expired.</Message></Error> ";
/// Long work says 200 first, and fails after that.
const LATE: &str = "HTTP/1.1 200 OK\r\nconnection: close\r\ncontent-length: 81\r\n\r\n\
    <Error><Code>InternalError</Code><Message>We have a problem....</Message></Error>";

#[tokio::test(flavor = "multi_thread")]
async fn tries_again() -> Result<()> {
    let server = server().await;
    for troubles in [vec![Says(BROKEN), Says(BUSY)], vec![LosesAnswer, LosesAnswer, Says(BROKEN)]] {
        let (address, count) = line(server.address, troubles.clone()).await;
        let files = Storage::s3(s3(address))?;
        files.put("a", "1").await?;
        assert_eq!(*count.lock() as usize, troubles.len() + 1);
        assert_eq!(files.get("a").await?, "1");
    }
    // Not for ever.
    let (address, count) = line(server.address, vec![Says(BROKEN); 9]).await;
    let error = Storage::s3(s3(address).tries(3))?.get("a").await.unwrap_err();
    assert_eq!((error.status(), *count.lock()), (503, 3));
    // Not when there is no sense in it.
    let (address, count) = line(server.address, vec![]).await;
    let files = Storage::s3(s3(address))?;
    assert_eq!(files.get("nothing").await.unwrap_err().status(), 404);
    assert_eq!(*count.lock(), 1);
    // It is slow, and then it is not there at all.
    let (address, _) = line(server.address, vec![Silent; 9]).await;
    let files = Storage::s3(s3(address).tries(2).timeout("100ms"))?;
    assert_eq!(files.get("a").await.unwrap_err().status(), 504);
    let files = Storage::s3(s3("127.0.0.1:1".parse()?).tries(2))?;
    assert_eq!(files.get("a").await.unwrap_err().status(), 503);
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn knows_its_own_file_again() -> Result<()> {
    let server = server().await;
    // It was written, the answer got lost, and now it "exists": that was us.
    let (address, count) = line(server.address, vec![LosesAnswer]).await;
    let files = Storage::s3(s3(address))?;
    files.put("new", "mine").only_new().await?;
    assert_eq!(*count.lock(), 2);
    // And this was not.
    let (address, _) = line(server.address, vec![Says(BROKEN)]).await;
    let files = Storage::s3(s3(address))?;
    assert_eq!(files.put("new", "other").only_new().await.unwrap_err().code_str(), "exists");
    assert_eq!(files.get("new").await?, "mine");
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn goes_on_where_it_stopped() -> Result<()> {
    let server = server().await;
    let bytes = noise(3 << 20);
    Storage::s3(s3(server.address))?.put("film", bytes.clone()).await?;
    let troubles = vec![CutsAt(700_000), Says(BROKEN), CutsAt(1_000_000)];
    let (address, count) = line(server.address, troubles).await;
    let files = Storage::s3(s3(address))?;
    assert!(files.get("film").await? == bytes);
    assert_eq!(*count.lock(), 4);
    let (address, _) = line(server.address, vec![CutsAt(700_000)]).await;
    let files = Storage::s3(s3(address))?;
    assert!(files.get("film").range(1000..2_000_000).await? == bytes[1000..2_000_000]);

    // The file changed in between: no mixture of two.
    let (address, _) = line(server.address, vec![CutsAt(300_000)]).await;
    let mut film = Storage::s3(s3(address))?.open("film").await?;
    film.next().await.unwrap()?;
    Storage::s3(s3(server.address))?.put("film", noise(4 << 20)).await?;
    let mut last = Ok(());
    while let Some(piece) = film.next().await {
        last = piece.map(|_| ());
    }
    assert_eq!(last.unwrap_err().code_str(), "changed");
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn parts_with_troubles() -> Result<()> {
    let server = server().await;
    let bytes = noise(18 << 20);
    // The start is not repeated when nobody knows what became of it.
    let (address, count) = line(server.address, vec![LosesAnswer]).await;
    let mut file = Storage::s3(s3(address))?.write("a");
    assert!(file.push(bytes.clone()).await.is_err());
    assert_eq!(*count.lock(), 1);
    assert!(file.push("more").await.is_err() && file.finish().await.is_err());
    // Parts are.
    let (address, _) =
        line(server.address, vec![Says(BUSY), Fine, Says(BROKEN), Says(BROKEN)]).await;
    let files = Storage::s3(s3(address))?;
    files
        .put("a", Data::stream(futures_util::stream::iter([Ok::<_, Error>(bytes.clone())])))
        .await?;
    assert!(files.get("a").await? == bytes);
    // A copy that says yes first, and no after that.
    let (address, count) = line(server.address, vec![Says(LATE)]).await;
    let files = Storage::s3(s3(address))?;
    files.copy("a", "b").await?;
    assert_eq!(*count.lock(), 2);
    assert!(files.get("b").await? == bytes);
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn keys() -> Result<()> {
    let server = server().await;
    let wrong = Storage::s3(s3(server.address).key("id", "wrong"))?;
    let error = wrong.put("a", "1").await.unwrap_err();
    assert_eq!(error.status(), 500, "a wrong key is not the fault of who asks: {error:?}");
    assert!(!format!("{error:?}").contains("wrong"));

    let asked = Arc::new(AtomicU32::new(0));
    let count = asked.clone();
    let keys = move |lasts: u64| {
        let count = count.clone();
        move || {
            count.fetch_add(1, Ordering::Relaxed);
            let ends = SystemTime::now() + Duration::from_secs(lasts);
            async move { Ok(Credentials::new("id", "secret").until(ends)) }
        }
    };
    let files = Storage::s3(s3(server.address).ask(keys(3600)))?;
    futures_util::future::try_join_all((0..9).map(|i| files.put(i.to_string(), "1").into_future()))
        .await?;
    assert_eq!(asked.swap(0, Ordering::Relaxed), 1, "one for all");
    let files = Storage::s3(s3(server.address).ask(keys(200)))?;
    files.put("a", "1").await?;
    files.put("a", "1").await?;
    assert_eq!(asked.swap(0, Ordering::Relaxed), 2, "again when it ends soon");
    let (address, _) = line(server.address, vec![Says(EXPIRED)]).await;
    let files = Storage::s3(s3(address).ask(keys(3600)))?;
    files.put("a", "1").await?;
    assert_eq!(asked.load(Ordering::Relaxed), 2, "again when S3 says so");

    let addresses = ["http://example.com", "nothing", "ftp://localhost"];
    assert!(
        addresses.iter().all(|address| Storage::s3(S3::at(*address, "a").key("", "")).is_err())
    );
    assert!(Storage::s3(S3::aws("a/b", "eu-west-1").key("", "")).is_err());
    Ok(())
}
use std::future::IntoFuture;

#[tokio::test(flavor = "multi_thread")]
async fn what_was_damaged() -> Result<()> {
    let server = server().await;
    let files = Storage::s3(s3(server.address))?;
    files.put("a", "right").await?;
    std::fs::write(server.folder.0.join("files/a"), "wrong")?;
    assert_eq!(files.get("a").await.unwrap_err().code_str(), "damaged");
    assert_eq!(files.get("a").range(0..2).await?, "wr", "a part cannot be known");
    Ok(())
}
