//! Writing the log to the database, and letting go of what is old.

mod dimensions;
mod errors;
mod lines;
mod requests;
mod tidy;

pub use dimensions::dimensions;
pub use errors::errors;
pub use lines::lines;
pub use requests::requests;
pub use tidy::tidy;

/// One column of `rows`, as Postgres takes it: many rows are sent as one array for each column,
/// which is one statement however many there are.
macro_rules! column {
    ($rows:expr, $value:expr) => {
        $rows.iter().map($value).collect::<Vec<_>>()
    };
}
use column;
