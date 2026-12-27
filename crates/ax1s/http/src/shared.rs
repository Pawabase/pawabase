//! What the app was given to share, found by its type.

use http::Method;
use std::{
    any::{Any, TypeId, type_name},
    collections::HashMap,
    sync::Arc,
};

#[derive(Clone, Default)]
pub(crate) struct Shared {
    values: HashMap<TypeId, Arc<dyn Any + Send + Sync>>,
    /// Two values of one type: a mistake that is told when the app starts.
    pub twice: Option<&'static str>,
}

impl Shared {
    pub fn insert<T: Send + Sync + 'static>(&mut self, value: T) {
        if self.values.insert(TypeId::of::<T>(), Arc::new(value)).is_some() {
            self.twice = Some(type_name::<T>());
        }
    }

    pub fn join(&mut self, other: Self) {
        self.twice = self.twice.or(other.twice);
        for (id, value) in other.values {
            if self.values.insert(id, value).is_some() {
                self.twice.get_or_insert("one that is in two of `with`");
            }
        }
    }

    pub fn get<T: 'static>(&self) -> Option<&T> {
        self.values.get(&TypeId::of::<T>())?.downcast_ref()
    }

    pub fn has(&self, id: TypeId) -> bool {
        self.values.contains_key(&id)
    }
}

/// What the arguments of a handler need from the app. Checked when it starts.
#[derive(Clone, Default)]
pub struct Needs {
    pub(crate) list: Vec<Need>,
    /// How many arguments take the body.
    pub(crate) bodies: usize,
    has_body: bool,
}

#[derive(Clone, Copy)]
pub(crate) struct Need {
    pub id: TypeId,
    pub name: &'static str,
    /// Nobody said that it is shared: it may be a struct that lacks `#[derive(Input)]`.
    pub guessed: bool,
}

impl Needs {
    /// For a route with this method.
    #[doc(hidden)]
    pub fn of(method: &Method) -> Self {
        Self { has_body: has_body(method), ..Self::default() }
    }

    /// The app has to `share` a `T`.
    pub fn add<T: 'static>(&mut self) {
        self.push::<T>(false);
    }

    pub(crate) fn push<T: 'static>(&mut self, guessed: bool) {
        self.list.push(Need { id: TypeId::of::<T>(), name: type_name::<T>(), guessed });
    }

    /// An `Input`, which is in the body when there is one.
    pub(crate) fn input(&mut self) {
        self.bodies += usize::from(self.has_body);
    }
}

/// Whether what is sent with this method stands in the body, and not after the `?`.
pub(crate) fn has_body(method: &Method) -> bool {
    !matches!(*method, Method::GET | Method::HEAD | Method::DELETE)
}

/// `Db` for `ax1s_db::db::Db`.
pub(crate) fn short(name: &str) -> &str {
    let start = name.split('<').next().unwrap_or(name).rfind("::").map_or(0, |i| i + 2);
    &name[start..]
}
