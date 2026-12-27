//! What someone wants done to a picture, as an address says it.

use crate::{Focus, Format, Image, Info, Limits};
use ax1s_core::{Error, Result};
use std::{fmt, str::FromStr};

/// What someone wants done to a picture, as it stands in an address:
///
/// | | |
/// | --- | --- |
/// | `w=400`, `h=300` | how large, up to 4096 |
/// | `fit=inside` | all of it, inside that size. This is what you get without it |
/// | `fit=cover` | that size, with the rest cut off |
/// | `fit=stretch` | that size, pulled into shape |
/// | `focus=smart` | what should stay: `middle`, `top`, `bottom-right`, `0.3,0.7`, … |
/// | `dpr=2` | twice as many pixels, for a sharp screen: 1 to 3 |
/// | `f=webp` | the format, or `auto` for the best that the browser takes |
/// | `q=80` | the quality, 1 to 100 |
/// | `rotate=90`, `blur=10`, `gray=1` | how it looks |
///
/// ```
/// use ax1s_image::{Change, Image};
///
/// # let bytes = Image::blank(900, 600, "#ff8800".parse()?).jpeg(90)?;
/// let change: Change = "w=400&h=300&fit=cover&f=webp".parse()?;
/// let (small, format) = change.make(&bytes)?;
/// # assert_eq!(Image::open(&small)?.size(), (400, 300));
/// # ax1s_core::Result::<()>::Ok(())
/// ```
///
/// Written out again, it always is the same for the same change, whatever the order was: good as
/// the name of a file that you keep.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Change {
    pub(crate) width: Option<u32>,
    pub(crate) height: Option<u32>,
    fit: Fit,
    pub(crate) dpr: Option<f32>,
    pub(crate) format: Option<Wanted>,
    quality: Option<u8>,
    rotate: i32,
    blur: f32,
    gray: bool,
    /// What the browser said, when it came with a request.
    pub(crate) browser: Browser,
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
enum Fit {
    #[default]
    Inside,
    Cover(Focus),
    Stretch,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Wanted {
    Auto,
    This(Format),
}

#[derive(Debug, Clone, PartialEq, Default)]
pub(crate) struct Browser {
    pub webp: bool,
    pub avif: bool,
    /// What it has already.
    pub has: Option<String>,
}

/// The longest side that an address can ask for.
const MOST: u32 = 4096;

fn number<T: FromStr + PartialOrd + fmt::Display>(
    name: &str,
    text: &str,
    least: T,
    most: T,
) -> Result<T> {
    let number = text.parse::<T>().ok().filter(|n| *n >= least && *n <= most);
    number.ok_or_else(|| Error::invalid(format!("\"{name}\" goes from {least} to {most}.")))
}

impl FromStr for Change {
    type Err = Error;

    /// Other names are left alone: the address may say more than this.
    fn from_str(query: &str) -> Result<Self> {
        let mut change = Self::default();
        let (mut fit, mut focus) = (None, None);
        for (name, value) in form_urlencoded::parse(query.as_bytes()) {
            let value = value.trim().to_ascii_lowercase();
            let value = value.as_str();
            if value.is_empty() {
                continue;
            }
            match &*name {
                "w" | "width" => change.width = Some(number("w", value, 1, MOST)?),
                "h" | "height" => change.height = Some(number("h", value, 1, MOST)?),
                "dpr" => change.dpr = Some(number("dpr", value, 1.0, 3.0)?),
                "q" | "quality" => change.quality = Some(number("q", value, 1, 100)?),
                "blur" => change.blur = number("blur", value, 0.0, 100.0)?,
                "gray" => change.gray = !matches!(value, "0" | "false"),
                "f" | "format" => {
                    change.format = Some(match value {
                        "auto" => Wanted::Auto,
                        value => Wanted::This(value.parse()?),
                    });
                }
                "rotate" => {
                    let degrees = value.parse::<i32>().ok().filter(|degrees| degrees % 90 == 0);
                    let degrees = degrees.map(|degrees| degrees.rem_euclid(360));
                    change.rotate =
                        degrees.ok_or_else(|| Error::invalid("\"rotate\" is 90, 180 or 270."))?;
                }
                "fit" => {
                    fit = Some(match value {
                        "inside" | "contain" => Fit::Inside,
                        "cover" => Fit::Cover(Focus::Middle),
                        "stretch" | "fill" => Fit::Stretch,
                        _ => return Err(Error::invalid("\"fit\" is inside, cover or stretch.")),
                    });
                }
                "focus" => focus = Some(value.parse()?),
                _ => {}
            }
        }
        change.fit = match (fit, focus) {
            (Some(Fit::Cover(_)) | None, Some(focus)) => Fit::Cover(focus),
            (fit, _) => fit.unwrap_or_default(),
        };
        Ok(change)
    }
}

impl fmt::Display for Change {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let mut join = "";
        let mut say = |name: &str, value: &dyn fmt::Display| {
            let done = write!(f, "{join}{name}={value}");
            join = "&";
            done
        };
        let (w, h) = self.size();
        if let Some(w) = w {
            say("w", &w)?;
        }
        if let Some(h) = h {
            say("h", &h)?;
        }
        match self.fit {
            Fit::Inside => {}
            Fit::Stretch => say("fit", &"stretch")?,
            Fit::Cover(Focus::Smart) => say("focus", &"smart")?,
            Fit::Cover(focus) => {
                let (x, y) = focus.point();
                say("focus", &format_args!("{x:.3},{y:.3}"))?;
            }
        }
        match self.format {
            Some(Wanted::Auto) => say("f", &"auto")?,
            Some(Wanted::This(format)) => say("f", &format)?,
            None => {}
        }
        if let Some(quality) = self.quality {
            say("q", &quality)?;
        }
        if self.rotate != 0 {
            say("rotate", &self.rotate)?;
        }
        if self.blur > 0.0 {
            say("blur", &self.blur)?;
        }
        if self.gray {
            say("gray", &1)?;
        }
        Ok(())
    }
}

impl Change {
    /// The size, with the sharpness of the screen counted in.
    pub(crate) fn size(&self) -> (Option<u32>, Option<u32>) {
        let by = |side: u32| ((side as f32 * self.dpr.unwrap_or(1.0)).round() as u32).min(MOST);
        (self.width.map(by), self.height.map(by))
    }

    /// Does it to a picture that is open.
    pub fn apply(&self, image: Image) -> Image {
        let image = image.rotate(self.rotate);
        let mut image = match (self.fit, self.size()) {
            (_, (None, None)) => image.fit(MOST, MOST),
            (Fit::Cover(focus), (Some(w), Some(h))) => image.cover(w, h, focus),
            (Fit::Stretch, (Some(w), Some(h))) => image.stretch(w, h),
            (_, (w, h)) => image.fit(w.unwrap_or(MOST), h.unwrap_or(MOST)),
        };
        if self.gray {
            image = image.gray();
        }
        image.blur(self.blur * self.dpr.unwrap_or(1.0))
    }

    /// Which format it becomes.
    pub(crate) fn becomes(&self, info: &Info) -> Format {
        let own = info.format.unwrap_or(Format::Png);
        match self.format {
            Some(Wanted::This(format)) => format,
            Some(Wanted::Auto) => match own {
                _ if self.browser.avif && !info.moving && cfg!(feature = "avif") => Format::Avif,
                _ if self.browser.webp && cfg!(feature = "webp") => Format::Webp,
                // It says that it does not take these.
                Format::Webp | Format::Avif if info.moving => Format::Gif,
                Format::Webp | Format::Avif => Format::Png,
                own => own,
            },
            // AVIF cannot be read, so it is not asked for by accident.
            None => own,
        }
    }

    /// Opens a picture, does it, and writes it. Without a format, it stays what it was.
    pub fn make(&self, bytes: &[u8]) -> Result<(Vec<u8>, Format)> {
        let made = self.make_within(bytes, &Limits::default())?;
        Ok((made.0, made.1))
    }

    pub(crate) fn make_within(
        &self,
        bytes: &[u8],
        limits: &Limits,
    ) -> Result<(Vec<u8>, Format, (u32, u32))> {
        let info = Info::within(bytes, limits)?;
        let format = self.becomes(&info);
        let image = match info.moving && matches!(format, Format::Gif | Format::Webp) {
            true => Image::open_moving_within(bytes, limits)?,
            false => Image::open_within(bytes, limits)?,
        };
        let image = self.apply(image);
        let size = image.size();
        let quality = self.quality.unwrap_or(format.quality());
        Ok((image.write(format, quality)?, format, size))
    }
}
