//! Going through folders in the order that S3 has.

use super::{
    Inner,
    place::{io, is_own},
};
use crate::{Page, backend::Listing};
use ax1s_core::Result;
use std::{fs, path::Path};

impl Inner {
    pub(super) fn list(&self, listing: &Listing) -> Result<Page> {
        let mut page = Page::default();
        // What is before the last `/` of the prefix is one folder.
        let start = listing.prefix.rfind('/').map_or("", |end| &listing.prefix[..=end]);
        let folder = self.place.root.join(start);
        // The way there can be no other way out.
        if !start.is_empty() && self.place.find(start.trim_end_matches('/')).is_err() {
            return Ok(page);
        }
        self.walk(&folder, start, listing, &mut page)?;
        Ok(page)
    }

    /// Says whether the page is full.
    fn walk(&self, folder: &Path, start: &str, listing: &Listing, page: &mut Page) -> Result<bool> {
        let Listing { prefix, folders, after, limit } = listing;
        let entries = match fs::read_dir(folder) {
            Ok(entries) => entries,
            Err(_) if !folder.is_dir() => return Ok(false),
            Err(error) => return io(Err(error)),
        };
        let mut names = Vec::new();
        for entry in entries {
            let entry = io(entry)?;
            // What we cannot name was not written here.
            let Ok(name) = entry.file_name().into_string() else { continue };
            let Ok(kind) = entry.file_type() else { continue };
            if start.is_empty() && is_own(&name) {
                continue;
            }
            // With its `/`, a folder stands where its files belong.
            match (kind.is_dir(), kind.is_file()) {
                (true, _) => names.push((format!("{start}{name}/"), name)),
                (_, true) => names.push((format!("{start}{name}"), name)),
                _ => {}
            }
        }
        names.sort_unstable();
        let after = after.as_deref().unwrap_or_default();
        for (full, name) in names {
            if !full.starts_with(prefix.as_str()) {
                continue;
            }
            let is_folder = full.ends_with('/');
            if *after >= *full && !(is_folder && !folders && after.starts_with(&full)) {
                continue;
            }
            if is_folder && !folders {
                if self.walk(&folder.join(name), &full, listing, page)? {
                    return Ok(true);
                }
                continue;
            }
            if page.files.len() + page.folders.len() == *limit {
                // The last one that is on it.
                let file = page.files.last().map(|info| info.name.as_str());
                page.next = file.max(page.folders.last().map(String::as_str)).map(Into::into);
                return Ok(true);
            }
            if is_folder {
                page.folders.push(full);
                continue;
            }
            // It may be gone by now.
            if let Ok(mut info) = self.info(&full) {
                info.content_type = None;
                info.cache_control = None;
                info.metadata.clear();
                info.sha256 = None;
                page.files.push(info);
            }
        }
        Ok(false)
    }
}
