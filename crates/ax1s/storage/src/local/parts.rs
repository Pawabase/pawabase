//! Files that come in parts. Every part goes to its place in one file, so that nothing is copied
//! when the last one is there.

use super::{Inner, Temp, place::io};
use crate::{
    How, Info, Part, Unfinished,
    file::sha256,
    memory::{etag_of, no_upload, whole},
};
use ax1s_core::{Error, Id, Result};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{Seek, SeekFrom, Write},
    path::PathBuf,
    time::SystemTime,
};

#[derive(Serialize, Deserialize)]
struct Going {
    name: String,
    how: How,
    part_size: u64,
}

impl Inner {
    /// The folder of an upload, and what was said when it began.
    fn upload(&self, name: &str, id: &str) -> Result<(PathBuf, Going)> {
        // It comes from outside, and must not lead anywhere.
        let id: Id = id.parse().map_err(|_| no_upload())?;
        let folder = self.place.uploads().join(id.to_string());
        let going = fs::read(folder.join("going")).map_err(|_| no_upload())?;
        let going: Going = serde_json::from_slice(&going)?;
        if going.name != name {
            return Err(no_upload());
        }
        Ok((folder, going))
    }

    pub(super) fn start(&self, name: String, how: How, part_size: u64) -> Result<String> {
        self.place.find(&name)?;
        let id = Id::new().to_string();
        let folder = self.place.uploads().join(&id);
        io(fs::create_dir_all(&folder))?;
        io(fs::File::create_new(folder.join("data")))?;
        let going = serde_json::to_vec(&Going { name, how, part_size })?;
        io(fs::write(folder.join("going"), going))?;
        Ok(id)
    }

    pub(super) fn part(&self, name: &str, id: &str, number: u32, bytes: &[u8]) -> Result<Part> {
        let (size, sum) = (bytes.len() as u64, sha256(bytes));
        // Whoever finishes waits for it, and after that there is no upload any more.
        let _lock = self.lock(id).read();
        let (folder, going) = self.upload(name, id)?;
        if number == 0 || size > going.part_size {
            return Err(Error::invalid("This part does not fit."));
        }
        let mut file = io(fs::File::options().write(true).open(folder.join("data")))?;
        io(file.seek(SeekFrom::Start(u64::from(number - 1) * going.part_size)))?;
        io(file.write_all(bytes))?;
        let part = Part { number, size, etag: sum[..32].into() };
        let temp = Temp(self.place.temp());
        io(fs::write(&temp.0, serde_json::to_vec(&part)?))?;
        io(fs::rename(&temp.0, folder.join(format!("part-{number}"))))?;
        Ok(part)
    }

    pub(super) fn parts(&self, name: &str, id: &str) -> Result<Vec<Part>> {
        let (folder, _) = self.upload(name, id)?;
        let mut parts = Vec::new();
        for entry in io(fs::read_dir(folder))? {
            let entry = io(entry)?;
            if entry.file_name().to_string_lossy().starts_with("part-") {
                parts.push(serde_json::from_slice::<Part>(&io(fs::read(entry.path()))?)?);
            }
        }
        parts.sort_by_key(|part| part.number);
        Ok(parts)
    }

    pub(super) fn finish(&self, name: &str, id: &str, parts: &[Part], how: How) -> Result<Info> {
        let (folder, temp, how) = {
            let _lock = self.lock(id).write();
            let (folder, going) = self.upload(name, id)?;
            whole(parts, &self.parts(name, id)?)?;
            let (_, before) = parts.split_last().expect("there is at least one");
            if before.iter().any(|part| part.size != going.part_size) {
                return Err(Error::conflict("Parts are missing.").code("parts_missing"));
            }
            let size = parts.iter().map(|part| part.size).sum();
            let data = io(fs::File::options().write(true).open(folder.join("data")))?;
            io(data.set_len(size))?;
            let how = How { only_new: how.only_new, only_if: how.only_if, ..going.how };
            // From here on, no part can be written.
            let temp = Temp(self.place.temp());
            io(fs::rename(folder.join("data"), &temp.0))?;
            (folder, temp, how)
        };
        // Two locks at once could wait for each other.
        let info = self.place(name, temp, etag_of(parts), &how);
        io(fs::remove_dir_all(folder))?;
        info
    }

    pub(super) fn cancel(&self, name: &str, id: &str) -> Result {
        let _lock = self.lock(id).write();
        match self.upload(name, id) {
            Ok((folder, _)) => io(fs::remove_dir_all(folder)),
            Err(error) if error.code_str() == "no_upload" => Ok(()),
            Err(error) => Err(error),
        }
    }

    pub(super) fn unfinished(&self, prefix: &str) -> Result<Vec<Unfinished>> {
        let Ok(entries) = fs::read_dir(self.place.uploads()) else { return Ok(Vec::new()) };
        let mut all = Vec::new();
        for entry in entries.flatten() {
            let Ok(id) = entry.file_name().into_string() else { continue };
            let going = fs::read(entry.path().join("going")).ok();
            let going = going.and_then(|text| serde_json::from_slice::<Going>(&text).ok());
            let Some(going) = going.filter(|going| going.name.starts_with(prefix)) else {
                continue;
            };
            let started = entry.path().join("going").metadata().and_then(|meta| meta.modified());
            let started = started.unwrap_or_else(|_| SystemTime::now());
            all.push(Unfinished { name: going.name, id, started });
        }
        Ok(all)
    }
}
