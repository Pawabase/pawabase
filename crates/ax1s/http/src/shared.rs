//! What the app was given with `.with(…)`, found by its type.

use std::{
    any::{Any, TypeId, type_name},
    collections::HashMap,
};

#[derive(Default)]
pub(crate) struct Shared(HashMap<TypeId, Box<dyn Any + Send + Sync>>);

impl Shared {
    pub fn insert<T: Send + Sync + 'static>(&mut self, value: T) {
        self.0.insert(TypeId::of::<T>(), Box::new(value));
    }

    pub fn get<T: 'static>(&self) -> Option<&T> {
        self.0.get(&TypeId::of::<T>())?.downcast_ref()
    }

    pub fn has(&self, id: TypeId) -> bool {
        self.0.contains_key(&id)
    }
}

/// What the arguments of a handler need from the app. Checked when it starts.
#[derive(Default)]
pub struct Needs(pub(crate) Vec<(TypeId, &'static str)>);

impl Needs {
    /// The app has to be given a `T` with [`App::with`](crate::App::with).
    pub fn add<T: 'static>(&mut self) {
        self.0.push((TypeId::of::<T>(), type_name::<T>()));
    }
}

/// `Db` for `ax1s_db::db::Db`.
pub(crate) fn short(name: &str) -> &str {
    let start = name.split('<').next().unwrap_or(name).rfind("::").map_or(0, |i| i + 2);
    &name[start..]
}
