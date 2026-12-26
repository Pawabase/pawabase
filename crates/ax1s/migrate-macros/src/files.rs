//! The files of a folder, and whether their names are right.

use std::path::Path;

type Name<'a> = (u64, &'a str, Option<&'a str>);

/// The names of all `.sql` files, or what is wrong with them.
pub fn read(folder: &Path) -> Result<Vec<String>, String> {
    let problem = |error| format!("The folder {} cannot be read: {error}", folder.display());
    let mut names = Vec::new();
    for entry in std::fs::read_dir(folder).map_err(problem)? {
        let entry = entry.map_err(problem)?;
        let name = entry.file_name().to_string_lossy().into_owned();
        let sql = name.to_ascii_lowercase().ends_with(".sql") && !name.starts_with('.');
        if sql && entry.path().is_file() {
            names.push(name);
        }
    }
    names.sort();
    check(&names)?;
    Ok(names)
}

/// The same rules as when the program runs, told while it is compiled.
fn check(files: &[String]) -> Result<(), String> {
    let mut seen: Vec<(Name, &str)> = Vec::new();
    for file in files {
        let name = parse(file).ok_or_else(|| {
            format!(
                "{file:?} is not a name for a migration. Write it as \"0001_users.sql\", or \
                 \"0001_users.postgres.sql\" (.mysql.sql, .sqlite.sql) for one engine."
            )
        })?;
        let same = |other: &Name| other.0 == name.0 && (other.1 != name.1 || other.2 == name.2);
        if let Some((_, other)) = seen.iter().find(|(other, _)| same(other)) {
            return Err(format!("{other:?} and {file:?} have the same number."));
        }
        seen.push((name, file));
    }
    Ok(())
}

fn parse(file: &str) -> Option<Name<'_>> {
    let stem = file.strip_suffix(".sql")?;
    let (stem, engine) = match stem.split_once('.') {
        None => (stem, None),
        Some((stem, engine @ ("postgres" | "mysql" | "sqlite"))) => (stem, Some(engine)),
        Some(_) => return None,
    };
    let (number, name) = stem.split_once('_')?;
    let digits = !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit());
    let letters = name
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'));
    let number = number
        .parse()
        .ok()
        .filter(|n| *n > 0 && *n <= i64::MAX as u64)?;
    (digits && letters && (1..=200).contains(&name.len())).then_some((number, name, engine))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn all(names: &[&str]) -> Result<(), String> {
        check(
            &names
                .iter()
                .map(|name| name.to_string())
                .collect::<Vec<_>>(),
        )
    }

    #[test]
    fn wrong_names_and_doubled_numbers_are_told() {
        assert!(
            all(&[
                "0001_a.sql",
                "0002_b.sql",
                "0002_b.mysql.sql",
                "10_c-d.sqlite.sql"
            ])
            .is_ok()
        );
        for wrong in [
            "users.sql",
            "0000_a.sql",
            "0001_.sql",
            "0001_a.oracle.sql",
            "1_a.SQL",
        ] {
            assert!(all(&[wrong]).unwrap_err().contains(wrong), "{wrong}");
        }
        for (one, two) in [
            ("0001_a.sql", "1_a.sql"),
            ("0001_a.sql", "0001_b.sql"),
            ("0001_a.mysql.sql", "0001_b.sqlite.sql"),
        ] {
            assert!(
                all(&[one, two]).unwrap_err().contains("same number"),
                "{one} {two}"
            );
        }
    }
}
