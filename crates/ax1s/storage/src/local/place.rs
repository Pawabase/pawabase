//! Where a file is on the disk, and how it gets there.

use super::taken;
use crate::{backend::missing, file::sha256};
use ax1s_core::{Error, Id, Result};
use parking_lot::RwLock;
use serde::{Deserialize, Serialize};
use std::{
    fs, io as disk,
    path::{Path, PathBuf},
    time::UNIX_EPOCH,
};

/// Our own folder in the folder.
pub(super) const OWN: &str = ".ax1s";

pub(super) struct Place {
    pub root: PathBuf,
    /// Waits for the disk.
    pub sure: bool,
    /// Empty folders only go while nobody writes in them. Other programs are not held by it, and
    /// for them it is tried again.
    folders: RwLock<()>,
}

/// Which file it is: another one has another number, or another size or time.
#[derive(Debug, PartialEq, Serialize, Deserialize)]
pub(super) struct Stamp {
    size: u64,
    time: u128,
    number: u64,
}

impl Stamp {
    pub fn of(meta: &fs::Metadata) -> Self {
        let time = meta.modified().ok().and_then(|time| time.duration_since(UNIX_EPOCH).ok());
        #[cfg(unix)]
        let number = std::os::unix::fs::MetadataExt::ino(meta);
        #[cfg(not(unix))]
        let number = 0;
        Self { size: meta.len(), time: time.unwrap_or_default().as_nanos(), number }
    }
}

/// What the disk says, in our words.
pub(super) fn io<T>(result: disk::Result<T>) -> Result<T> {
    use disk::ErrorKind::{
        DirectoryNotEmpty, InvalidFilename, IsADirectory, NotADirectory, NotFound, StorageFull,
    };
    result.map_err(|error| match error.kind() {
        NotFound => missing().because(error),
        IsADirectory | NotADirectory | DirectoryNotEmpty => clash(),
        InvalidFilename => bad_name(),
        StorageFull => Error::unavailable("The disk is full.").because(error),
        _ => Error::from(error),
    })
}

fn clash() -> Error {
    Error::conflict("In a folder on a disk, a name is a file or a folder, and not both.")
        .code("name_taken")
}

fn bad_name() -> Error {
    Error::invalid("The disk cannot have a file with this name.").code("bad_name")
}

pub(super) fn remove(path: &Path) -> Result {
    match fs::remove_file(path) {
        Err(error) if error.kind() == disk::ErrorKind::NotFound => Ok(()),
        result => io(result),
    }
}

/// Whether the disk could take this part of a name for something else.
fn misread(part: &str) -> bool {
    if part.len() > 255 {
        return true;
    }
    if !cfg!(windows) {
        return false;
    }
    let stem = part.split('.').next().unwrap_or(part).trim_end().to_ascii_uppercase();
    let numbered = |name: &str| {
        stem.strip_prefix(name).is_some_and(|n| matches!(n, "¹" | "²" | "³") || n.len() == 1)
    };
    part.contains(['<', '>', ':', '"', '|', '?', '*', '~'])
        || part.ends_with(['.', ' '])
        || matches!(&*stem, "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$")
        || numbered("COM")
        || numbered("LPT")
}

/// Some disks do not tell large letters from small ones, nor all kinds of `s` from each other.
pub(super) fn is_own(part: &str) -> bool {
    part.get(..4).is_some_and(|start| start.eq_ignore_ascii_case(&OWN[..4]))
}

impl Place {
    pub fn new(root: PathBuf, sure: bool) -> Self {
        Self { root, sure, folders: RwLock::default() }
    }

    fn own(&self, folder: &str) -> PathBuf {
        self.root.join(OWN).join(folder)
    }

    /// Where uploads are.
    pub fn uploads(&self) -> PathBuf {
        self.own("uploads")
    }

    /// A new name for a file that nobody should see yet.
    pub fn temp(&self) -> PathBuf {
        let folder = self.own("new");
        // If it cannot be made, writing the file says why.
        let _ = fs::create_dir_all(&folder);
        folder.join(Id::new().to_string())
    }

    /// What is known about a file. Its name is not in the path, as names can be long.
    pub fn about(&self, name: &str) -> PathBuf {
        let sum = sha256(name.as_bytes());
        self.own("about").join(&sum[..2]).join(&sum[2..])
    }

    pub fn put_about(&self, name: &str, from: &Path) -> disk::Result<()> {
        let to = self.about(name);
        if let Some(folder) = to.parent() {
            fs::create_dir_all(folder)?;
        }
        fs::rename(from, to)
    }

    /// The path of a file, when nothing on the way leads out of the folder.
    fn path(&self, name: &str) -> Result<PathBuf> {
        let mut path = self.root.clone();
        let mut there = true;
        for (i, part) in name.split('/').enumerate() {
            if misread(part) || (i == 0 && is_own(part)) {
                return Err(bad_name());
            }
            path.push(part);
            // Below what does not exist, nothing does.
            there = there
                && match fs::symlink_metadata(&path) {
                    Ok(meta) if meta.is_symlink() => {
                        return Err(
                            Error::forbidden("This name leads somewhere else.").code("bad_name")
                        );
                    }
                    Ok(_) => true,
                    Err(_) => false,
                };
        }
        Ok(path)
    }

    /// The file, if there is one.
    pub fn find(&self, name: &str) -> Result<Option<(PathBuf, fs::Metadata)>> {
        let path = self.path(name)?;
        match fs::symlink_metadata(&path) {
            Ok(meta) if meta.is_file() => Ok(Some((path, meta))),
            Ok(_) => Ok(None),
            Err(error) => match error.kind() {
                disk::ErrorKind::NotFound | disk::ErrorKind::NotADirectory => Ok(None),
                _ => io(Err(error)),
            },
        }
    }

    /// Gives a finished file its name, at once.
    pub fn settle(&self, name: &str, from: &Path, only_new: bool) -> Result {
        let path = self.path(name)?;
        let folder = path.parent().unwrap_or(&self.root);
        let mut tries = 0;
        loop {
            let _lock = self.folders.read();
            let done = fs::create_dir_all(folder).and_then(|()| match only_new {
                // Unlike `rename`, this never takes the place of a file, also when another
                // program was quicker.
                true => fs::hard_link(from, &path),
                false => fs::rename(from, &path),
            });
            tries += 1;
            match done {
                Ok(()) => break,
                // The file is there, or a file stands where a folder has to be.
                Err(error) if error.kind() == disk::ErrorKind::AlreadyExists && path.is_file() => {
                    return Err(taken());
                }
                Err(_) if path.is_dir() || self.blocked(folder) => return Err(clash()),
                // Someone just removed the empty folder.
                Err(error)
                    if tries < 50
                        && matches!(
                            error.kind(),
                            disk::ErrorKind::NotFound
                                | disk::ErrorKind::AlreadyExists
                                | disk::ErrorKind::InvalidInput
                        ) => {}
                Err(error) => return io(Err(error)),
            }
        }
        if self.sure && cfg!(unix) {
            io(fs::File::open(folder).and_then(|folder| folder.sync_all()))?;
        }
        Ok(())
    }

    /// Whether a file stands on the way to this folder.
    fn blocked(&self, folder: &Path) -> bool {
        let mut way = folder.ancestors().take_while(|way| *way != self.root);
        way.any(|way| fs::symlink_metadata(way).is_ok_and(|meta| !meta.is_dir()))
    }

    /// Removes the folders of a file that are empty now, as there are no empty ones in S3.
    pub fn tidy(&self, name: &str) {
        if !name.contains('/') {
            return;
        }
        let _lock = self.folders.write();
        let mut folder = name;
        while let Some((parent, _)) = folder.rsplit_once('/') {
            if fs::remove_dir(self.root.join(parent)).is_err() {
                return;
            }
            folder = parent;
        }
    }
}
