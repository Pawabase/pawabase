//! What the app was given.

use super::FromParts;
use crate::{Error, Result, context, shared::Needs};
use http::request::Parts;

/// Something given to the app with [`App::with`](crate::App::with). It is cloned, so give the app
/// things that are cheap to clone: a pool, or an `Arc`.
///
/// ```
/// use ax1s_http::{App, Use};
/// use std::sync::Arc;
///
/// struct Settings { name: String }
///
/// async fn name(Use(settings): Use<Arc<Settings>>) -> String {
///     settings.name.clone()
/// }
///
/// let app = App::new().with(Arc::new(Settings { name: "Shop".into() })).get("/", name);
/// ```
#[derive(Debug, Clone, Copy)]
pub struct Use<T>(pub T);

impl<T: Clone + Send + Sync + 'static> FromParts for Use<T> {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let shared = context::of(parts).and_then(|context| context.shared.get::<T>());
        // The app checked this when it started.
        shared.cloned().map(Use).ok_or_else(|| Error::internal("The app was not given this."))
    }

    fn needs(needs: &mut Needs) {
        needs.add::<T>();
    }
}
