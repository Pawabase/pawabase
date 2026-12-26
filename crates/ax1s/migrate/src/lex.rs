//! Reading SQL just far enough to know what is a word, a quote and a comment.

use crate::split::at;
use ax1s_core::Result;
use ax1s_db::Engine;

#[derive(Debug, PartialEq)]
pub(crate) enum Token<'a> {
    /// A comment, with what it says. `alone`: it has a line of its own.
    Comment {
        text: &'a str,
        start: usize,
        alone: bool,
    },
    Word {
        text: &'a str,
        start: usize,
        after_dot: bool,
    },
    /// `;`, or what `delimiter` said.
    End { start: usize },
    /// A quote, a number or a sign.
    Other { start: usize },
}

pub(crate) struct Lexer<'a> {
    text: &'a str,
    at: usize,
    engine: Engine,
    delimiter: Option<&'a str>,
}

fn in_word(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'$') || byte >= 0x80
}

impl<'a> Lexer<'a> {
    pub(crate) fn new(text: &'a str, engine: Engine) -> Self {
        Self {
            text,
            at: 0,
            engine,
            delimiter: None,
        }
    }

    pub(crate) fn text(&self, start: usize, end: usize) -> &'a str {
        &self.text[start..end]
    }

    pub(crate) fn line_of(&self, position: usize) -> usize {
        self.text.as_bytes()[..position]
            .iter()
            .filter(|byte| **byte == b'\n')
            .count()
            + 1
    }

    pub(crate) fn has_delimiter(&self) -> bool {
        self.delimiter.is_some()
    }

    /// Reads the rest of a `delimiter //` line. That is not SQL: only MySQL's own programs know it.
    pub(crate) fn takes_delimiter(&mut self, word: &str) -> Result<bool> {
        if self.engine != Engine::MySql || !word.eq_ignore_ascii_case("delimiter") {
            return Ok(false);
        }
        let rest = &self.text[self.at..];
        let line = rest.lines().next().unwrap_or_default();
        let delimiter = line.trim();
        if delimiter.is_empty() || delimiter.contains(char::is_whitespace) {
            return Err(at(
                self.line_of(self.at),
                "write a delimiter as `delimiter //`.",
            ));
        }
        self.at += line.len();
        self.delimiter = (delimiter != ";").then_some(delimiter);
        Ok(true)
    }

    pub(crate) fn next(&mut self) -> Result<Option<Token<'a>>> {
        let bytes = self.text.as_bytes();
        while bytes.get(self.at).is_some_and(u8::is_ascii_whitespace) {
            self.at += 1;
        }
        let start = self.at;
        let rest = &bytes[start..];
        let Some(&first) = rest.first() else {
            return Ok(None);
        };
        if rest.starts_with(self.delimiter.unwrap_or(";").as_bytes()) {
            self.at += self.delimiter.map_or(1, str::len);
            return Ok(Some(Token::End { start }));
        }
        let mysql = self.engine == Engine::MySql;
        let token = match first {
            // MySQL wants a space after the dashes: `5--3` is a sum there.
            b'-' if rest.starts_with(b"--")
                && (!mysql || rest.get(2).is_none_or(|b| b.is_ascii_whitespace())) =>
            {
                self.line_comment(2)
            }
            b'#' if mysql => self.line_comment(1),
            b'/' if rest.starts_with(b"/*") => self.block_comment()?,
            b'\'' | b'"' => self.quote(first, mysql)?,
            b'`' if self.engine != Engine::Postgres => self.quote(first, false)?,
            b'[' if self.engine == Engine::Sqlite => self.quote(b']', false)?,
            b'e' | b'E' if self.engine == Engine::Postgres && rest.get(1) == Some(&b'\'') => {
                self.at += 1;
                self.quote(b'\'', true)?
            }
            b'$' if self.engine == Engine::Postgres => self.dollar_quote()?,
            _ if in_word(first) => self.word(),
            _ => {
                self.at += 1;
                Token::Other { start }
            }
        };
        Ok(Some(token))
    }

    fn word(&mut self) -> Token<'a> {
        let (start, bytes) = (self.at, self.text.as_bytes());
        while bytes.get(self.at).is_some_and(|byte| in_word(*byte)) {
            // A delimiter may be `$$`, right after the last word.
            if self
                .delimiter
                .is_some_and(|d| bytes[self.at..].starts_with(d.as_bytes()))
            {
                break;
            }
            self.at += 1;
        }
        let after_dot = start > 0 && bytes[start - 1] == b'.';
        Token::Word {
            text: &self.text[start..self.at],
            start,
            after_dot,
        }
    }

    fn line_comment(&mut self, marks: usize) -> Token<'a> {
        let start = self.at;
        let line = self.text[start..].split('\n').next().unwrap_or_default();
        self.at += line.len();
        let before = self.text[..start].rsplit('\n').next().unwrap_or_default();
        let alone = before.trim().is_empty();
        Token::Comment {
            text: line[marks..].trim(),
            start,
            alone,
        }
    }

    /// They nest in Postgres. In MySQL, `/*! ... */` is not a comment but something to run.
    fn block_comment(&mut self) -> Result<Token<'a>> {
        let (start, bytes) = (self.at, self.text.as_bytes());
        let mut depth = 0;
        while self.at < bytes.len() {
            if bytes[self.at..].starts_with(b"*/") {
                depth -= 1;
                self.at += 2;
                if depth == 0 {
                    let runs = self.engine == Engine::MySql && bytes[start..].starts_with(b"/*!");
                    return Ok(if runs {
                        Token::Other { start }
                    } else {
                        Token::Comment {
                            text: "",
                            start,
                            alone: false,
                        }
                    });
                }
            } else if bytes[self.at..].starts_with(b"/*") {
                depth = if self.engine == Engine::Postgres {
                    depth + 1
                } else {
                    1
                };
                self.at += 2;
            } else {
                self.at += 1;
            }
        }
        Err(at(self.line_of(start), "this comment is never closed."))
    }

    /// Reads up to `close`. Two of them stand for one.
    fn quote(&mut self, close: u8, backslash: bool) -> Result<Token<'a>> {
        let (start, bytes) = (self.at, self.text.as_bytes());
        self.at += 1;
        while let Some(&byte) = bytes.get(self.at) {
            self.at += 1;
            if byte == b'\\' && backslash {
                self.at += 1;
            } else if byte == close {
                if close == b']' || bytes.get(self.at) != Some(&close) {
                    return Ok(Token::Other { start });
                }
                self.at += 1;
            }
        }
        Err(at(self.line_of(start), "this quote is never closed."))
    }

    /// `$$ ... $$` and `$name$ ... $name$`, but not `$1`.
    fn dollar_quote(&mut self) -> Result<Token<'a>> {
        let start = self.at;
        let rest = &self.text[start + 1..];
        let name = rest
            .find(|c: char| !(c.is_alphanumeric() || c == '_'))
            .unwrap_or(rest.len());
        let digit = rest.starts_with(|c: char| c.is_ascii_digit());
        if digit || !rest[name..].starts_with('$') {
            self.at += 1;
            return Ok(Token::Other { start });
        }
        let mark = &self.text[start..start + name + 2];
        let body = start + mark.len();
        match self.text[body..].find(mark) {
            Some(length) => self.at = body + length + mark.len(),
            None => {
                return Err(at(
                    self.line_of(start),
                    "this dollar quote is never closed.",
                ));
            }
        }
        Ok(Token::Other { start })
    }
}
