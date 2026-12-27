# ax1s-storage

Files in S3 and everything like it, in a folder, or in memory. The same code for all of them.

```sh
cargo add ax1s-storage                                  # everything
cargo add ax1s-storage --no-default-features            # folder and memory
cargo add ax1s-storage --no-default-features -F s3      # without ax1s-http
```

```rust
use ax1s_storage::{S3, Storage};

# async fn run() -> ax1s_storage::Result<()> {
# let bytes = vec![0];
let files = Storage::s3(S3::aws("my-files", "eu-west-1"))?;

files.put("photos/cat.jpg", bytes).await?;
let bytes = files.get("photos/cat.jpg").await?;
let link = files.link("photos/cat.jpg", "1h").await?;
# Ok(())
# }
```

## Where the files are

```rust
use ax1s_storage::{S3, Storage};

# fn run() -> ax1s_storage::Result<()> {
# let (account, id, secret) = ("", "", "");
Storage::memory();                                        // for tests
Storage::local("./files")?;                               // a folder
Storage::s3(S3::aws("my-files", "eu-west-1"))?;           // Amazon S3
Storage::s3(S3::r2("my-files", account))?;                // Cloudflare R2
Storage::s3(S3::b2("my-files", "eu-central-003"))?;       // Backblaze B2
Storage::s3(S3::spaces("my-files", "fra1"))?;             // DigitalOcean Spaces
Storage::s3(S3::wasabi("my-files", "eu-central-1"))?;     // Wasabi
Storage::s3(S3::google("my-files"))?;                     // Google Cloud Storage
Storage::s3(S3::at("https://s3.example.com", "my-files").key(id, secret))?; // any other
# Ok(())
# }
```

The key comes from `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, or from `.key(id, secret)`. A key that ends after a while comes from `.ask(async || …)`, which is asked again before it ends.

Something else is a [`Backend`](https://docs.rs/ax1s-storage): six functions, and `Storage::custom(MyPlace)`.

## Write

```rust
# use ax1s_storage::{Data, Storage};
# #[tokio::main] async fn main() -> ax1s_storage::Result<()> {
# let files = Storage::memory();
# let (bytes, etag) = ("x", files.put("notes.txt", "y").await?.etag);
files.put("cat.jpg", bytes)
    .cache("365d")                       // what browsers are told
    .metadata("by", "Ada")               // your own, up to 2 KB
    .limit("10mb")                       // one byte more, and nothing is written
    .only_new()                          // or the error `exists`
    .await?;

files.put("notes.txt", "new").only_if(etag).await?; // or the error `changed`
# std::fs::write(std::env::temp_dir().join("ax1s-film.mp4"), "film")?;
# let path = std::env::temp_dir().join("ax1s-film.mp4");
files.put("film.mp4", Data::file(path).await?).await?;
# Ok(())
# }
```

It takes bytes, text, a stream, the `Body` of a request, or a file from another storage. Large files go in parts of 8 MB, four at once, and never stand in memory as a whole. Nobody ever sees half a file.

When you make the file as you go:

```rust
# use ax1s_storage::Storage;
# #[tokio::main] async fn main() -> ax1s_storage::Result<()> {
# let files = Storage::memory();
# let rows = ["Ada,36"];
let mut export = files.write("export.csv");
for row in rows {
    export.push(format!("{row}\n")).await?;
}
export.finish().await?;
# Ok(())
# }
```

Without `finish` there is no file, and what was sent is taken back.

## Read

```rust
# use ax1s_storage::{ByteRange, Storage};
# #[tokio::main] async fn main() -> ax1s_storage::Result<()> {
# let files = Storage::memory();
# files.put("film.mp4", "a long film").await?;
let start = files.get("film.mp4").range(0..4).await?;
let end = files.get("film.mp4").range(ByteRange::Last(4)).await?;

let mut film = files.open("film.mp4").await?;    // any size
println!("{} bytes", film.info.size);
while let Some(piece) = film.next().await {
    let piece = piece?;
}
# assert_eq!((start, end), ("a lo".into(), "film".into()));
# Ok(())
# }
```

`get` takes 64 MB, unless you say another `.limit(…)`. When S3 stops halfway, reading goes on from there. A file that was written in one piece is compared with its SHA-256 at the end: `damaged` is an error, and not a surprise.

## The rest

```rust
# use ax1s_storage::Storage;
# #[tokio::main] async fn main() -> ax1s_storage::Result<()> {
# let files = Storage::memory();
# files.put("cat.jpg", "x").await?;
files.info("cat.jpg").await?;                    // size, etag, modified, content_type, metadata
files.exists("cat.jpg").await?;
files.copy("cat.jpg", "cat-2.jpg").await?;
files.rename("cat-2.jpg", "old/cat.jpg").await?; // in S3, a copy and a remove
files.remove("cat.jpg").await?;
files.remove_many(["a", "b"]).await?;            // a thousand at a time
files.remove_folder("old").await?;
files.sweep("2d").await?;                        // uploads that were never finished

let page = files.list("photos/").folders().await?;  // page.files, page.folders, page.next
let mut all = files.list("photos/").all();          // every one of them
while let Some(file) = all.next().await {
    println!("{}", file?.name);
}
# Ok(())
# }
```

## One part for each project

```rust
# use ax1s_storage::Storage;
# #[tokio::main] async fn main() -> ax1s_storage::Result<()> {
# let files = Storage::memory();
let project = files.within("projects/42")?;
project.put("logo.png", "…").await?;       // projects/42/logo.png
assert!(project.get("../43/logo.png").await.is_err());
# Ok(())
# }
```

## Over HTTP

```rust
use ax1s_http::{Result, get};
use ax1s_storage::{Served, Storage, Want};

#[get("/files/{*name}")]
async fn file(name: String, want: Want, files: Storage) -> Result<Served> {
    files.serve(name, &want).await
}
```

Players can jump in a film, and a browser that has the file is told so. Pages and SVG that people uploaded could run scripts as if they were yours, so they are saved and not shown. For files of your own, say `.trusted()`. Also: `.download("name.pdf")` and `.cache("1h")`.

## Uploads from a browser

The file goes straight to the storage, and not through your app:

```rust
use ax1s_http::{Input, Json, Result, post};
use ax1s_storage::{Storage, Upload};

#[derive(Input)]
struct NewFile {
    size: u64,
}

#[post("/uploads")]
async fn begin(file: NewFile, files: Storage) -> Result<Json<Upload>> {
    Ok(Json(files.upload("films/1.mp4", file.size).await?))
}
```

```js
import { send } from "./upload.js"; // js/upload.js in this package

const upload = await (await fetch("/uploads", { … })).json();
await send(file, upload, { progress: (part) => (bar.value = part) });
```

Large files go in parts, several at once, and each is sent again when it fails. Then your app calls `files.finish_upload("films/1.mp4", upload.id)`, which gives its size. A link takes exactly the number of bytes that you said.

- With S3, the bucket has to allow `PUT` from your site (CORS).
- Choose the name yourself: a link can write over what is there.
- For a folder or memory, your app answers the links. Say where, and give a key of at least 32 letters:

```rust
# use ax1s_http::{Axis, options};
# use ax1s_storage::Storage;
# let files = Storage::memory();
# let key = "a text of at least 32 letters that nobody knows";
let files = files.links("https://example.com/files", key)?;
let app = Axis::new(options! {
    groups: { "/files": files.routes() },
    share: [files],
});
# ax1s_storage::Result::<()>::Ok(())
```

`cargo run -p ax1s-storage --example app` shows all of it.

## Names

`photos/cat.jpg`: parts between single slashes, up to 1024 bytes. `.`, `..`, `\` and control characters are the error `bad_name` everywhere, so no name leads out of a folder. In a folder on a disk, symbolic links are refused too, and a name is a file or a folder and not both.

## When something fails

S3 is asked up to four times, longer apart each time, and only when doing it twice does no harm. Every answer has a time limit. Change both with `S3::tries` and `S3::timeout`.

| Code | |
| --- | --- |
| `not_found` | there is no such file |
| `exists`, `changed` | `only_new` and `only_if` |
| `bad_name`, `bad_range`, `too_large` | what was asked cannot be |
| `bad_link`, `link_expired` | links of your own app |
| `parts_missing`, `no_upload` | an upload is not whole, or not known |
| `unavailable`, `timeout` | the storage has a problem |
| `internal` | the key or the bucket is wrong. Who asks does not see why |

A folder waits until the disk has the file. `Local::new("./files").quick()` does not, and is much faster.

## How fast

On a busy laptop with an Intel processor, files of 10 KB, 16 at once:

| | Write | Read | Large files |
| --- | --- | --- | --- |
| Memory | 25,000 a second | 26,000 a second | |
| Folder, `quick()` | 2,500 a second | 20,000 a second | 730 MB a second in, 2.7 GB out |
| Folder | 27 a second on a Mac, which really waits for the disk | 13,000 a second | the same |

A signed link for S3 takes about 40 µs. With S3 itself, the network decides. Run it: `cargo run --release -p ax1s-storage --example speed`.

## Not in it

- Azure Blob Storage, which speaks another language than S3.
- Writing to two places at once.
- Versions of files, and rules for when they go. Set these in the bucket.
- `only_new` and `only_if` need a storage that knows them. Amazon S3 does; ask yours.
- `only_if` in a folder holds for one program. `only_new` holds for all.
