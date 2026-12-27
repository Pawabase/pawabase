//! Many at once, and over HTTP.

use ax1s_core::Result;
use ax1s_image::{Change, Color, Image, Images, Limits};
use std::{
    sync::{
        Arc,
        atomic::{AtomicU32, Ordering},
    },
    time::Duration,
};
use tokio::{task::JoinSet, time::sleep};

fn file() -> Vec<u8> {
    Image::blank(300, 200, Color(255, 136, 0, 255)).png().unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn made_once_for_all() -> Result<()> {
    let images = Images::new();
    let loads = Arc::new(AtomicU32::new(0));
    let mut all = JoinSet::new();
    for _ in 0..50 {
        let (images, loads) = (images.clone(), loads.clone());
        all.spawn(async move {
            let load = async || {
                loads.fetch_add(1, Ordering::Relaxed);
                sleep(Duration::from_millis(30)).await;
                Ok(file())
            };
            images.get("a", &"w=30&f=webp".parse()?, load).await
        });
    }
    let etags: Vec<_> = all.join_all().await.into_iter().map(|made| made.unwrap().etag).collect();
    assert!(etags.iter().all(|etag| *etag == etags[0]));
    let change = "f=webp&w=30".parse()?;
    let again = images.get("a", &change, async || -> Result<Vec<u8>> { panic!("it is kept") });
    assert_eq!(again.await?.width, 30);
    assert_eq!(loads.load(Ordering::Relaxed), 1);

    // The first gives up, or fails: the next makes it.
    let whole = Change::default();
    let slow = images.get("b", &whole, async || {
        sleep(Duration::from_secs(60)).await;
        Ok(file())
    });
    assert!(tokio::time::timeout(Duration::from_millis(20), slow).await.is_err());
    let fails = images.get("b", &Change::default(), async || Ok(b"no picture".to_vec())).await;
    assert_eq!(fails.unwrap_err().code_str(), "unreadable_picture");
    let made = images.get("b", &Change::default(), async || Ok(file())).await?;
    assert_eq!((made.width, made.height), (300, 200));
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn within_limits() -> Result<()> {
    let images = Images::new().sizes([30, 60]).keep(0).memory("1mb").wait("5s");
    let get = async |query: &str| images.get("a", &query.parse()?, async || Ok(file())).await;
    assert_eq!(get("w=31").await.unwrap_err().code_str(), "size_not_made");
    // It needs more than there is, so it has all of it, one after the other.
    let (a, b) = tokio::join!(get("w=30"), get("w=60&dpr=2"));
    assert_eq!((a?.width, b?.width), (30, 120));
    let small = Images::new().limits(Limits::default().pixels(100));
    assert_eq!(small.make(file(), &Change::default()).await.unwrap_err().status(), 413);
    Ok(())
}

#[cfg(feature = "http")]
#[tokio::test(flavor = "multi_thread")]
async fn over_http() -> Result<()> {
    use ax1s_http::{Axis, get, options};
    use ax1s_image::Made;

    #[get("/photos/{name}")]
    async fn photo(name: String, change: Change, images: Images) -> Result<Made> {
        images.get(&name, &change, async || Ok(file())).await.map(|made| made.cache("365d"))
    }

    let app = Axis::new(options! { routes: [photo], share: [Images::new()] }).test();
    let ask =
        |query: &str, accept: &str| app.get(&format!("/photos/a?{query}")).header("accept", accept);
    let reply = ask("w=60&h=60&fit=cover&f=auto", "image/webp,*/*").await;
    assert_eq!(reply.header("content-type"), Some("image/webp"));
    assert_eq!(reply.header("cache-control"), Some("public, max-age=31536000"));
    assert_eq!(reply.header("vary"), Some("accept"));
    assert_eq!(Image::open(reply.bytes())?.size(), (60, 60));
    let etag = reply.header("etag").unwrap();
    let same = ask("w=60&h=60&fit=cover&f=auto", "image/webp,*/*").header("if-none-match", etag);
    let same = same.await;
    assert_eq!((same.status().as_u16(), same.bytes().len()), (304, 0));

    let old = ask("w=60&h=60&fit=cover&f=auto", "*/*").await;
    assert_eq!(old.header("content-type"), Some("image/png"));
    assert_eq!(ask("w=60", "*/*").await.header("vary"), None);
    assert_eq!(ask("w=6000", "*/*").await.status(), 400);
    Ok(())
}
