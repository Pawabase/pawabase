//! Files in memory.

use crate::{
    Backend, File, How, Info, Page, Part, Unfinished,
    backend::{Answer, Ask, Listing, bad_range, changed, exists, missing, not_modified},
    file::sha256,
};
use ax1s_core::{Error, Id, Result};
use bytes::{Bytes, BytesMut};
use parking_lot::RwLock;
use std::{
    collections::{BTreeMap, HashMap},
    ops::Bound,
    time::SystemTime,
};

/// The most that all files together can have.
const MOST: u64 = 1 << 30;

#[derive(Default)]
pub(crate) struct Memory(RwLock<Inside>);

#[derive(Default)]
struct Inside {
    files: BTreeMap<String, (Info, Bytes)>,
    uploads: HashMap<String, Going>,
    size: u64,
}

struct Going {
    name: String,
    how: How,
    started: SystemTime,
    parts: BTreeMap<u32, (Part, Bytes)>,
}

/// What goes in and out of the total.
impl Inside {
    fn take(&mut self, more: usize) -> Result {
        if self.size + more as u64 > MOST {
            return Err(Error::unavailable("The storage in memory is full: it takes 1 GB."));
        }
        self.size += more as u64;
        Ok(())
    }

    fn keep(&mut self, name: &str, bytes: Bytes, etag: String, how: &How) -> Result<Info> {
        allowed(self.files.get(name).map(|(info, _)| info), how)?;
        self.take(bytes.len())?;
        let info = Info::new(name, bytes.len() as u64, etag).with(how);
        if let Some((_, old)) = self.files.insert(name.into(), (info.clone(), bytes)) {
            self.size -= old.len() as u64;
        }
        Ok(info)
    }

    fn upload(&mut self, name: &str, id: &str) -> Result<&mut Going> {
        self.uploads.get_mut(id).filter(|going| going.name == name).ok_or_else(no_upload)
    }

    fn cancel(&mut self, name: &str, id: &str) {
        if self.upload(name, id).is_ok()
            && let Some(going) = self.uploads.remove(id)
        {
            self.size -= going.parts.values().map(|(_, bytes)| bytes.len() as u64).sum::<u64>();
        }
    }
}

pub(crate) fn no_upload() -> Error {
    Error::not_found("There is no such upload.").code("no_upload")
}

/// Whether a file can be written over what is there.
pub(crate) fn allowed(there: Option<&Info>, how: &How) -> Result {
    if how.only_new && there.is_some() {
        return Err(exists());
    }
    match &how.only_if {
        Some(etag) if there.is_none_or(|info| info.etag != *etag) => Err(changed()),
        _ => Ok(()),
    }
}

/// Which bytes are wanted, if any.
pub(crate) fn wanted(info: &Info, ask: &Ask) -> Result<std::ops::Range<u64>> {
    if ask.only_if.as_ref().is_some_and(|etag| *etag != info.etag) {
        return Err(changed());
    }
    if ask.unless.as_ref() == Some(&info.etag) {
        return Err(not_modified());
    }
    match ask.range {
        Some(range) => range.within(info.size).ok_or_else(bad_range),
        None => Ok(0..info.size),
    }
}

/// The parts, when none is missing and all but the last are as large as they should be.
pub(crate) fn whole(parts: &[Part], own: &[Part]) -> Result {
    let good = !parts.is_empty() && parts == own && (1..).zip(own).all(|(n, p)| p.number == n);
    if good { Ok(()) } else { Err(Error::conflict("Parts are missing.").code("parts_missing")) }
}

/// An etag for a file in parts.
pub(crate) fn etag_of(parts: &[Part]) -> String {
    let all: String = parts.iter().map(|part| part.etag.as_str()).collect();
    format!("{}-{}", &sha256(all.as_bytes())[..32], parts.len())
}

fn done<'a, T: Send + 'a>(result: Result<T>) -> Answer<'a, T> {
    Box::pin(std::future::ready(result))
}

impl Backend for Memory {
    fn put<'a>(&'a self, name: &'a str, bytes: Bytes, how: &'a How) -> Answer<'a, Info> {
        let sum = how.sha256.clone().unwrap_or_else(|| sha256(&bytes));
        done(self.0.write().keep(name, bytes, sum[..32].into(), how))
    }

    fn read<'a>(&'a self, name: &'a str, ask: &'a Ask) -> Answer<'a, File> {
        done((|| {
            let inside = self.0.read();
            let (info, bytes) = inside.files.get(name).ok_or_else(missing)?;
            let range = wanted(info, ask)?;
            let bytes = bytes.slice(range.start as usize..range.end as usize);
            Ok(File::of_bytes(info.clone(), range, bytes))
        })())
    }

    fn info<'a>(&'a self, name: &'a str) -> Answer<'a, Info> {
        let info = self.0.read().files.get(name).map(|(info, _)| info.clone());
        done(info.ok_or_else(missing))
    }

    fn remove<'a>(&'a self, names: &'a [String]) -> Answer<'a> {
        let mut inside = self.0.write();
        for name in names {
            if let Some((_, bytes)) = inside.files.remove(name) {
                inside.size -= bytes.len() as u64;
            }
        }
        done(Ok(()))
    }

    fn copy<'a>(&'a self, from: &'a str, to: &'a str, only_new: bool) -> Answer<'a> {
        let mut inside = self.0.write();
        let Some((info, bytes)) = inside.files.get(from).cloned() else {
            return done(Err(missing()));
        };
        let how = How {
            content_type: info.content_type,
            cache_control: info.cache_control,
            metadata: info.metadata,
            sha256: info.sha256,
            only_new,
            only_if: None,
        };
        done(inside.keep(to, bytes, info.etag, &how).map(|_| ()))
    }

    fn list<'a>(&'a self, listing: &'a Listing) -> Answer<'a, Page> {
        let inside = self.0.read();
        let Listing { prefix, folders, after, limit } = listing;
        let mut page = Page::default();
        let mut from = match after {
            Some(after) if after >= prefix => Bound::Excluded(after.clone()),
            _ => Bound::Included(prefix.clone()),
        };
        // After a folder come the names that are not in it.
        if let (Some(after), true) = (after, folders)
            && after.ends_with('/')
        {
            from = Bound::Included(format!("{after}{}", char::MAX));
        }
        let mut last = String::new();
        while let Some((name, (info, _))) = inside.files.range((from, Bound::Unbounded)).next() {
            let Some(rest) = name.strip_prefix(prefix.as_str()) else { break };
            if page.files.len() + page.folders.len() == *limit {
                page.next = Some(last);
                break;
            }
            match rest.find('/').filter(|_| *folders) {
                Some(end) => {
                    last = name[..=prefix.len() + end].into();
                    page.folders.push(last.clone());
                    from = Bound::Included(format!("{last}{}", char::MAX));
                }
                None => {
                    last.clone_from(name);
                    let short = Info::new(name.clone(), info.size, info.etag.clone());
                    page.files.push(Info { modified: info.modified, ..short });
                    from = Bound::Excluded(name.clone());
                }
            }
        }
        done(Ok(page))
    }

    fn start<'a>(&'a self, name: &'a str, how: &'a How, _: u64) -> Answer<'a, String> {
        let id = Id::new().to_string();
        let parts = BTreeMap::new();
        let going =
            Going { name: name.into(), how: how.clone(), started: SystemTime::now(), parts };
        self.0.write().uploads.insert(id.clone(), going);
        done(Ok(id))
    }

    fn part<'a>(&'a self, name: &'a str, id: &'a str, number: u32, b: Bytes) -> Answer<'a, Part> {
        let part = Part { number, size: b.len() as u64, etag: sha256(&b)[..32].into() };
        done((|| {
            let mut inside = self.0.write();
            inside.upload(name, id)?;
            inside.take(b.len())?;
            let old = inside.upload(name, id)?.parts.insert(number, (part.clone(), b));
            inside.size -= old.map_or(0, |(_, bytes)| bytes.len() as u64);
            Ok(part)
        })())
    }

    fn parts<'a>(&'a self, name: &'a str, id: &'a str) -> Answer<'a, Vec<Part>> {
        let mut inside = self.0.write();
        let parts = inside.upload(name, id);
        done(parts.map(|going| going.parts.values().map(|(part, _)| part.clone()).collect()))
    }

    fn finish<'a>(
        &'a self,
        name: &'a str,
        id: &'a str,
        parts: &'a [Part],
        how: &'a How,
    ) -> Answer<'a, Info> {
        done((|| {
            let mut inside = self.0.write();
            let going = inside.upload(name, id)?;
            let own: Vec<Part> = going.parts.values().map(|(part, _)| part.clone()).collect();
            whole(parts, &own)?;
            let mut all = BytesMut::with_capacity(own.iter().map(|p| p.size as usize).sum());
            for (_, bytes) in going.parts.values() {
                all.extend_from_slice(bytes);
            }
            let how =
                How { only_new: how.only_new, only_if: how.only_if.clone(), ..going.how.clone() };
            allowed(inside.files.get(name).map(|(info, _)| info), &how)?;
            inside.cancel(name, id);
            inside.keep(name, all.freeze(), etag_of(&own), &how)
        })())
    }

    fn cancel<'a>(&'a self, name: &'a str, id: &'a str) -> Answer<'a> {
        self.0.write().cancel(name, id);
        done(Ok(()))
    }

    fn unfinished<'a>(&'a self, prefix: &'a str) -> Answer<'a, Vec<Unfinished>> {
        let inside = self.0.read();
        let of = inside.uploads.iter().filter(|(_, going)| going.name.starts_with(prefix));
        let one = |(id, going): (&String, &Going)| Unfinished {
            name: going.name.clone(),
            id: id.clone(),
            started: going.started,
        };
        done(Ok(of.map(one).collect()))
    }
}
