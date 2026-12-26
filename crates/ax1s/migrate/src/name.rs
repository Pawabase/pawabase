//! What the name of a file says: `0003_index.postgres.sql`.

use ax1s_core::{Error, Result};
use ax1s_db::Engine;

/// Longer names would not fit in the table.
const LONGEST: usize = 200;

/// A file name, taken apart.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct FileName {
    pub(crate) number: i64,
    /// `index`, without the number, the engine and the ending.
    pub(crate) name: String,
    /// The only engine it is for. `None` when it is for all that have no file of their own.
    pub(crate) engine: Option<Engine>,
}

/// Takes a name apart. The macro has the same rules, so that a wrong name does not compile.
pub(crate) fn parse(file: &str) -> Result<FileName> {
    read(file).ok_or_else(|| {
        Error::invalid(format!(
            "{file:?} is not a name for a migration. Write it as \"0001_users.sql\", or \
             \"0001_users.postgres.sql\" (.mysql.sql, .sqlite.sql) for one engine."
        ))
    })
}

fn read(file: &str) -> Option<FileName> {
    let stem = file.strip_suffix(".sql")?;
    let (stem, engine) = match stem.split_once('.') {
        None => (stem, None),
        Some((stem, "postgres")) => (stem, Some(Engine::Postgres)),
        Some((stem, "mysql")) => (stem, Some(Engine::MySql)),
        Some((stem, "sqlite")) => (stem, Some(Engine::Sqlite)),
        Some(_) => return None,
    };
    let (number, name) = stem.split_once('_')?;
    let digits = !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit());
    let letters = name
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'));
    if !digits || name.is_empty() || name.len() > LONGEST || !letters {
        return None;
    }
    // Zero is what `to` takes for "before the first one".
    let number = number.parse().ok().filter(|number| *number > 0)?;
    Some(FileName {
        number,
        name: name.to_owned(),
        engine,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_are_taken_apart_or_refused() {
        let name = parse("0003_index.postgres.sql").unwrap();
        assert_eq!((name.number, name.name.as_str()), (3, "index"));
        assert_eq!(name.engine, Some(Engine::Postgres));
        assert_eq!(
            parse("20261227103000_add-a_b.sql").unwrap().number,
            20_261_227_103_000
        );
        for wrong in [
            "users.sql",
            "0001.sql",
            "0001_.sql",
            "1-users.sql",
            "0000_a.sql",
            "0001_a.oracle.sql",
            "0001_a.b.sqlite.sql",
            "0001_a.txt",
            "+1_a.sql",
            "_a.sql",
            "0001_a b.sql",
            "0001_é.sql",
            "99999999999999999999_a.sql",
            "0001_a.SQL",
        ] {
            assert!(parse(wrong).is_err(), "{wrong}");
        }
    }
}
