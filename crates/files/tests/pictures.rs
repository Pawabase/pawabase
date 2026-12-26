//! Pictures in other sizes: right, bounded, made once, and gone with the picture they were made of.
mod common;
use common::*;
use image::{DynamicImage, GenericImageView, ImageFormat, Rgba, RgbaImage};
use serde_json::{Value, json};
use std::io::Cursor;

fn drawn(w: u32, h: u32, format: ImageFormat) -> Vec<u8> {
    // red on the left, blue on the right
    let picture = DynamicImage::ImageRgba8(RgbaImage::from_fn(w, h, |x, _| {
        if x < w / 2 {
            Rgba([255, 0, 0, 255])
        } else {
            Rgba([0, 0, 255, 255])
        }
    }));
    let mut out = Cursor::new(vec![]);
    if format == ImageFormat::Jpeg {
        picture.to_rgb8().write_to(&mut out, format)
    } else {
        picture.write_to(&mut out, format)
    }
    .unwrap();
    out.into_inner()
}
#[tokio::test(flavor = "multi_thread")]
async fn other_sizes() {
    let s = server("files_pictures").await;
    s.bucket(json!({"name": "media", "public": true})).await;
    s.homes().await;
    let original = drawn(400, 200, ImageFormat::Png);
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/a.png",
            "image/png",
            original.clone()
        )
        .await
        .status,
        201
    );
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/a.jpg",
            "image/jpeg",
            drawn(400, 200, ImageFormat::Jpeg)
        )
        .await
        .status,
        201
    );
    let who = s.stranger();
    for (query, size, kind) in [
        ("width=100", (100, 50), "image/png"),
        ("w=100&h=100&fit=cover&f=jpg", (100, 100), "image/jpeg"),
        (
            "width=100&height=100&fit=fill&format=webp&quality=60",
            (100, 100),
            "image/webp",
        ),
        ("width=4000", (400, 200), "image/png"),
        ("rotate=90", (200, 400), "image/png"),
    ] {
        let got = who
            .get(&format!("/storage/v1/files/media/a.png?{query}"))
            .await;
        assert_eq!(
            (
                got.status.as_u16(),
                header(&got, "content-type"),
                header(&got, "x-content-type-options")
            ),
            (200, kind, "nosniff"),
            "{query}: {}",
            got.json()
        );
        let made = image::load_from_memory(&got.body).unwrap();
        assert_eq!(made.dimensions(), size, "{query}");
        let left = made.get_pixel(2, 2).0;
        assert!(left[0] > 200 && left[2] < 60, "{query}: {left:?}");
    }
    assert!(
        who.get("/storage/v1/files/media/a.jpg?width=40&format=avif")
            .await
            .body[4..]
            .starts_with(b"ftypavif")
    );
    let auto = async |accept: &str| {
        send(
            &who,
            "GET",
            "/storage/v1/files/media/a.jpg?width=50&format=auto",
            &[("accept", accept)],
            "",
        )
        .await
    };
    let (new, old) = (auto("image/avif,image/webp,*/*").await, auto("*/*").await);
    assert_eq!(
        (header(&new, "content-type"), header(&old, "content-type")),
        ("image/webp", "image/jpeg")
    );
    assert!(new.headers.get_all("vary").iter().any(|v| v == "accept"));
    let again = send(
        &who,
        "GET",
        "/storage/v1/files/media/a.jpg?width=50&format=auto",
        &[("if-none-match", header(&old, "etag"))],
        "",
    )
    .await;
    assert_eq!(again.status, 304);
    for bad in ["width=0", "width=99999", "rotate=45", "format=exe"] {
        assert_eq!(
            who.get(&format!("/storage/v1/files/media/a.png?{bad}"))
                .await
                .status,
            400,
            "{bad}"
        );
    }

    // policies hold for them too
    assert_eq!(
        put(
            &s.person("ada"),
            "/storage/v1/object/homes/ada/a.png",
            "image/png",
            original
        )
        .await
        .status,
        201
    );
    assert_eq!(
        s.person("ada")
            .get("/storage/v1/files/homes/ada/a.png?width=10")
            .await
            .status,
        200
    );
    assert_eq!(
        s.person("bob")
            .get("/storage/v1/files/homes/ada/a.png?width=10")
            .await
            .status,
        404
    );

    // what is no picture, or says it is far larger than its bytes
    assert_eq!(
        put(&s.http, "/storage/v1/object/media/n.txt", "text/plain", "x")
            .await
            .status,
        201
    );
    assert_eq!(
        who.get("/storage/v1/files/media/n.txt?width=10")
            .await
            .status,
        415
    );
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/broken.png",
            "image/png",
            PNG
        )
        .await
        .status,
        201
    );
    assert_eq!(
        who.get("/storage/v1/files/media/broken.png?width=10")
            .await
            .status,
        422
    );
    let mut bomb = drawn(1, 1, ImageFormat::Bmp);
    bomb[18..22].copy_from_slice(&30_000u32.to_le_bytes());
    bomb[22..26].copy_from_slice(&30_000u32.to_le_bytes());
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/bomb.bmp",
            "image/bmp",
            bomb
        )
        .await
        .status,
        201
    );
    assert_eq!(
        who.get("/storage/v1/files/media/bomb.bmp?width=10")
            .await
            .status,
        422
    );

    // kept, and gone with the original
    let cache = s.app.settings.data.join("files/cache");
    assert_eq!(std::fs::read_dir(&cache).unwrap().count(), 3);
    for name in ["media/a.png", "media/a.jpg", "homes/ada/a.png"] {
        assert_eq!(
            s.http
                .ask("DELETE", &format!("/storage/v1/object/{name}"), Value::Null)
                .await
                .status,
            204
        );
    }
    s.until("the made pictures are gone", async || {
        std::fs::read_dir(&cache).unwrap().count() == 0
    })
    .await;
}
