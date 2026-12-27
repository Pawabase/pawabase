//! The same for memory, a folder and S3.

mod common;

use ax1s_storage::*;
use common::{all, noise};
use futures_util::{StreamExt, stream};
use std::future::IntoFuture;

fn code<T: std::fmt::Debug>(result: Result<T>) -> String {
    result.expect_err("it should be refused").code_str().to_owned()
}

#[tokio::test(flavor = "multi_thread")]
async fn writes_and_reads() -> Result<()> {
    for (kind, files, ..) in &all().await {
        let name = "photos/Zoë's cat + 100%~(1)&=.jpg";
        let put = files.put(name, "a cat").metadata("by", "Zoë").metadata("n", "1").cache("1h");
        let info = put.await?;
        assert_eq!((info.name.as_str(), info.size), (name, 5), "{kind}");
        let known = files.info(name).await?;
        assert_eq!(known.etag, info.etag, "{kind}");
        assert_eq!(known.metadata["by"], "Zoë", "{kind}");
        assert_eq!(known.metadata.len(), 2, "{kind}");
        assert_eq!(known.content_type.as_deref(), Some("image/jpeg"), "{kind}");
        assert_eq!(known.cache_control.as_deref(), Some("public, max-age=3600"), "{kind}");
        assert!(known.modified.elapsed().unwrap_or_default().as_secs() < 60, "{kind}");
        assert_eq!(files.get(name).await?, "a cat", "{kind}");
        assert_eq!(files.get(name).range(2..4).await?, "ca", "{kind}");
        assert_eq!(files.get(name).range(3..).await?, "at", "{kind}");
        assert_eq!(files.get(name).range(ByteRange::Last(3)).await?, "cat", "{kind}");
        assert_eq!(files.get(name).range(2..900).await?, "cat", "{kind}");
        for range in [ByteRange::From(5), (9..12).into(), (3..3).into()] {
            assert_eq!(code(files.get(name).range(range).await), "bad_range", "{kind} {range}");
        }
        assert_eq!(files.get(name).limit("4b").await.unwrap_err().status(), 413, "{kind}");

        files.put(name, "").await?;
        assert_eq!(files.get(name).await?, "", "{kind}");
        assert!(files.info(name).await?.metadata.is_empty(), "{kind}");
        files.remove(name).await?;
        files.remove(name).await?;
        assert!(!files.exists(name).await?, "{kind}");
        assert_eq!(files.get(name).await.unwrap_err().status(), 404, "{kind}");
        assert_eq!(files.info(name).await.unwrap_err().status(), 404, "{kind}");
        assert_eq!(files.copy(name, "b").await.unwrap_err().status(), 404, "{kind}");
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn only_when() -> Result<()> {
    for (kind, files, ..) in &all().await {
        let first = files.put("a", "1").only_new().await?;
        assert_eq!(code(files.put("a", "2").only_new().await), "exists", "{kind}");
        let second = files.put("a", "2").only_if(&first.etag).await?;
        assert_eq!(code(files.put("a", "3").only_if(&first.etag).await), "changed", "{kind}");
        assert_eq!(code(files.open("a").only_if(&first.etag).await), "changed", "{kind}");
        assert_eq!(files.open("a").only_if(&second.etag).await?.bytes("1kb").await?, "2");
        assert_eq!(files.put("b", "4").only_if("x").await.unwrap_err().status() / 100, 4, "{kind}");

        // In parts too, and nothing is left of what was refused.
        let mut large = files.write("a").only_new();
        large.push(noise(9 << 20)).await?;
        assert_eq!(code(large.finish().await), "exists", "{kind}");
        assert_eq!(files.get("a").await?, "2", "{kind}");
    }
    // Twenty at once: one is the first.
    for (kind, files, ..) in all().await.iter().filter(|(kind, ..)| *kind != "s3") {
        let tries = (0..20).map(|i| files.put("one", i.to_string()).only_new().into_future());
        let done = futures_util::future::join_all(tries).await;
        assert_eq!(done.iter().filter(|done| done.is_ok()).count(), 1, "{kind}");
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn large_ones() -> Result<()> {
    let bytes = noise((21 << 20) + 7);
    for (kind, files, ..) in &all().await {
        // Of pieces that do not fit the parts.
        let pieces: Vec<_> =
            bytes.chunks(1_234_567).map(|piece| Ok::<_, Error>(piece.to_vec())).collect();
        let data = Data::stream(stream::iter(pieces));
        let info = files.put("large.bin", data).metadata("a", "b").part_size("5mb").await?;
        assert_eq!(info.size, bytes.len() as u64, "{kind}");
        assert_eq!(files.info("large.bin").await?.metadata["a"], "b", "{kind}");
        assert!(files.get("large.bin").await? == bytes, "{kind}");
        let part = files.get("large.bin").range(5_242_870..5_242_890).await?;
        assert_eq!(part, bytes[5_242_870..5_242_890], "{kind}");

        // From one place to another, without a file in memory.
        let other = Storage::memory();
        other.put("copy", files.open("large.bin").await?).await?;
        assert!(other.get("copy").await? == bytes, "{kind}");

        files.copy("large.bin", "x/copy.bin").await?;
        assert_eq!(files.info("x/copy.bin").await?.metadata["a"], "b", "{kind}");
        assert!(files.get("x/copy.bin").await? == bytes, "{kind}");

        // In one go, but large enough to go in parts.
        let all = noise(33 << 20);
        files.put("larger.bin", all.clone()).await?;
        assert!(files.get("larger.bin").await? == all, "{kind}");

        // Too much, and nothing is there.
        let data = Data::stream(stream::repeat_with(|| Ok::<_, Error>(vec![0; 1 << 20])));
        let error = files.put("never", data).limit("12mb").await.unwrap_err();
        assert_eq!((error.status(), files.exists("never").await?), (413, false), "{kind}");
        assert_eq!(files.put("never", "12345").limit("4b").await.unwrap_err().status(), 413);
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn what_is_dropped_is_gone() -> Result<()> {
    for (kind, files, ..) in &all().await {
        let mut half = files.write("a/half");
        half.push(noise(17 << 20)).await?;
        let mut other = files.write("b/other");
        other.push(noise(9 << 20)).await?;
        if *kind != "s3" {
            assert_eq!(files.sweep("1d").await?, 0, "{kind}");
        }
        drop(half);
        tokio::time::sleep(std::time::Duration::from_millis(300)).await;
        assert!(!files.exists("a/half").await?, "{kind}");
        other.finish().await?;
        assert!(files.exists("b/other").await?, "{kind}");
        // It counts all of them when none is too young.
        if *kind != "s3" {
            assert_eq!(files.sweep("0s").await?, 0, "{kind}");
        }
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn lists() -> Result<()> {
    for (kind, files, ..) in &all().await {
        let names =
            ["a", "a-b/x", "a/1", "a/2", "a/b/3", "a/b/4", "a0", "b/c/d/e", "c & d/ü ñ.txt"];
        let names: Vec<&str> = match *kind {
            "memory" => names.into(),
            // On a disk, a name is a file or a folder.
            _ => names.into_iter().filter(|name| *name != "a").collect(),
        };
        for name in names.iter().rev() {
            files.put(*name, "x").await?;
        }
        let read = async |list: List| -> Result<Vec<String>> {
            list.all().map(|file| Ok(file?.name)).collect::<Vec<_>>().await.into_iter().collect()
        };
        for limit in [1, 2, 3, 1000] {
            assert_eq!(read(files.list("").limit(limit)).await?, names, "{kind} {limit}");
            let few: Vec<_> = names.iter().filter(|n| n.starts_with("a/")).copied().collect();
            assert_eq!(read(files.list("a/").limit(limit)).await?, few, "{kind} {limit}");
            let few: Vec<_> = names.iter().filter(|n| n.starts_with("a/b")).copied().collect();
            assert_eq!(read(files.list("a/b").limit(limit)).await?, few, "{kind} {limit}");

            let (mut own, mut folders) = (Vec::new(), Vec::new());
            let mut pages = files.list("a/").folders().limit(limit).pages();
            while let Some(page) = pages.next().await {
                let page = page?;
                assert!(page.files.len() + page.folders.len() <= limit, "{kind} {limit}");
                own.extend(page.files.into_iter().map(|file| file.name));
                folders.extend(page.folders);
            }
            assert_eq!(
                (own, folders),
                (vec!["a/1".into(), "a/2".into()], vec!["a/b/".to_string()]),
                "{kind} {limit}"
            );
        }
        let top = files.list("").folders().await?;
        assert_eq!(top.folders, ["a-b/", "a/", "b/", "c & d/"], "{kind}");
        assert_eq!(top.files.last().unwrap().name, "a0", "{kind}");
        assert_eq!(top.files.last().unwrap().size, 1, "{kind}");
        let info = files.info("a0").await?;
        // The server that we test with leaves it out.
        if *kind != "s3" {
            assert_eq!(top.files.last().unwrap().etag, info.etag, "{kind}");
        }
        assert!(files.list("nothing").await?.files.is_empty(), "{kind}");
        assert!(files.list("nothing/here/").await?.files.is_empty(), "{kind}");

        files.remove_many(["a/1", "a/2", "not there", "c & d/ü ñ.txt"]).await?;
        assert_eq!(files.remove_folder("a").await?, 2, "{kind}");
        assert!(files.exists("a0").await? && !files.exists("a/b/3").await?, "{kind}");
        let left = names.iter().filter(|n| !n.starts_with("a/") && !n.starts_with('c'));
        assert_eq!(read(files.list("")).await?, left.copied().collect::<Vec<_>>(), "{kind}");
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn within_and_names() -> Result<()> {
    for (kind, files, ..) in &all().await {
        let mine = files.within("projects/1")?;
        mine.put("logo.png", "1").await?;
        files.put("projects/12/logo.png", "12").await?;
        assert_eq!(files.get("projects/1/logo.png").await?, "1", "{kind}");
        let page = mine.within("deep")?.list("").await?;
        assert!(page.files.is_empty(), "{kind}");
        let page = mine.list("").folders().await?;
        assert_eq!((page.files.len(), page.files[0].name.as_str()), (1, "logo.png"), "{kind}");
        mine.rename("logo.png", "old/logo.png").await?;
        assert_eq!(files.get("projects/1/old/logo.png").await?, "1", "{kind}");
        assert_eq!(mine.list("").folders().await?.folders, ["old/"], "{kind}");
        mine.put("logo.png", "2").await?;
        assert_eq!(code(mine.rename("logo.png", "old/logo.png").await), "exists", "{kind}");
        assert_eq!(code(mine.rename("logo.png", "logo.png").await), "exists", "{kind}");
        assert_eq!(mine.get("logo.png").await?, "2", "{kind}");

        let long = "x".repeat(1020);
        for bad in [
            "",
            "/",
            "/a",
            "a/",
            "a//b",
            ".",
            "..",
            "../12/logo.png",
            "a/../../12/logo.png",
            "a/./b",
            "a\\..\\b",
            "a\0b",
            "a\nb",
            long.as_str(),
        ] {
            assert_eq!(code(mine.put(bad, "x").await), "bad_name", "{kind} {bad:?}");
            assert_eq!(code(mine.get(bad).await), "bad_name", "{kind} {bad:?}");
            assert_eq!(code(mine.remove(bad).await), "bad_name", "{kind} {bad:?}");
        }
        assert_eq!(code(mine.list("../").await), "bad_name", "{kind}");
        assert!(mine.within("../12").is_err(), "{kind}");
        for (name, value) in
            [("A", "x"), ("a b", "x"), ("a", "x\ny"), ("a", " x"), ("ax1s-a", "x"), ("", "x")]
        {
            assert!(files.put("m", "x").metadata(name, value).await.is_err(), "{name} {value}");
        }
        assert!(files.put("m", "x").metadata("a", "x".repeat(2048)).await.is_err(), "{kind}");
        assert!(files.put("m", "x").content_type("a\r\nb: c").await.is_err(), "{kind}");
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn a_hundred_at_once() -> Result<()> {
    for (kind, files, ..) in &all().await {
        let each = stream::iter(0..100).map(|i| async move {
            let name = format!("{}/{i}", i % 7);
            files.put(&name, format!("file {i}")).await?;
            assert_eq!(files.get(&name).await?, format!("file {i}"), "{kind}");
            files.remove(&name).await
        });
        let done: Vec<Result<()>> = each.buffer_unordered(32).collect().await;
        done.into_iter().collect::<Result<Vec<_>>>()?;
        assert!(files.list("").await?.files.is_empty(), "{kind}");
    }
    // One file, written and read by many: always a whole one.
    for (kind, files, ..) in &all().await[..2] {
        let write = |byte: u8| files.put("same", vec![byte; 300_000]);
        write(0).await?;
        let mut writes = stream::iter(1..60).map(|i| write(i).into_future()).buffer_unordered(8);
        let reads = async {
            for _ in 0..60 {
                let bytes = files.get("same").await.unwrap();
                assert!(bytes.len() == 300_000 && bytes.iter().all(|b| *b == bytes[0]), "{kind}");
            }
        };
        let writes = async {
            while let Some(done) = writes.next().await {
                done.unwrap();
            }
        };
        tokio::join!(reads, writes);
    }
    Ok(())
}
