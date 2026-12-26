//! What an error of SQLite means.

use crate::{Error, error};
use rusqlite::{ErrorCode, ffi};

pub fn query(error: rusqlite::Error) -> Error {
    let Some(code) = error.sqlite_error().copied() else {
        return error::other(error);
    };
    match code.extended_code.get() {
        ffi::SQLITE_CONSTRAINT_UNIQUE
        | ffi::SQLITE_CONSTRAINT_PRIMARYKEY
        | ffi::SQLITE_CONSTRAINT_ROWID => return error::unique(error),
        ffi::SQLITE_CONSTRAINT_FOREIGNKEY => return error::foreign_key(error),
        ffi::SQLITE_CONSTRAINT_NOTNULL | ffi::SQLITE_CONSTRAINT_CHECK => {
            return error::not_allowed(error);
        }
        _ => {}
    }
    match code.code {
        ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked => error::retry(error),
        ErrorCode::OperationInterrupted => error::timeout().because(error),
        ErrorCode::CannotOpen | ErrorCode::DiskFull | ErrorCode::SystemIoFailure => {
            error::unreachable(error)
        }
        _ => error::other(error),
    }
}
