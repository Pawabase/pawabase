//! Cutting a file into statements, the way each engine reads it.
//!
//! A `;` ends a statement, except in quotes, comments, dollar quotes, and the body of a trigger or
//! a function. MySQL files may also say `delimiter //`, as for its command line.

use crate::lex::{Lexer, Token};
use ax1s_core::{Error, Result};
use ax1s_db::Engine;

/// One statement, without the `;`, and the line where it begins.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Statement {
    pub(crate) line: usize,
    pub(crate) sql: String,
}

/// The parts of a file.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub(crate) struct Script {
    /// It began with `-- no transaction`.
    pub(crate) no_transaction: bool,
    pub(crate) up: Vec<Statement>,
    /// What comes after `-- down`, if that is there.
    pub(crate) down: Option<Vec<Statement>>,
    /// Where `-- down` begins, in bytes.
    pub(crate) down_at: Option<usize>,
}

pub(crate) fn split(text: &str, engine: Engine) -> Result<Script> {
    let mut lexer = Lexer::new(text, engine);
    let mut script = Script::default();
    let mut current = Current::default();
    while let Some(token) = lexer.next()? {
        match token {
            Token::Comment { text, start, alone } if alone && text.eq_ignore_ascii_case("down") => {
                if script.down.is_some() {
                    return Err(at(lexer.line_of(start), "there is a second `-- down`."));
                }
                current.finish(&lexer, start, script.part())?;
                script.down = Some(Vec::new());
                script.down_at = Some(start);
            }
            Token::Comment { text, .. } => {
                let first = script.up.is_empty() && script.down.is_none() && current.is_empty();
                script.no_transaction |= first && text.eq_ignore_ascii_case("no transaction");
            }
            Token::Word {
                text,
                start,
                after_dot,
            } => {
                if current.is_empty() && lexer.takes_delimiter(text)? {
                    continue;
                }
                current.begin(start);
                if !after_dot {
                    current.block.word(text, engine);
                }
            }
            Token::End { start } if current.block.depth > 0 && !lexer.has_delimiter() => {
                current.begin(start);
            }
            Token::End { start } => current.finish(&lexer, start, script.part())?,
            Token::Other { start } => current.begin(start),
        }
    }
    current.finish(&lexer, text.len(), script.part())?;
    Ok(script)
}

impl Script {
    fn part(&mut self) -> &mut Vec<Statement> {
        self.down.as_mut().unwrap_or(&mut self.up)
    }
}

pub(crate) fn at(line: usize, problem: &str) -> Error {
    Error::invalid(format!("line {line}: {problem}"))
}

/// The statement being read.
#[derive(Default)]
struct Current {
    start: Option<usize>,
    block: Block,
}

impl Current {
    fn is_empty(&self) -> bool {
        self.start.is_none()
    }

    fn begin(&mut self, start: usize) {
        self.start.get_or_insert(start);
    }

    fn finish(&mut self, lexer: &Lexer, end: usize, part: &mut Vec<Statement>) -> Result {
        let Current { start, block } = std::mem::take(self);
        let Some(start) = start else { return Ok(()) };
        let line = lexer.line_of(start);
        if block.depth > 0 && !lexer.has_delimiter() {
            return Err(at(line, "this statement has a `begin` without its `end`."));
        }
        part.push(Statement {
            line,
            sql: lexer.text(start, end).trim_end().to_owned(),
        });
        Ok(())
    }
}

/// How deep we are in the `begin ... end` of a trigger, function, procedure or event.
#[derive(Default)]
struct Block {
    head: Head,
    depth: usize,
    /// The word before was this one, and it may change what the next one means.
    before: Before,
}

#[derive(Default, PartialEq)]
enum Head {
    /// Nothing read yet.
    #[default]
    New,
    /// After `create`: what is made?
    Create,
    /// Something with a body.
    Body,
    Plain,
}

#[derive(Default, PartialEq)]
enum Before {
    #[default]
    Other,
    Begin,
    End,
}

impl Block {
    fn word(&mut self, word: &str, engine: Engine) {
        let is = |other: &str| word.eq_ignore_ascii_case(other);
        let any = |others: &[&str]| others.iter().any(|other| is(other));
        match self.head {
            Head::New => {
                self.head = if is("create") {
                    Head::Create
                } else {
                    Head::Plain
                }
            }
            Head::Create if any(&["trigger", "function", "procedure", "event"]) => {
                self.head = Head::Body;
            }
            Head::Create if any(&["table", "view", "index", "database", "schema", "type"]) => {
                self.head = Head::Plain;
            }
            Head::Body => self.body(word, engine),
            Head::Create | Head::Plain => {}
        }
    }

    fn body(&mut self, word: &str, engine: Engine) {
        let is = |other: &str| word.eq_ignore_ascii_case(other);
        match std::mem::take(&mut self.before) {
            // Only `begin atomic` opens a body in Postgres. Others are in dollar quotes.
            Before::Begin if is("atomic") => self.depth += 1,
            // `end if` and its like close what was never counted.
            Before::End if engine == Engine::MySql => {
                if ["if", "loop", "while", "repeat"]
                    .iter()
                    .any(|other| is(other))
                {
                    self.depth += 1;
                    return;
                }
                if is("case") {
                    return;
                }
            }
            _ => {}
        }
        if is("begin") {
            if engine == Engine::Postgres {
                self.before = Before::Begin;
            } else {
                self.depth += 1;
            }
        } else if self.depth > 0 && is("case") {
            self.depth += 1;
        } else if self.depth > 0 && is("end") {
            self.depth -= 1;
            self.before = Before::End;
        }
    }
}
