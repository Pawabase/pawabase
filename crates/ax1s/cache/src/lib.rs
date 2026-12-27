//! A cache in memory, Redis or a database, that loads each missing value once.
//!
//! [`Cache`] keeps anything `serde` can write, and is used the same way wherever it keeps it:
//!
//! ```
//! # #[tokio::main(flavor = "current_thread")] async fn main() -> ax1s_core::Result {
//! use ax1s_cache::Cache;
//!
//! let cache = Cache::memory(10_000).ttl("5m");
//!
//! cache.set("user:42", "Ada").await?;
//! let name: Option<String> = cache.get("user:42").await?;
//! assert_eq!(name.as_deref(), Some("Ada"));
//!
//! // Load what is missing. A hundred that ask at once load it one time.
//! let name = cache.get_or("user:43", async || Ok("Grace".to_string())).await?;
//! assert_eq!(name, "Grace");
//! # Ok(()) }
//! ```
//!
//! [`Memory`] is the quickest: values of one type, in this process, without any `await`.

mod cache;
mod flights;
mod load;
mod lock;
mod memory;
mod ops;
mod shared;
mod store;
mod stores;
mod text;

pub use cache::Cache;
pub use memory::{Memory, MemoryStats};
pub use shared::Stats;
pub use store::{Answer, Item, Store};
