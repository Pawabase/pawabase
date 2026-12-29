//! SQL conditions as Postgres prints them, cut into words.

/// One word of an expression.
#[derive(Clone, Debug, PartialEq)]
pub enum Word {
    /// A name; quoted ones are never keywords.
    Name(String, bool),
    Text(String),
    Number(String),
    /// `=`, `->>`, `::`, `(` and the like.
    Sign(String),
}

impl Word {
    pub fn is(&self, sign: &str) -> bool {
        matches!(self, Self::Sign(own) if own == sign)
    }

    /// Whether it is this keyword, in any case.
    pub fn says(&self, keyword: &str) -> bool {
        matches!(self, Self::Name(own, false) if own.eq_ignore_ascii_case(keyword))
    }
}

/// Cuts an expression into words. `None` for something Postgres would not print.
pub fn words(text: &str) -> Option<Vec<Word>> {
    let all: Vec<char> = text.chars().collect();
    let (mut found, mut at) = (Vec::new(), 0);
    while at < all.len() {
        let c = all[at];
        if c.is_whitespace() {
            at += 1;
        } else if c == '\'' || c == '"' {
            let (inside, next) = quoted(&all, at)?;
            found.push(if c == '"' { Word::Name(inside, true) } else { Word::Text(inside) });
            at = next;
        } else if c.is_alphabetic() || c == '_' {
            let from = at;
            while at < all.len() && (all[at].is_alphanumeric() || "_$".contains(all[at])) {
                at += 1;
            }
            // E'…' has escapes of its own, and is not read
            if all.get(at) == Some(&'\'') {
                return None;
            }
            found.push(Word::Name(all[from..at].iter().collect(), false));
        } else if c.is_ascii_digit() {
            let from = at;
            while at < all.len() && (all[at].is_ascii_alphanumeric() || all[at] == '.') {
                at += 1;
            }
            found.push(Word::Number(all[from..at].iter().collect()));
        } else if "()[],.;".contains(c) {
            found.push(Word::Sign(c.into()));
            at += 1;
        } else if c == ':' && all.get(at + 1) == Some(&':') {
            found.push(Word::Sign("::".into()));
            at += 2;
        } else if "+-*/<>=~!@#%^&|`?:".contains(c) {
            let from = at;
            while at < all.len() && "+-*/<>=~!@#%^&|`?".contains(all[at]) {
                at += 1;
            }
            if at == from {
                return None;
            }
            found.push(Word::Sign(all[from..at].iter().collect()));
        } else {
            return None;
        }
    }
    Some(found)
}

/// What is between two quotes, where a doubled one stands for itself.
fn quoted(all: &[char], from: usize) -> Option<(String, usize)> {
    let (quote, mut at, mut inside) = (all[from], from + 1, String::new());
    loop {
        match all.get(at)? {
            c if *c == quote && all.get(at + 1) == Some(&quote) => {
                inside.push(quote);
                at += 2;
            }
            c if *c == quote => return Some((inside, at + 1)),
            c => {
                inside.push(*c);
                at += 1;
            }
        }
    }
}
