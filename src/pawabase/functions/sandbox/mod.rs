//! Spin, inside our own program.
//!
//! Every call of a function gets a sandbox of its own, made for that call and thrown away after it.
//!
//! One component (`runner.wasm`, made from the folder `runners/javascript/`) runs every function. A call brings
//! the function's code with it, so deploying needs no restart and one function never sees another's
//! code or values.
//!
//! What a function asks of the project (`http://pawabase.internal/...`) never touches the network:
//! a [`Host`] answers it here.
//!
//! ```no_run
//! # use std::{path::Path, sync::Arc};
//! # use crate::functions::sandbox::{Host, Limits, Sandbox, pack};
//! # async fn example(host: Arc<dyn Host>) -> anyhow::Result<()> {
//! let sandbox = Sandbox::load(
//!     Path::new("runners/javascript/runner.wasm"),
//!     Path::new("data/compiled"),
//!     Limits::default(),
//! )
//! .await?;
//! let head = serde_json::json!({});
//! let answer = sandbox.call(pack(&head, "module.exports = () => 1", b""), None, host).await;
//! # Ok(())
//! # }
//! ```

mod factors;
mod host;
mod limits;
mod loader;
mod packing;
mod pool;
mod sandbox;

pub use host::{Host, INTERNAL};
pub use limits::{Failure, Limits};
pub use packing::pack;
pub use sandbox::Sandbox;
