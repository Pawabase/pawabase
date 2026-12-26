//! The files, and what you can do with them.

use crate::{
    Change, Direction, Status, name,
    plan::{self, Migration, Rules},
    run, status,
    table::Table,
};
use ax1s_core::{Error, OrError, Result};
use ax1s_db::Db;
use std::{
    borrow::Cow,
    collections::HashSet,
    path::{Path, PathBuf},
};

/// Changes to a database, in the order of their numbers.
///
/// ```
/// # async fn example(db: ax1s_db::Db) -> ax1s_core::Result {
/// use ax1s_migrate::Migrations;
///
/// let migrations = Migrations::new([
///     ("0001_users.sql", "create table users (id bigint primary key); -- the first"),
///     ("0002_names.sql", "alter table users add column name varchar(100);"),
/// ]);
///
/// for change in migrations.up(&db).await? {
///     println!("{} ran in {:?}", change.name, change.took);
/// }
/// # Ok(())
/// # }
/// ```
#[derive(Debug, Clone)]
pub struct Migrations {
    files: Vec<(String, Cow<'static, str>)>,
    /// Where the files were when they were built in.
    built_from: Option<PathBuf>,
    table: String,
    rules: Rules,
}

impl Migrations {
    /// Files from anywhere, as names and what is in them. A wrong name is an error when they run.
    pub fn new<N, S>(files: impl IntoIterator<Item = (N, S)>) -> Self
    where
        N: Into<String>,
        S: Into<Cow<'static, str>>,
    {
        Self {
            files: files
                .into_iter()
                .map(|(name, text)| (name.into(), text.into()))
                .collect(),
            built_from: None,
            table: "_migrations".into(),
            rules: Rules::default(),
        }
    }

    /// Reads every `.sql` file of a folder now, while the program runs.
    pub fn folder(path: impl AsRef<Path>) -> Result<Self> {
        let path = path.as_ref();
        let read = || -> std::io::Result<Vec<(String, String)>> {
            sql_files(path)?
                .into_iter()
                .map(|name| std::fs::read_to_string(path.join(&name)).map(|text| (name, text)))
                .collect()
        };
        let files = read().or_not_found(format!(
            "The migrations in {} cannot be read.",
            path.display()
        ))?;
        let migrations = Self::new(files);
        migrations
            .files
            .iter()
            .try_for_each(|(file, _)| name::parse(file).map(drop))?;
        Ok(migrations)
    }

    /// What `migrations!` makes.
    #[doc(hidden)]
    pub fn built_in(folder: &'static str, files: &[(&'static str, &'static str)]) -> Self {
        let mut migrations = Self::new(files.iter().copied());
        migrations.built_from = Some(folder.into());
        migrations
    }

    /// The table that remembers what ran, instead of `_migrations`. Two sets of migrations in one
    /// database each need their own.
    pub fn table(mut self, name: impl Into<String>) -> Self {
        self.table = name.into();
        self
    }

    /// Accepts that a file that ran is no longer here. Otherwise that is an error, except for
    /// numbers above all of ours: those came from a newer version of your program.
    pub fn allow_missing(mut self) -> Self {
        self.rules.allow_missing = true;
        self
    }

    /// Also runs a file with a lower number than one that ran already, as happens when two
    /// branches come together. Otherwise that is an error.
    pub fn any_order(mut self) -> Self {
        self.rules.any_order = true;
        self
    }

    /// Runs every file that has not run yet, and gives those that did now.
    ///
    /// When a file fails, those before it stay. In Postgres and SQLite, nothing of the failed one
    /// is left, unless it says `-- no transaction` at the top.
    ///
    /// **MySQL** saves each `create`, `alter` and `drop` at once, and there is no way back. So when
    /// a file fails halfway, it is remembered as not finished, and nothing more runs until you
    /// put the database right and say so with [`mark_done`](Self::mark_done) or
    /// [`mark_not_run`](Self::mark_not_run). With one such statement in each file this cannot
    /// happen.
    pub async fn up(&self, db: &Db) -> Result<Vec<Change>> {
        self.move_to(db, |_| Ok(i64::MAX)).await
    }

    /// Undoes the last files that ran, this many, the newest first. Every one of them needs a
    /// `-- down` part.
    pub async fn down(&self, db: &Db, count: usize) -> Result<Vec<Change>> {
        let work = async |table: &Table<'_>, files: &[Migration]| {
            let records = table.records().await?;
            plan::finished(&records)?;
            let files = plan::undo(files, records.iter().rev().take(count))?;
            run::all(table, &files, Direction::Down).await
        };
        self.locked(db, work).await
    }

    /// Goes up or down until this number is the last that ran. Zero undoes everything.
    pub async fn to(&self, db: &Db, number: i64) -> Result<Vec<Change>> {
        let known = |files: &[Migration]| {
            if number == 0 || files.iter().any(|file| file.number == number) {
                return Ok(number);
            }
            Err(Error::not_found(format!(
                "There is no migration with the number {number}."
            )))
        };
        self.move_to(db, known).await
    }

    /// Every file, and whether it ran. This changes nothing in the database.
    pub async fn status(&self, db: &Db) -> Result<Vec<Status>> {
        let table = Table::new(db, &self.table)?;
        let records = if table.exists().await? {
            table.records().await?
        } else {
            Vec::new()
        };
        Ok(status::of(&plan::read(&self.files, db.engine())?, &records))
    }

    /// Remembers a file as done, without running it: after you finished by hand what failed
    /// halfway, or for a database that had these tables already.
    pub async fn mark_done(&self, db: &Db, number: i64) -> Result {
        let work = async |table: &Table<'_>, files: &[Migration]| {
            let file = files.iter().find(|file| file.number == number);
            let file = file.or_not_found(format!("There is no migration {number}."))?;
            table.forget(db, number).await?;
            table
                .remember(db, file, Some(std::time::Duration::ZERO))
                .await
        };
        self.locked(db, work).await
    }

    /// Forgets that a file ran, without undoing it. It then runs again with [`up`](Self::up).
    pub async fn mark_not_run(&self, db: &Db, number: i64) -> Result {
        let work = async |table: &Table<'_>, _: &[Migration]| table.forget(db, number).await;
        self.locked(db, work).await
    }

    async fn move_to(
        &self,
        db: &Db,
        target: impl FnOnce(&[Migration]) -> Result<i64>,
    ) -> Result<Vec<Change>> {
        self.warn_of_new_files();
        let work = async |table: &Table<'_>, files: &[Migration]| {
            let target = target(files)?;
            let records = table.records().await?;
            plan::finished(&records)?;
            plan::check(files, &records, target, self.rules)?;
            let above = records.iter().rev().filter(|record| record.number > target);
            let undo = plan::undo(files, above)?;
            let ran: HashSet<i64> = records.iter().map(|record| record.number).collect();
            let new = |file: &&Migration| file.number <= target && !ran.contains(&file.number);
            let new: Vec<&Migration> = files.iter().filter(new).collect();
            let mut changes = run::all(table, &undo, Direction::Down).await?;
            changes.extend(run::all(table, &new, Direction::Up).await?);
            Ok(changes)
        };
        self.locked(db, work).await
    }

    /// Does this while no other server does.
    async fn locked<T>(
        &self,
        db: &Db,
        work: impl AsyncFnOnce(&Table<'_>, &[Migration]) -> Result<T>,
    ) -> Result<T> {
        let table = Table::new(db, &self.table)?;
        let files = plan::read(&self.files, db.engine())?;
        let lock = db.lock(&format!("ax1s-migrate:{}", self.table)).await?;
        if !table.exists().await? {
            table.create().await?;
        }
        let done = work(&table, &files).await;
        if let Err(error) = lock.release().await {
            tracing::warn!(
                ?error,
                "the lock of the migrations was not given back cleanly"
            );
        }
        done
    }

    /// On the machine where the program was built, the folder may have a file that is not in it.
    fn warn_of_new_files(&self) {
        let Some(files) = self
            .built_from
            .as_deref()
            .and_then(|folder| sql_files(folder).ok())
        else {
            return;
        };
        for file in files {
            if !self.files.iter().any(|(name, _)| *name == file) {
                tracing::warn!(
                    file,
                    "this migration is not in the program yet: build it again, and add a build.rs \
                     with `println!(\"cargo::rerun-if-changed=migrations\")`"
                );
            }
        }
    }
}

/// The names of the `.sql` files in a folder. Everything else is left alone.
fn sql_files(folder: &Path) -> std::io::Result<Vec<String>> {
    let mut names = Vec::new();
    for entry in std::fs::read_dir(folder)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().into_owned();
        let sql = name.to_ascii_lowercase().ends_with(".sql") && !name.starts_with('.');
        if sql && entry.path().is_file() {
            names.push(name);
        }
    }
    names.sort();
    Ok(names)
}
