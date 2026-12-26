//! Answers a request for a changed picture: limits first, then the cache, then the work.

use std::{sync::Arc, time::Duration};

use axum::{
    body::Body,
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::Response,
};
use futures::StreamExt;
use image::ImageFormat;
use kernel::{Error, Result, crypto::sha256};
use tokio::fs;

use crate::{
    buckets::model::Bucket,
    delivery::{
        conditions::is_unchanged,
        headers::{Delivery, disposition, write_headers},
    },
    objects::model::Object,
    pictures::{
        MOST_BYTES,
        cache::read_cached,
        render::{media_type_of, render, too_big, unreadable},
        transform::{Format, Transform},
    },
    state::Files,
};

impl Files {
    /// Answers a request for a changed picture.
    ///
    /// First everything that can be refused or answered without work: the bucket's limits, and a
    /// copy the browser has already. Then the bucket's own line, so that one busy bucket does
    /// not take every place.
    pub async fn picture(
        &self,
        bucket: &Bucket,
        object: &Object,
        mut wish: Transform,
        how: Delivery,
        asked: &HeaderMap,
    ) -> Result<Response> {
        let own = match object.content_type.as_str() {
            "image/jpeg" => ImageFormat::Jpeg,
            "image/png" => ImageFormat::Png,
            "image/webp" => ImageFormat::WebP,
            "image/gif" => ImageFormat::Gif,
            "image/bmp" => ImageFormat::Bmp,
            _ => {
                return Err(Error::new(
                    StatusCode::UNSUPPORTED_MEDIA_TYPE,
                    "not_a_picture",
                    "Only JPEG, PNG, WebP, GIF and BMP pictures can be changed.",
                ));
            }
        };
        let limits = &bucket.pictures;
        if !limits.enabled {
            return Err(Error::forbidden(
                "Pictures of this bucket are sent as they are: changing them is \
                 turned off.",
            )
            .code("pictures_off"));
        }
        if wish.width.is_some_and(|w| w > limits.max_width)
            || wish.height.is_some_and(|h| h > limits.max_height)
        {
            return Err(Error::invalid(format!(
                "Pictures of this bucket go up to {} by {}.",
                limits.max_width, limits.max_height
            )));
        }
        if wish.format == Some(Format::Auto) && !limits.auto_format {
            return Err(Error::invalid(
                "This bucket does not choose the format by itself. Ask for one.",
            ));
        }
        if !wish.chosen {
            wish.quality = limits.quality;
        }
        if object.size > MOST_BYTES.min(limits.max_source_bytes) {
            return Err(too_big());
        }
        let keep = match own {
            ImageFormat::Jpeg => Format::Jpeg,
            ImageFormat::WebP => Format::Webp,
            _ => Format::Png,
        };
        let auto = wish.format == Some(Format::Auto);
        let format = match wish.format {
            None => keep,
            Some(Format::Auto) => {
                if asked
                    .get(header::ACCEPT)
                    .and_then(|a| a.to_str().ok())
                    .is_some_and(|a| a.contains("image/webp"))
                {
                    Format::Webp
                } else {
                    without_webp(keep)
                }
            }
            Some(format) => format,
        };
        let (content_type, ending) = media_type_of(format);
        let named = content_type.trim_start_matches("image/");
        if wish.format.is_some() && !auto && !limits.formats.iter().any(|f| f == named) {
            return Err(Error::invalid(format!(
                "Pictures of this bucket are not made as {named}."
            )));
        }
        let mark = sha256(&format!("1 {format:?} {wish:?}"))[..16].to_owned();
        let etag = format!("{}-{mark}", object.etag);
        let name = object
            .name
            .rsplit_once('.')
            .filter(|(_, end)| !end.contains('/'))
            .map_or(object.name.as_str(), |(start, _)| start);
        let mut response = Response::new(Body::empty());
        write_headers(
            &mut response,
            content_type,
            &disposition(
                content_type,
                &format!("{name}.{ending}"),
                how.save.as_deref(),
            ),
            &etag,
            object.updated_at,
            how.cache,
        );
        if auto {
            response
                .headers_mut()
                .append(header::VARY, HeaderValue::from_static("accept"));
        }
        if is_unchanged(asked, &etag, object.updated_at) {
            *response.status_mut() = StatusCode::NOT_MODIFIED;
            return Ok(response);
        }
        let line = {
            let mut lines = self.lines.lock().unwrap_or_else(|e| e.into_inner());
            let line = lines.entry(bucket.name.clone()).or_insert_with(|| {
                (
                    limits.max_concurrent,
                    Arc::new(tokio::sync::Semaphore::new(limits.max_concurrent)),
                )
            });
            if line.0 != limits.max_concurrent {
                *line = (
                    limits.max_concurrent,
                    Arc::new(tokio::sync::Semaphore::new(limits.max_concurrent)),
                );
            }
            line.1.clone()
        };
        let work = async {
            let _turn = line.acquire().await.map_err(Error::internal)?;
            self.made(object, wish, format, &mark).await
        };
        let bytes = tokio::time::timeout(Duration::from_secs(limits.timeout_seconds + 5), work)
            .await
            .map_err(|_| Error::unavailable("The picture took too long to make."))??;
        if bytes.len() as u64 > limits.max_output_bytes {
            return Err(Error::new(
                StatusCode::UNPROCESSABLE_ENTITY,
                "picture_too_large",
                "The picture came out larger than this bucket allows. Ask for a \
                 smaller one.",
            ));
        }
        response
            .headers_mut()
            .insert(header::CONTENT_LENGTH, HeaderValue::from(bytes.len()));
        if !how.head {
            *response.body_mut() = Body::from(bytes);
        }
        Ok(response)
    }

    /// The finished picture: from the cache, or made now and kept.
    ///
    /// `mark` names this transformation of the blob.
    async fn made(
        &self,
        object: &Object,
        wish: Transform,
        format: Format,
        mark: &str,
    ) -> Result<Vec<u8>> {
        let folder = self.kept(&object.blob);
        let place = folder.join(mark);
        if let Some(bytes) = read_cached(&place).await {
            return Ok(bytes);
        }
        let busy =
            || Error::unavailable("Too many pictures are being made. Try again in a moment.");
        let permit = tokio::time::timeout(
            Duration::from_secs(15),
            self.pictures.clone().acquire_owned(),
        )
        .await
        .map_err(|_| busy())?
        .map_err(|_| busy())?;
        // someone before us in the line may have wanted the same
        if let Some(bytes) = read_cached(&place).await {
            return Ok(bytes);
        }
        let mut source = Vec::with_capacity(object.size.clamp(0, MOST_BYTES) as usize);
        if object.size > 0 {
            let mut stream = self
                .store
                .get(&object.blob, 0, object.size as u64 - 1)
                .await?
                .ok_or_else(|| {
                    Error::internal(format!(
                        "the bytes of {}/{} are not in the store",
                        object.bucket, object.name
                    ))
                })?;
            while let Some(part) = stream.next().await {
                source.extend_from_slice(&part.map_err(Error::internal)?);
            }
        }
        // the work goes on when the one who asked leaves, and so does its place in the line
        let bytes = tokio::task::spawn_blocking(move || {
            let _permit = permit;
            render(source, &wish, format)
        })
        .await
        .map_err(|_| unreadable())??;
        let saved: std::io::Result<()> = async {
            fs::create_dir_all(&folder).await?;
            let new = folder.join(kernel::id());
            fs::write(&new, &bytes).await?;
            fs::rename(&new, &place).await
        }
        .await;
        if let Err(error) = saved {
            tracing::warn!(%error, "a picture could not be kept");
        }
        Ok(bytes)
    }
}

/// What `auto` gives a browser that does not take WebP.
fn without_webp(own: Format) -> Format {
    if own == Format::Webp {
        Format::Png
    } else {
        own
    }
}
