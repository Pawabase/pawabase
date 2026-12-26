//! Deciding what may run, before anything does.

use crate::{
    name::{self, FileName},
    split::{Script, Statement, at, split},
    table::Record,
};
use ax1s_core::{Error, Result};
use ax1s_db::Engine;
use sha2::{Digest, Sha256};
use std::{borrow::Cow, collections::BTreeMap};

/// A file for this engine, read and ready.
#[derive(Debug)]
pub(crate) struct Migration {
    pub(crate) number: i64,
    pub(crate) file: String,
    /// Of what comes before `-- down`, so that the way back can still be improved.
    pub(crate) checksum: String,
    pub(crate) script: Script,
}

#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct Rules {
    pub(crate) allow_missing: bool,
    pub(crate) any_order: bool,
}

type File = (String, Cow<'static, str>);

/// Reads the files for one engine, in order.
pub(crate) fn read(files: &[File], engine: Engine) -> Result<Vec<Migration>> {
    let mut chosen: BTreeMap<i64, (FileName, &File)> = BTreeMap::new();
    let mut seen: BTreeMap<i64, Vec<(FileName, &str)>> = BTreeMap::new();
    for file in files {
        let name = name::parse(&file.0)?;
        let others = seen.entry(name.number).or_default();
        // One number may have a file for all and one for each engine, all with the same name.
        if let Some((_, other)) = others
            .iter()
            .find(|(other, _)| other.engine == name.engine || other.name != name.name)
        {
            return Err(Error::invalid(format!(
                "{other:?} and {:?} have the same number.",
                file.0
            )));
        }
        others.push((name.clone(), &file.0));
        let better = name.engine == Some(engine)
            || (name.engine.is_none() && !chosen.contains_key(&name.number));
        if better {
            chosen.insert(name.number, (name, file));
        }
    }
    chosen
        .into_values()
        .map(|(name, file)| migration(name.number, file, engine))
        .collect()
}

fn migration(number: i64, (file, text): &File, engine: Engine) -> Result<Migration> {
    // Git may write other line ends on another machine.
    let text = text
        .strip_prefix('\u{feff}')
        .unwrap_or(text)
        .replace("\r\n", "\n");
    let wrong = |error: Error| Error::invalid(format!("{file}, {error}"));
    let script = split(&text, engine).map_err(wrong)?;
    if !script.no_transaction {
        let mut statements = script.up.iter().chain(script.down.iter().flatten());
        if let Some(own) = statements.find(|statement| is_transaction(statement)) {
            return Err(wrong(at(
                own.line,
                "the file runs in a transaction already. Leave this out, or write \
                 `-- no transaction` at the top.",
            )));
        }
    }
    let up = &text[..script.down_at.unwrap_or(text.len())];
    let checksum = Sha256::digest(up.trim())
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    Ok(Migration {
        number,
        file: file.clone(),
        checksum,
        script,
    })
}

fn is_transaction(statement: &Statement) -> bool {
    let words: Vec<String> = statement
        .sql
        .split_whitespace()
        .take(3)
        .map(str::to_ascii_lowercase)
        .collect();
    match words.first().map(String::as_str) {
        Some("begin" | "commit" | "end" | "abort") => true,
        Some("start") => words.get(1).is_some_and(|word| word == "transaction"),
        // Back to a savepoint is fine.
        Some("rollback") => !words.iter().any(|word| word == "to"),
        _ => false,
    }
}

/// Refuses to go on after something that stopped halfway.
pub(crate) fn finished(records: &[Record]) -> Result {
    let Some(record) = records.iter().find(|record| record.took_ms.is_none()) else {
        return Ok(());
    };
    let Record { name, number, .. } = record;
    Err(Error::conflict(format!(
        "{name} did not finish, so the database may have only a part of it. Look at what is there \
         and put it right by hand. Then say `mark_done(&db, {number})` if all of it is there, or \
         `mark_not_run(&db, {number})` if none of it is."
    ))
    .code("migration_unfinished"))
}

/// Refuses files that are not what ran.
pub(crate) fn check(files: &[Migration], records: &[Record], target: i64, rules: Rules) -> Result {
    let newest = files.last().map_or(0, |file| file.number);
    let find = |number: i64| files.iter().find(|file| file.number == number);

    let changed: Vec<&str> = records
        .iter()
        .filter_map(|record| find(record.number).filter(|file| file.checksum != record.checksum))
        .map(|file| file.file.as_str())
        .collect();
    if !changed.is_empty() {
        return Err(refused(
            "migration_changed",
            &changed,
            "changed after it ran. Put it back as it was, and write a new file for what you want \
             to change.",
        ));
    }

    let missing = records
        .iter()
        .filter(|record| find(record.number).is_none());
    let (newer, missing): (Vec<_>, Vec<_>) = missing.partition(|record| record.number > newest);
    if !newer.is_empty() {
        let names: Vec<&str> = newer.iter().map(|record| record.name.as_str()).collect();
        tracing::warn!(
            ?names,
            "a newer version of this program has changed the database"
        );
    }
    if !missing.is_empty() && !rules.allow_missing {
        let names: Vec<&str> = missing.iter().map(|record| record.name.as_str()).collect();
        return Err(refused(
            "migration_missing",
            &names,
            "ran, but is no longer here. Put it back, or use `allow_missing()`.",
        ));
    }

    let last = records.last().map_or(0, |record| record.number).min(target);
    let late: Vec<&str> = files
        .iter()
        .filter(|file| file.number < last && !records.iter().any(|r| r.number == file.number))
        .map(|file| file.file.as_str())
        .collect();
    if !late.is_empty() && !rules.any_order {
        return Err(refused(
            "migration_late",
            &late,
            "did not run, but one with a higher number did. Give it a higher number, or use \
             `any_order()`.",
        ));
    }
    Ok(())
}

fn refused(code: &'static str, names: &[&str], why: &str) -> Error {
    Error::conflict(format!("{}: {why}", names.join(", "))).code(code)
}

/// The files of these records, if every one of them can be undone.
pub(crate) fn undo<'a, 'r>(
    files: &'a [Migration],
    records: impl Iterator<Item = &'r Record>,
) -> Result<Vec<&'a Migration>> {
    records
        .map(|record| {
            let file = files
                .iter()
                .find(|file| file.number == record.number)
                .ok_or_else(|| {
                    Error::conflict(format!(
                        "{} is not here, so it cannot be undone.",
                        record.name
                    ))
                })?;
            if file.script.down.is_none() {
                return Err(Error::conflict(format!(
                    "{} has no `-- down` part, so it cannot be undone.",
                    file.file
                )));
            }
            Ok(file)
        })
        .collect()
}
