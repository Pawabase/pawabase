//! How long things take: `cargo run --release -p ax1s-storage --example speed`

use ax1s_storage::{Data, Error, Local, Result, S3, Storage};
use bytes::Bytes;
use futures_util::{StreamExt, TryStreamExt, stream};
use hyper_util::{
    rt::{TokioExecutor, TokioIo},
    server::conn::auto::Builder,
};
use s3s::{auth::SimpleAuth, service::S3ServiceBuilder};
use s3s_fs::FileSystem;
use std::{future::IntoFuture, time::Instant};
use tokio::net::TcpListener;

/// Many small ones, 16 at once.
async fn small<T, L: Future<Output = Result<T>>>(
    what: &str,
    count: u32,
    work: impl Fn(u32) -> L,
) -> Result<()> {
    let start = Instant::now();
    let all = stream::iter(0..count).map(work).buffer_unordered(16);
    all.try_for_each(async |_| Ok(())).await?;
    println!("  {what:<34}{:>9.0} a second", f64::from(count) / start.elapsed().as_secs_f64());
    Ok(())
}

async fn large<T>(what: &str, bytes: u64, work: impl Future<Output = Result<T>>) -> Result<T> {
    let start = Instant::now();
    let done = work.await?;
    let speed = bytes as f64 / start.elapsed().as_secs_f64() / 1e6;
    println!("  {what:<34}{speed:>9.0} MB a second");
    Ok(done)
}

async fn measure(name: &str, files: &Storage, count: u32) -> Result<()> {
    println!("{name}");
    let bytes = Bytes::from(vec![7; 10_000]);
    small("write 10 KB", count, |i| {
        files.put(format!("{}/{i}", i % 50), bytes.clone()).into_future()
    })
    .await?;
    small("read 10 KB", count, |i| files.get(format!("{}/{i}", i % 50)).into_future()).await?;
    small("info", count, |i| files.info(format!("{}/{i}", i % 50))).await?;
    small("a page of 1000", 20, |_| files.list("").into_future()).await?;

    let (piece, pieces) = (Bytes::from(vec![7; 1 << 20]), 256);
    let size = pieces << 20;
    let data = Data::stream(stream::iter((0..pieces).map(move |_| Ok::<_, Error>(piece.clone()))));
    large("write 256 MB, in parts", size, files.put("large", data).into_future()).await?;
    large("read them", size, async {
        let mut file = files.open("large").await?;
        while let Some(piece) = file.next().await {
            std::hint::black_box(piece?);
        }
        Ok(())
    })
    .await?;
    files.remove("large").await
}

/// The S3 server that we test with, on this computer.
async fn server(folder: &std::path::Path) -> Result<Storage> {
    std::fs::create_dir_all(folder.join("files"))?;
    let fs = FileSystem::new(folder).map_err(|error| Error::internal(format!("{error:?}")))?;
    let mut service = S3ServiceBuilder::new(fs);
    service.set_auth(SimpleAuth::from_single("id", "secret"));
    let service = service.build();
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let address = format!("http://{}", listener.local_addr()?);
    tokio::spawn(async move {
        while let Ok((socket, _)) = listener.accept().await {
            let service = service.clone();
            tokio::spawn(async move {
                let builder = Builder::new(TokioExecutor::new());
                let _ = builder.serve_connection(TokioIo::new(socket), service).await;
            });
        }
    });
    Storage::s3(S3::at(address, "files").key("id", "secret"))
}

#[tokio::main]
async fn main() -> Result<()> {
    let folder = std::env::temp_dir().join(format!("ax1s-speed-{}", ax1s_core::Id::new()));
    measure("In memory", &Storage::memory(), 50_000).await?;
    let quick = Storage::local(Local::new(folder.join("quick")).quick())?;
    measure("In a folder, quick", &quick, 5_000).await?;
    measure("In a folder", &Storage::local(folder.join("sure"))?, 1_000).await?;
    measure("S3, the test server on this computer", &server(&folder.join("s3")).await?, 2_000)
        .await?;

    let s3 = Storage::s3(S3::aws("files", "eu-west-1").key("id", "secret"))?;
    println!("Signing");
    small("a link", 50_000, |_| s3.link("photos/cat.jpg", "1h").into_future()).await?;
    Ok(std::fs::remove_dir_all(folder)?)
}
