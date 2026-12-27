//! What the app shares.

use super::FromParts;
use crate::{Error, Result, context, shared::Needs};
use http::request::Parts;

/// Something the app shares. It is cloned, so share what is cheap to clone: a pool, or an `Arc`.
///
/// A route above which `#[get(…)]` stands does not need it: it takes `settings: Arc<Settings>`.
///
/// ```
/// use ax1s_http::{Axis, Use, get, options};
/// use std::sync::Arc;
///
/// struct Settings { name: String }
///
/// async fn name(Use(settings): Use<Arc<Settings>>) -> String {
///     settings.name.clone()
/// }
///
/// let app = Axis::new(options! {
///     routes: [get("/", name)],
///     share: [Arc::new(Settings { name: "Shop".into() })],
/// });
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
