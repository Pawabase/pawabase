//! Running a file, and remembering that it ran.

use crate::{
    error::{failed, unsure},
    plan::Migration,
    split::Statement,
    table::Table,
};
use ax1s_core::{Error, Result};
use ax1s_db::Engine;
use std::time::{Duration, Instant};

/// A file that ran just now.
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub struct Change {
    /// The number it begins with.
    pub number: i64,
    /// The name of the file.
    pub name: String,
    /// Whether it was done or undone.
    pub direction: Direction,
    /// How long it took.
    pub took: Duration,
}

/// Which part of a file ran.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Direction {
    /// The file was done.
    Up,
    /// It was undone, with its `-- down` part.
    Down,
}

pub(crate) async fn all(
    table: &Table<'_>,
    files: &[&Migration],
    direction: Direction,
) -> Result<Vec<Change>> {
    let mut changes = Vec::with_capacity(files.len());
    for file in files {
        let start = Instant::now();
        // MySQL ends a transaction at the first change to a table, whatever we ask for.
        if file.script.no_transaction || table.db.engine() == Engine::MySql {
            in_steps(table, file, direction).await?;
        } else {
            at_once(table, file, direction).await?;
        }
        let took = start.elapsed();
        tracing::info!(file = file.file, ?direction, ?took, "migration ran");
        changes.push(Change {
            number: file.number,
            name: file.file.clone(),
            direction,
            took,
        });
    }
    Ok(changes)
}

fn statements(file: &Migration, direction: Direction) -> &[Statement] {
    match direction {
        Direction::Up => &file.script.up,
        Direction::Down => file.script.down.as_deref().unwrap_or_default(),
    }
}

/// The file and the memory of it, together or not at all.
async fn at_once(table: &Table<'_>, file: &Migration, direction: Direction) -> Result {
    let start = Instant::now();
    let work = table.db.transaction(async |tx| {
        for statement in statements(file, direction) {
            let done = tx.script(&statement.sql).await;
            done.map_err(|error| failed(&place(file, statement), &error, ""))?;
        }
        match direction {
            Direction::Up => table.remember(&tx, file, Some(start.elapsed())).await,
            Direction::Down => table.forget(&tx, file.number).await,
        }
    });
    work.await
}

/// First remembers that it began, so that whoever comes after a failure or a crash knows.
async fn in_steps(table: &Table<'_>, file: &Migration, direction: Direction) -> Result {
    let start = Instant::now();
    match direction {
        Direction::Up => table.remember(table.db, file, None).await?,
        Direction::Down => table.set_took(file.number, None).await?,
    }
    let result = match table.db.engine() {
        Engine::MySql => on_one_connection(table, file, direction).await,
        Engine::Sqlite => as_one_script(table, file, direction).await,
        _ => one_by_one(table, file, direction).await,
    };
    match (result, direction) {
        (Ok(()), Direction::Up) => table.set_took(file.number, Some(start.elapsed())).await,
        (Ok(()), Direction::Down) => table.forget(table.db, file.number).await,
        (
            Err(Failure {
                error,
                clean: false,
            }),
            _,
        ) => Err(error),
        (Err(Failure { error, clean: true }), _) => {
            let undone = match direction {
                Direction::Up => table.forget(table.db, file.number).await,
                Direction::Down => table.set_took(file.number, Some(Duration::ZERO)).await,
            };
            if let Err(undone) = undone {
                tracing::warn!(file = file.file, error = ?undone, "it still counts as not finished");
            }
            Err(error)
        }
    }
}

struct Failure {
    error: Error,
    /// Nothing of the file is in the database.
    clean: bool,
}

const HALF: &str = "\nThe database may now have a part of this file. Nothing more runs until you \
                    put that right.";

/// MySQL. The transaction undoes what it can: changes to rows, up to the first change to a table.
async fn on_one_connection(
    table: &Table<'_>,
    file: &Migration,
    direction: Direction,
) -> std::result::Result<(), Failure> {
    let statements = statements(file, direction);
    let mut reached = 0;
    let work = table.db.transaction(async |tx| {
        for (index, statement) in statements.iter().enumerate() {
            reached = index;
            tx.script(&statement.sql).await?;
        }
        Ok(())
    });
    let Err(error) = work.await else {
        return Ok(());
    };
    let Some(statement) = statements.get(reached) else {
        return Err(Failure { error, clean: true });
    };
    // The first statement alone is done or not done. With one before it, something was kept as
    // soon as any of them could not be undone. When the answer never came, nobody knows.
    let saved = statements[..=reached].iter().any(saves_at_once);
    let clean = !file.script.no_transaction && (!saved || (reached == 0 && !unsure(&error)));
    let error = failed(
        &place(file, statement),
        &error,
        if clean { "" } else { HALF },
    );
    Err(Failure { error, clean })
}

/// Whether MySQL saves this at once, together with all before it. When in doubt, it does.
fn saves_at_once(statement: &Statement) -> bool {
    let word = statement
        .sql
        .split(|c: char| !c.is_ascii_alphabetic())
        .next()
        .unwrap_or_default();
    ![
        "insert", "update", "delete", "replace", "select", "with", "set", "do",
    ]
    .iter()
    .any(|safe| word.eq_ignore_ascii_case(safe))
}

/// SQLite. Such a file may say `pragma foreign_keys = off; begin; ... commit;`, and that only means
/// something on one connection.
async fn as_one_script(
    table: &Table<'_>,
    file: &Migration,
    direction: Direction,
) -> std::result::Result<(), Failure> {
    let texts: Vec<&str> = statements(file, direction)
        .iter()
        .map(|s| s.sql.as_str())
        .collect();
    let result = table.db.script(&texts.join(";\n")).await;
    // There is one connection that writes, and it is used again after this.
    if let Err(error) = table.db.script("pragma foreign_keys = on").await {
        tracing::warn!(?error, "foreign keys may still be off");
    }
    result.map_err(|error| Failure {
        error: failed(&file.file, &error, HALF),
        clean: false,
    })
}

/// Postgres. Several statements sent together would be a transaction again.
async fn one_by_one(
    table: &Table<'_>,
    file: &Migration,
    direction: Direction,
) -> std::result::Result<(), Failure> {
    for statement in statements(file, direction) {
        // Even the first can leave something: an index that was not built to its end.
        table
            .db
            .script(&statement.sql)
            .await
            .map_err(|error| Failure {
                error: failed(&place(file, statement), &error, HALF),
                clean: false,
            })?;
    }
    Ok(())
}

fn place(file: &Migration, statement: &Statement) -> String {
    format!("{}, line {}", file.file, statement.line)
}
