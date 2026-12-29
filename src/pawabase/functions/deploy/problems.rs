//! What is wrong with someone's code, in words they can use.

use std::sync::LazyLock;

use crate::engine::Error;
use regex::Regex;
use serde::Serialize;

use crate::functions::deploy::packages::package_of;

/// esbuild's own words: `✘ [ERROR] Unexpected "}"` and, a line or two below, `    function.ts:3:7:`.
static ERROR: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\[ERROR\] (?P<message>.+?)\n(?:\s*\n)?(?:\s+(?P<file>\S+?):(?P<line>\d+):(?P<column>\d+):)?").expect("a pattern of ours")
});

/// One thing that is wrong, and where.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Problem {
    pub message: String,
    /// Which of the other files it is in. None: the main one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub file: Option<String>,
    pub line: Option<u32>,
    pub column: Option<u32>,
}
pub type Problems = Vec<Problem>;

/// A problem with no line of its own.
pub fn problem(message: impl Into<String>) -> Problems {
    vec![Problem { message: message.into(), file: None, line: None, column: None }]
}
/// The error for code that could not be built: the first problem, with all of them beside it.
pub fn build_refused(read_problems: Problems) -> Error {
    let message =
        read_problems.first().map_or("The function could not be built.".into(), |p| match p.line {
            Some(line) => match &p.file {
                Some(file) => format!("{file} line {line}: {}", p.message),
                None => format!("Line {line}: {}", p.message),
            },
            None => p.message.clone(),
        });
    Error::new(http::StatusCode::UNPROCESSABLE_ENTITY, "build_failed", message)
        .details(serde_json::json!(read_problems))
}

/// Reads what esbuild wrote. Its own words are for people who bundle; ours are for people who
/// write a function.
pub fn read_problems(said: &str) -> Problems {
    let found: Problems = ERROR
        .captures_iter(said)
        .map(|found| {
            let (message, file) =
                (&found["message"], found.name("file").map_or("", |f| f.as_str()));
            let package = file.rsplit_once("node_modules/").map(|(_, inside)| package_of(inside));
            let missing = message
                .strip_prefix("Could not resolve \"")
                .and_then(|rest| rest.split('"').next());
            let message = match (missing, &package) {
                (Some(name), Some(package)) if name.contains(".node") => format!(
                    "\"{package}\" is made for one kind of machine, so functions cannot run it."
                ),
                (Some(name), Some(package)) => {
                    format!("\"{package}\" needs \"{name}\", which functions do not have.")
                }
                (Some(name), None) if name.starts_with(['.', '/']) => {
                    format!("\"{name}\" was not found among the function's files.")
                }
                (Some(name), None) => format!("\"{name}\" was not found."),
                (None, Some(package)) if message.contains("No loader is configured") => {
                    format!("\"{package}\" needs a kind of file functions cannot run.")
                }
                _ => message.to_owned(),
            };
            // lines inside packages say nothing to whoever wrote the function
            let theirs = file.is_empty() || package.is_some() || file.starts_with("store/");
            let number = |name: &str| {
                found.name(name).filter(|_| !theirs).and_then(|n| n.as_str().parse::<u32>().ok())
            };
            Problem {
                message,
                file: (!theirs && file != "function.ts").then(|| file.to_owned()),
                line: number("line"),
                column: number("column").map(|c| c + 1),
            }
        })
        .collect();
    if found.is_empty() { problem("The function could not be built.") } else { found }
}
