//! Names of files, and what they usually are.

use ax1s_core::{Error, Result};

/// The most that S3 takes.
const LONGEST: usize = 1024;

fn wrong(why: &'static str) -> Error {
    Error::invalid(why).code("bad_name")
}

/// Names mean the same everywhere, so what one place could misread is taken by none.
pub(crate) fn check(name: &str) -> Result {
    if name.is_empty() {
        return Err(wrong("A file needs a name."));
    }
    if name.len() > LONGEST {
        return Err(wrong("The name is too long: it can have 1024 bytes."));
    }
    if name.chars().any(|c| c.is_control() || c == '\\') {
        return Err(wrong("The name has a character in it that no file can have."));
    }
    if name.split('/').any(|part| matches!(part, "" | "." | "..")) {
        return Err(wrong("A name is made of parts between single slashes, as in photos/cat.jpg."));
    }
    Ok(())
}

/// The same for the beginning of names, which can stop anywhere.
pub(crate) fn check_prefix(prefix: &str) -> Result {
    let whole = prefix.strip_suffix('/').unwrap_or(prefix);
    if prefix.is_empty() { Ok(()) } else { check(whole) }
}

/// What a file with this name usually is.
pub(crate) fn content_type(name: &str) -> Option<&'static str> {
    let end = name.rsplit('/').next()?.rsplit_once('.')?.1.to_ascii_lowercase();
    Some(match end.as_str() {
        "avif" => "image/avif",
        "bmp" => "image/bmp",
        "gif" => "image/gif",
        "heic" => "image/heic",
        "ico" => "image/x-icon",
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "svg" => "image/svg+xml",
        "tif" | "tiff" => "image/tiff",
        "webp" => "image/webp",
        "aac" => "audio/aac",
        "flac" => "audio/flac",
        "m4a" => "audio/mp4",
        "mp3" => "audio/mpeg",
        "oga" | "ogg" | "opus" => "audio/ogg",
        "wav" => "audio/wav",
        "avi" => "video/x-msvideo",
        "m3u8" => "application/vnd.apple.mpegurl",
        "mkv" => "video/x-matroska",
        "mov" => "video/quicktime",
        "mp4" | "m4v" => "video/mp4",
        "ts" => "video/mp2t",
        "webm" => "video/webm",
        "css" => "text/css; charset=utf-8",
        "csv" => "text/csv; charset=utf-8",
        "htm" | "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "md" => "text/markdown; charset=utf-8",
        "txt" | "log" => "text/plain; charset=utf-8",
        "json" | "map" => "application/json",
        "pdf" => "application/pdf",
        "wasm" => "application/wasm",
        "webmanifest" => "application/manifest+json",
        "xml" => "application/xml",
        "zip" => "application/zip",
        "gz" | "tgz" => "application/gzip",
        "tar" => "application/x-tar",
        "7z" => "application/x-7z-compressed",
        "rar" => "application/vnd.rar",
        "doc" => "application/msword",
        "docx" => "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xls" => "application/vnd.ms-excel",
        "xlsx" => "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "ppt" => "application/vnd.ms-powerpoint",
        "pptx" => "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "ttf" => "font/ttf",
        "otf" => "font/otf",
        "woff" => "font/woff",
        "woff2" => "font/woff2",
        _ => return None,
    })
}
