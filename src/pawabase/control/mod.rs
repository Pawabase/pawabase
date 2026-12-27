//! The project itself: its keys, settings, logs, numbers, and what was changed by whom.
//!
//! | Module        | What it does                                            |
//! |---------------|---------------------------------------------------------|
//! | `routes`      | `/control/v1`                                           |
//! | `store`       | The SQL behind those routes                             |
//! | `request_log` | Writes down requests, their counts and what went wrong  |
//! | `metrics`     | Memory, processor and Postgres numbers, and unusual behaviour |

pub mod metrics;
pub mod request_log;
pub mod routes;
pub mod store;
