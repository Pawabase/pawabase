//! What is only true of a folder.

mod common;

use ax1s_storage::*;
use common::Folder;
use std::fs;

#[tokio::test]
async fn plain_files() -> Result<()> {
    let folder = Folder::new();
    let files = Storage::local(&folder.0)?;
    files.put("a/b.txt", "1").metadata("x", "y").await?;
    assert_eq!(fs::read_to_string(folder.0.join("a/b.txt"))?, "1");

    // Someone else writes it: what we knew is not true any more.
    let before = files.info("a/b.txt").await?;
    fs::write(folder.0.join("a/b.txt"), "other")?;
    let after = files.info("a/b.txt").await?;
    assert!(after.etag != before.etag && after.metadata.is_empty() && after.sha256.is_none());
    assert_eq!(files.get("a/b.txt").await?, "other");
    fs::write(folder.0.join("hand.png"), "x")?;
    assert_eq!(files.info("hand.png").await?.content_type.as_deref(), Some("image/png"));

    // It is still there tomorrow.
    let again = Storage::local(folder.0.clone())?;
    files.put("a/b.txt", "2").metadata("x", "z").await?;
    assert_eq!(again.info("a/b.txt").await?.metadata["x"], "z");

    // No empty folders, and nothing of ours to be seen.
    files.remove("a/b.txt").await?;
    assert!(!folder.0.join("a").exists());
    assert_eq!(files.list("").await?.files.len(), 1);
    assert!(files.list("").folders().await?.folders.is_empty());
    let new = fs::read_dir(folder.0.join(".ax1s/new"))?;
    assert_eq!(new.count(), 0);
    Ok(())
}

#[tokio::test]
async fn no_way_out() -> Result<()> {
    let (folder, outside) = (Folder::new(), Folder::new());
    fs::write(outside.0.join("secret"), "secret")?;
    let files = Storage::local(folder.0.clone())?;
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(&outside.0, folder.0.join("out"))?;
        std::os::unix::fs::symlink(outside.0.join("secret"), folder.0.join("file"))?;
        for name in ["out/secret", "out/new", "file"] {
            assert_eq!(files.get(name).await.unwrap_err().code_str(), "bad_name", "{name}");
            assert_eq!(files.put(name, "x").await.unwrap_err().code_str(), "bad_name", "{name}");
            assert!(files.copy(name, "mine").await.is_err() && files.remove(name).await.is_err());
        }
        assert!(files.list("").await?.files.is_empty());
        assert!(files.list("out/").await?.files.is_empty());
        assert_eq!(fs::read_dir(&outside.0)?.count(), 1);
    }
    for name in [".ax1s/about/x", ".AX1S/x", ".ax1ſ/x", ".ax1s", &format!("a/{}", "x".repeat(256))]
    {
        assert_eq!(files.put(name, "x").await.unwrap_err().code_str(), "bad_name", "{name}");
    }
    let id = "../../../secret";
    assert_eq!(files.finish_upload("a", Some(id)).await.unwrap_err().code_str(), "no_upload");

    files.put("a", "x").await?;
    assert_eq!(files.put("a/b", "x").await.unwrap_err().code_str(), "name_taken");
    files.put("b/c", "x").await?;
    assert_eq!(files.put("b", "x").await.unwrap_err().code_str(), "name_taken");
    assert_eq!(files.put("b", "x").only_new().await.unwrap_err().code_str(), "name_taken");
    assert_eq!(files.get("b").await.unwrap_err().status(), 404);
    Ok(())
}

/// Folders come and go while others write in them.
#[tokio::test(flavor = "multi_thread")]
async fn folders_that_vanish() -> Result<()> {
    let folder = Folder::new();
    let files = Storage::local(Local::new(&folder.0).quick())?;
    let mut all = tokio::task::JoinSet::new();
    for i in 0..16 {
        let files = files.clone();
        all.spawn(async move {
            for _ in 0..150 {
                let name = format!("a/b/c/{i}");
                files.put(&name, "x").only_new().await?;
                files.remove(&name).await?;
            }
            Ok::<_, Error>(())
        });
    }
    while let Some(done) = all.join_next().await {
        done??;
    }
    assert!(!folder.0.join("a").exists());
    Ok(())
}
