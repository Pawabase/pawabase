//! The files a function has beside its main one, and writing them where it is built.

use std::collections::BTreeMap;
use std::path::Path;

use crate::functions::deploy::builder::LARGEST_SOURCE;
use crate::functions::deploy::problems::{Problems, problem};

/// The other files of a function, by path: `{"lib/mail.ts": "..."}`.
pub type Files = BTreeMap<String, String>;

/// How many there may be beside the main one.
pub const MOST_FILES: usize = 64;

/// The most all of it may come to, the main file too.
pub const LARGEST_TOGETHER: usize = 1 << 20;

/// What a file's name may end with.
const KINDS: [&str; 6] = [".ts", ".tsx", ".js", ".mjs", ".cjs", ".json"];

/// Names that are ours in the folder a function is built in, or that change how esbuild reads it.
const TAKEN: [&str; 6] =
    ["function.ts", "index.ts", "index.js", "package.json", "tsconfig.json", "jsconfig.json"];

/// Refuses paths that are not plain ones inside the function, and more than a function may have.
pub fn check(source: &str, files: &Files) -> Result<(), Problems> {
    if files.len() > MOST_FILES {
        return Err(problem(format!("A function has at most {MOST_FILES} files.")));
    }
    let mut together = source.len();
    for (path, content) in files {
        if !plain(path) {
            return Err(problem(format!(
                "\"{path}\" cannot be a file's name. Use something like lib/mail.ts."
            )));
        }
        if content.len() > LARGEST_SOURCE {
            return Err(problem(format!("{path} is longer than {} KB.", LARGEST_SOURCE >> 10)));
        }
        together += content.len();
    }
    if together > LARGEST_TOGETHER {
        return Err(problem(format!(
            "Together the files are longer than {} KB.",
            LARGEST_TOGETHER >> 10
        )));
    }
    Ok(())
}

fn plain(path: &str) -> bool {
    let mut parts = path.split('/');
    let first = path.split('/').next().unwrap_or_default();
    path.len() <= 200
        && KINDS.iter().any(|kind| path.ends_with(kind))
        && !TAKEN.contains(&path)
        && !["node_modules", "store"].contains(&first)
        && !path.ends_with("package.json")
        && !path.ends_with("tsconfig.json")
        && parts.all(|part| {
            !part.is_empty()
                && !part.starts_with('.')
                && part.chars().all(|c| c.is_ascii_alphanumeric() || "_-.[]$".contains(c))
        })
}

/// Puts them into the folder of a build. `check` has passed.
pub fn write(folder: &Path, files: &Files) -> Result<(), Problems> {
    for (path, content) in files {
        let at = folder.join(path);
        let made = at
            .parent()
            .map_or(Ok(()), std::fs::create_dir_all)
            .and_then(|()| std::fs::write(&at, content));
        // `lib.ts/a.ts` beside `lib.ts`, say
        made.map_err(|_| problem(format!("\"{path}\" and another file cannot both be there.")))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn one(path: &str) -> Files {
        Files::from([(path.to_owned(), String::new())])
    }

    #[test]
    fn only_plain_paths_inside() {
        for good in ["mail.ts", "lib/mail.ts", "a/b/c.json", "routes/[id].ts", "lib/index.ts"] {
            assert!(check("", &one(good)).is_ok(), "{good}");
        }
        for bad in [
            "../a.ts",
            "a/../b.ts",
            "/etc/passwd.ts",
            "./a.ts",
            "a//b.ts",
            ".env.ts",
            "function.ts",
            "index.ts",
            "tsconfig.json",
            "lib/package.json",
            "node_modules/zod/index.js",
            "store/x.js",
            "a.sh",
            "a b.ts",
            "a\\b.ts",
        ] {
            assert!(check("", &one(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn not_too_much() {
        let big = "x".repeat(LARGEST_SOURCE);
        let files: Files = (0..5).map(|i| (format!("{i}.ts"), big.clone())).collect();
        assert!(check("", &files).is_err());
        let many: Files = (0..=MOST_FILES).map(|i| (format!("{i}.ts"), String::new())).collect();
        assert!(check("", &many).is_err());
    }
}
