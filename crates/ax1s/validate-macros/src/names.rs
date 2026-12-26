//! The names serde reads, so that errors talk about what was sent.

use syn::{Attribute, LitStr, Result, meta::ParseNestedMeta, token::Paren};

/// What serde was told about a container, a variant or a field.
#[derive(Default)]
pub struct Serde {
    pub rename: Option<String>,
    pub rename_all: Option<Case>,
    pub rename_all_fields: Option<Case>,
    pub tag: bool,
    pub content: Option<String>,
    pub untagged: bool,
    pub flatten: bool,
    pub transparent: bool,
}

impl Serde {
    /// Reads `#[serde(...)]`, and leaves alone what says nothing about names.
    pub fn read(attributes: &[Attribute]) -> Result<Self> {
        let mut serde = Self::default();
        for attribute in attributes.iter().filter(|a| a.path().is_ident("serde")) {
            attribute.parse_nested_meta(|meta| {
                let Some(key) = meta.path.get_ident().map(ToString::to_string) else {
                    return skip(&meta);
                };
                match key.as_str() {
                    "rename" => serde.rename = name(&meta)?.map(|n| n.value()),
                    "rename_all" => serde.rename_all = case(&meta)?,
                    "rename_all_fields" => serde.rename_all_fields = case(&meta)?,
                    "content" => serde.content = name(&meta)?.map(|n| n.value()),
                    "tag" => {
                        serde.tag = true;
                        skip(&meta)?;
                    }
                    "untagged" => serde.untagged = true,
                    "flatten" => serde.flatten = true,
                    "transparent" => serde.transparent = true,
                    _ => skip(&meta)?,
                }
                Ok(())
            })?;
        }
        Ok(serde)
    }
}

/// `= "x"`, or the reading half of `(serialize = "y", deserialize = "x")`.
fn name(meta: &ParseNestedMeta) -> Result<Option<LitStr>> {
    if !meta.input.peek(Paren) {
        return meta.value()?.parse().map(Some);
    }
    let mut found = None;
    meta.parse_nested_meta(|half| {
        let text: LitStr = half.value()?.parse()?;
        if half.path.is_ident("deserialize") {
            found = Some(text);
        }
        Ok(())
    })?;
    Ok(found)
}

fn case(meta: &ParseNestedMeta) -> Result<Option<Case>> {
    // serde itself complains about a case that does not exist.
    Ok(name(meta)?.and_then(|name| Case::read(&name.value())))
}

fn skip(meta: &ParseNestedMeta) -> Result<()> {
    if meta.input.peek(syn::Token![=]) {
        meta.value()?.parse::<syn::Expr>()?;
    } else if meta.input.peek(Paren) {
        meta.parse_nested_meta(|inner| skip(&inner))?;
    }
    Ok(())
}

/// The cases of `rename_all`.
#[derive(Clone, Copy)]
pub enum Case {
    Lower,
    Upper,
    Pascal,
    Camel,
    Snake,
    ScreamingSnake,
    Kebab,
    ScreamingKebab,
}

impl Case {
    fn read(name: &str) -> Option<Self> {
        Some(match name {
            "lowercase" => Case::Lower,
            "UPPERCASE" => Case::Upper,
            "PascalCase" => Case::Pascal,
            "camelCase" => Case::Camel,
            "snake_case" => Case::Snake,
            "SCREAMING_SNAKE_CASE" => Case::ScreamingSnake,
            "kebab-case" => Case::Kebab,
            "SCREAMING-KEBAB-CASE" => Case::ScreamingKebab,
            _ => return None,
        })
    }

    /// A field, which is written in `snake_case` in Rust.
    pub fn field(self, name: &str) -> String {
        match self {
            Case::Lower | Case::Snake => name.into(),
            Case::Upper | Case::ScreamingSnake => name.to_ascii_uppercase(),
            Case::Pascal => name.split('_').map(capital).collect(),
            Case::Camel => small(&Case::Pascal.field(name)),
            Case::Kebab => name.replace('_', "-"),
            Case::ScreamingKebab => name.to_ascii_uppercase().replace('_', "-"),
        }
    }

    /// A variant, which is written in `PascalCase` in Rust.
    pub fn variant(self, name: &str) -> String {
        match self {
            Case::Pascal => name.into(),
            Case::Lower => name.to_ascii_lowercase(),
            Case::Upper => name.to_ascii_uppercase(),
            Case::Camel => small(name),
            _ => {
                let mut snake = String::new();
                for (i, letter) in name.char_indices() {
                    if i > 0 && letter.is_uppercase() {
                        snake.push('_');
                    }
                    snake.push(letter.to_ascii_lowercase());
                }
                self.field(&snake)
            }
        }
    }
}

fn capital(word: &str) -> String {
    let mut letters = word.chars();
    letters
        .next()
        .map(|c| c.to_ascii_uppercase())
        .into_iter()
        .chain(letters)
        .collect()
}

fn small(word: &str) -> String {
    let mut letters = word.chars();
    letters
        .next()
        .map(|c| c.to_ascii_lowercase())
        .into_iter()
        .chain(letters)
        .collect()
}
