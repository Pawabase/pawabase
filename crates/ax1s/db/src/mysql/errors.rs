//! What an error of MySQL means.

use crate::{Error, error};
use mysql_async::Error as Fault;

/// The error of a query.
pub fn query(error: Fault) -> Error {
    let code = match &error {
        Fault::Server(server) => server.code,
        Fault::Io(_) => return error::unreachable(error),
        _ => return error::other(error),
    };
    match code {
        1062 | 1586 => error::unique(error),
        1216 | 1217 | 1451 | 1452 => error::foreign_key(error),
        1048 | 1364 | 1406 | 1264 | 3819 | 4025 => error::not_allowed(error),
        1205 | 1213 | 3572 => error::retry(error),
        1317 | 3024 => error::timeout().because(error),
        1040 | 1053 | 1203 => error::unreachable(error),
        _ => error::other(error),
    }
}

/// The error of connecting. A wrong password is a mistake in the settings, and says so.
pub fn connecting(error: Fault) -> Error {
    match &error {
        Fault::Server(server) if matches!(server.code, 1044 | 1045 | 1698) => {
            Error::internal("The database refused the user name or password.").because(error)
        }
        Fault::Server(server) if server.code == 1049 => {
            Error::internal("There is no database with this name.").because(error)
        }
        _ => error::unreachable(error),
    }
}
