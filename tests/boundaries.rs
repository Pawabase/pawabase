//! Who may use whom. A part that reaches into another one is how a program turns into a knot, and
//! nothing but a test stops it once everything is in one crate.

use std::{fs, path::Path};

/// Stand on `engine` alone.
const PARTS: [&str; 6] = ["auth", "files", "functions", "mail", "realtime", "tables"];
/// Know the parts, so no part and no engine may know them.
const ABOVE: [&str; 4] = ["control", "parts", "server", "studio"];

fn files(folder: &Path, each: &mut impl FnMut(&Path, &str)) {
    for entry in fs::read_dir(folder).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            files(&path, each);
        } else if path.extension().is_some_and(|e| e == "rs") {
            each(&path, &fs::read_to_string(&path).unwrap());
        }
    }
}

/// The modules of the program that a file names: `crate::x` and `crate::{x::.., y}`.
fn named(code: &str) -> Vec<String> {
    let word = |s: &str| -> String {
        s.trim_start().chars().take_while(|c| c.is_alphanumeric() || *c == '_').collect()
    };
    let mut found = Vec::new();
    for rest in code.split("crate::").skip(1) {
        let Some(group) = rest.strip_prefix('{') else {
            found.push(word(rest));
            continue;
        };
        let (mut depth, mut start) = (0, 0);
        for (at, c) in group.char_indices() {
            match c {
                '{' => depth += 1,
                '}' if depth == 0 => {
                    found.push(word(&group[start..at]));
                    break;
                }
                '}' => depth -= 1,
                ',' if depth == 0 => {
                    found.push(word(&group[start..at]));
                    start = at + 1;
                }
                _ => {}
            }
        }
    }
    found
}

fn src() -> std::path::PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("src/pawabase")
}

#[test]
fn a_part_uses_the_engine_and_no_other_part() {
    let mut wrong = Vec::new();
    for part in PARTS.into_iter().chain(["engine"]) {
        files(&src().join(part), &mut |path, code| {
            for name in named(code) {
                let other = PARTS.contains(&name.as_str()) || ABOVE.contains(&name.as_str());
                if other && name != part {
                    wrong.push(format!("{} uses {name}", path.display()));
                }
            }
        });
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

#[test]
fn the_packages_know_nothing_of_pawabase() {
    let mut wrong = Vec::new();
    files(&Path::new(env!("CARGO_MANIFEST_DIR")).join("crates/ax1s"), &mut |path, code| {
        if code.to_lowercase().contains("pawabase") {
            wrong.push(path.display().to_string());
        }
    });
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

#[test]
fn groups_and_single_names_are_both_read() {
    assert_eq!(
        named("use crate::{\n auth::{a, b},\n files,\n}; crate::mail::x()"),
        ["auth", "files", "", "mail"]
    );
}
