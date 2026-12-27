# ax1s-image

Open the pictures people upload, change them, and write them small.

```sh
cargo add ax1s-image                                 # with WebP, and answers for ax1s-http
cargo add ax1s-image --no-default-features           # only Rust, no C
cargo add ax1s-image --features avif                 # also writes AVIF
```

```rust
use ax1s_image::{Focus, Image};

# let bytes = Image::blank(900, 600, "#ff8800".parse()?).jpeg(90)?;
let small = Image::open(&bytes)?.cover(400, 300, Focus::Smart).webp(80)?;
# ax1s_core::Result::<()>::Ok(())
```

Always done for you:

- **Photos stand upright**, however the phone was held.
- **Colors are right.** Photos from newer phones have wider colors, and are turned into the ones every screen shows.
- **Nothing private is left in it.** Where it was taken, and with what, is gone.
- **A file cannot take your server down.** Its size is looked at before it is opened, and a broken file is an error.

## Size

```rust
# use ax1s_image::{Color, Focus, Image};
# let photo = Image::blank(900, 600, "#ff8800".parse()?);
# let _ = [
photo.clone().fit(400, 400),                      // all of it, inside 400 × 400
photo.clone().fit_width(400),                     // 400 wide
photo.clone().cover(400, 300, Focus::Smart),      // exactly 400 × 300, the rest cut off
photo.clone().pad(400, 400, Color::WHITE),        // exactly 400 × 400, with white around it
photo.clone().stretch(400, 400),                  // pulled into shape
photo.clone().crop(10, 10, 200, 200),             // a part
photo.clone().trim(10),                           // without the edge of one color
# ];
# ax1s_core::Result::<()>::Ok(())
```

`fit` never makes a picture larger. `Focus` says what stays when something is cut off: `Middle`, `Top`, `BottomRight`, …, `At(0.3, 0.7)`, or `Smart`, which looks for detail, strong colors and skin. It is quick, and it does not know what a face is.

A copy is free: pictures share their pixels until one of them changes.

## Looks

```rust
# use ax1s_image::{Color, Focus, Image};
# let photo = Image::blank(900, 600, "#ff8800".parse()?);
# let logo = Image::blank(90, 40, Color::BLACK);
let card = photo
    .rotate(90)
    .sharpen(1.0)
    .saturation(1.2)
    .over(&logo.fade(0.6), Focus::BottomRight, 24)
    .round(32);
# ax1s_core::Result::<()>::Ok(())
```

Also: `mirror`, `flip`, `blur`, `gray`, `brightness`, `contrast`, `circle`, and `on(color)` to put a color behind it.

## Write

```rust
# use ax1s_image::{Format, Image};
# let photo = Image::blank(90, 60, "#ff8800".parse()?);
let webp = photo.clone().webp(80)?;
let jpeg = photo.clone().jpeg(80)?;
let png = photo.clone().png()?;
let small = photo.under("100kb", Format::Webp)?;  // as good as it can be in 100 KB
# ax1s_core::Result::<()>::Ok(())
```

| | Reads | Writes |
| --- | --- | --- |
| JPEG, PNG, GIF | yes | yes |
| WebP | yes | yes, with `webp` |
| AVIF | no | yes, with `avif` |
| BMP, ICO, TIFF | yes | no |

GIF and WebP that move go on moving when you open them with `Image::open_moving`.

HEIC cannot be read. iPhones usually send JPEG when the upload field asks for it: `accept="image/jpeg,image/png,image/webp"`. SVG is refused: it is a program, and not a picture.

## Over HTTP

```rust
use ax1s_http::{Axis, Result, get, options};
use ax1s_image::{Change, Images, Made};

#[get("/photos/{name}")]
async fn photo(name: String, change: Change, images: Images) -> Result<Made> {
    images.get(&name, &change, async || load(&name).await).await
}
# async fn load(name: &str) -> Result<Vec<u8>> { Ok(Vec::new()) }

# async fn run() -> Result {
let images = Images::new().sizes([200, 400, 800, 1600]);

Axis::new(options! { routes: [photo], share: [images] }).listen("127.0.0.1:3000").await
# }
```

Now the page says what it wants:

```html
<img src="/photos/cat?w=400&h=300&fit=cover&focus=smart&f=auto">
```

| | |
| --- | --- |
| `w=400`, `h=300` | how large, up to 4096 |
| `fit` | `inside` (all of it), `cover` or `stretch` |
| `focus` | `smart`, `middle`, `top`, `bottom-right`, `0.3,0.7`, … |
| `dpr=2` | twice as many pixels, for a sharp screen |
| `f` | `webp`, `jpeg`, `png`, `gif`, `avif`, or `auto` for the best that the browser takes |
| `q=80` | the quality |
| `rotate=90`, `blur=10`, `gray=1` | how it looks |

`Images` keeps your server standing:

- A hundred that ask for the same picture make it once.
- Finished ones stay in memory, up to `.keep("64mb")`.
- `.at_once(8)` and `.memory("512mb")` limit how much is made at a time. The others wait for `.wait("20s")`, and are then told to come back.
- `.sizes([..])` allows only these. Set it on a public site: otherwise anyone can ask for thousands of sizes and keep it busy.

Browsers keep a picture for an hour. When its address changes with the file, say `made.cache("365d")`.

## While it loads

```rust
# use ax1s_image::Image;
# let photo = Image::blank(90, 60, "#ff8800".parse()?);
let hash = photo.blurhash();           // "LEHV6nWB2yk8pyo0adR*.7kCMdnj", drawn by a small script
let tiny = photo.placeholder();        // "data:image/png;base64,…", needs no script
let color = photo.color();             // "#ff8800"
# assert_eq!((hash.len(), color.to_string().as_str()), (28, "#ff8800"));
# ax1s_core::Result::<()>::Ok(())
```

`photo.fingerprint()` finds the same picture again, also when it was made smaller or written in another format: `a.distance(b) <= 10`.

## How fast

A photo of 3840 × 2160 (2.2 MB) on a busy laptop with an Intel processor, in one thread:

| | |
| --- | --- |
| Open | 51 ms |
| `cover(800, 600)` | 14 ms, and 248 ms with `image` |
| Everything, to JPEG | 73 ms, and 275 ms with `image` |
| Everything, to WebP | 138 ms |
| Writing AVIF | 2.3 s: make these ahead of time |
| One that `Images` has kept | 2.3 µs |

Run it with your own: `cargo run --release -p ax1s-image --example speed -- photo.jpg`.

## Limits

A file can have 50 MB and 50 million pixels. Change it with `Image::open_within(&bytes, &limits)` or `Images::new().limits(limits)`:

```rust
use ax1s_image::Limits;

let limits = Limits::default().bytes("10mb").pixels(20_000_000);
```

Changing a picture takes the processor for a while. In a server, use `Images`, or `tokio::task::spawn_blocking`.
