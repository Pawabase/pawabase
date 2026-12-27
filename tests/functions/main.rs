//! The whole part, with a real database, the real functions process and real esbuild: `ESBUILD=/path/to/esbuild cargo test -p pawabase-functions`.

mod calling;
mod deploying;
mod queue;
mod sandbox;
mod webhooks;
mod world;
