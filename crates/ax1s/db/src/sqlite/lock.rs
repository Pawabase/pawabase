//! Named locks. For a file, a small file beside it that the operating system locks, so that other
//! programs see it too. In memory, a list of names.

use crate::{Error, Later, Result, engine::Held};
use parking_lot::Mutex;
use std::{
    collections::HashSet,
    fs::{File, TryLockError},
    hash::{DefaultHasher, Hash, Hasher},
    path::PathBuf,
    sync::Arc,
};

pub enum Locks {
    Memory(Arc<Mutex<HashSet<String>>>),
    File(PathBuf),
}

impl Locks {
    pub fn memory() -> Self {
        Self::Memory(Arc::default())
    }

    pub fn file(database: PathBuf) -> Self {
        Self::File(database)
    }

    pub fn take(&self, name: &str) -> Result<Option<Box<dyn Held>>> {
        match self {
            Locks::Memory(names) => {
                let free = names.lock().insert(name.to_owned());
                Ok(free
                    .then(|| Box::new(Name { name: name.to_owned(), names: names.clone() }) as _))
            }
            Locks::File(database) => {
                let mut hasher = DefaultHasher::new();
                name.hash(&mut hasher);
                let mut path = database.clone().into_os_string();
                path.push(format!("-lock-{:016x}", hasher.finish()));
                let file = File::create(path)?;
                match file.try_lock() {
                    Ok(()) => Ok(Some(Box::new(OnDisk(file)))),
                    Err(TryLockError::WouldBlock) => Ok(None),
                    Err(TryLockError::Error(error)) => Err(Error::from(error)),
                }
            }
        }
    }
}

struct Name {
    name: String,
    names: Arc<Mutex<HashSet<String>>>,
}

impl Drop for Name {
    fn drop(&mut self) {
        self.names.lock().remove(&self.name);
    }
}

impl Held for Name {
    fn release(self: Box<Self>) -> Later<'static, ()> {
        Box::pin(async { Ok(()) })
    }
}

struct OnDisk(File);

impl Held for OnDisk {
    fn release(self: Box<Self>) -> Later<'static, ()> {
        Box::pin(async move { Ok(self.0.unlock()?) })
    }
}
