//! What an address asks for: filters, order, pages, which fields and what to bring along.

use kernel::{Error, Result};

/// Filters in one address.
const MOST_FILTERS: usize = 30;

/// Rows on one page.
pub const MOST_ROWS: i64 = 200;

/// What an address asks for.
#[derive(Debug, Default)]
pub struct RowQuery {
    pub filters: Vec<(String, FilterOperator, String)>,
    /// `(field, descending)`
    pub sort: Vec<(String, bool)>,
    pub select: Option<Vec<String>>,
    pub expand: Vec<Expansion>,
    pub search: Option<String>,
    pub page: i64,
    pub per_page: i64,
    pub count: bool,
    /// From the last page's `next`; empty asks for the first.
    pub cursor: Option<String>,
    pub on_conflict: Vec<String>,
}

/// How a filter compares: `eq.5`, `in.1,2`, `is.null`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FilterOperator {
    Eq,
    Neq,
    Gt,
    Gte,
    Lt,
    Lte,
    Like,
    Ilike,
    In,
    Nin,
    Is,
    IsNot,
    Has,
}

/// A linked row, or a list of them, to bring along, and what to bring along with those.
#[derive(Clone, Debug, PartialEq)]
pub struct Expansion {
    pub name: String,
    pub inside: Vec<Expansion>,
}

impl RowQuery {
    /// Reads the options of an address. A name that means nothing is passed over, as other parts
    /// of the address may be for a proxy or a cache.
    pub fn read(query: &[(String, String)]) -> Result<Self> {
        let mut ask = Self {
            page: 1,
            per_page: 20,
            ..Self::default()
        };
        let words = |v: &str| -> Vec<String> {
            v.split(',')
                .map(str::trim)
                .filter(|p| !p.is_empty())
                .map(str::to_owned)
                .collect()
        };
        let number = |name: &str, v: &str| {
            v.parse::<i64>()
                .ok()
                .filter(|n| *n >= 1)
                .ok_or_else(|| Error::invalid(format!("{name} must be a number from 1.")))
        };
        let yes = |v: &str| v == "true" || v == "1";
        for (name, value) in query {
            match name.as_str() {
                "page" => ask.page = number(name, value)?.min(1_000_000),
                "per_page" => ask.per_page = number(name, value)?.min(MOST_ROWS),
                "paginate" => {
                    if value == "false" {
                        ask.per_page = MOST_ROWS;
                    }
                }
                "sort" => {
                    ask.sort = words(value)
                        .into_iter()
                        .map(|f| match f.strip_prefix('-') {
                            Some(f) => (f.to_owned(), true),
                            None => (f.trim_start_matches('+').to_owned(), false),
                        })
                        .collect()
                }
                "select" => ask.select = Some(words(value)).filter(|w| !w.is_empty()),
                "expand" => {
                    for path in words(value) {
                        add_expansion(&mut ask.expand, &path, 0)?;
                    }
                }
                "q" => {
                    ask.search = Some(value.trim().chars().take(200).collect::<String>())
                        .filter(|q| !q.is_empty())
                }
                "count" => ask.count = yes(value),
                "cursor" => ask.cursor = Some(value.clone()),
                "on_conflict" => ask.on_conflict = words(value),
                _ => {
                    if let Some(field) = name
                        .strip_prefix("filter[")
                        .and_then(|n| n.strip_suffix(']'))
                    {
                        let (op, value) = match value
                            .split_once('.')
                            .and_then(|(op, rest)| Some((FilterOperator::read(op)?, rest)))
                        {
                            Some((op, rest)) => (op, rest),
                            None => (FilterOperator::Eq, value.as_str()),
                        };
                        ask.filters.push((field.to_owned(), op, value.to_owned()));
                    }
                }
            }
        }
        if ask.filters.len() > MOST_FILTERS || ask.sort.len() > 6 {
            return Err(Error::invalid(
                "That is too many filters or fields to sort by.",
            ));
        }
        Ok(ask)
    }
}

/// Adds a path such as `author.company` to what is brought along, four links deep at most.
fn add_expansion(list: &mut Vec<Expansion>, path: &str, depth: usize) -> Result<()> {
    if depth > 3 || list.len() > 10 {
        return Err(Error::invalid("That expands too much at once."));
    }
    let (name, rest) = path
        .split_once('.')
        .map_or((path, None), |(n, r)| (n, Some(r)));
    if !list.iter().any(|e| e.name == name) {
        list.push(Expansion {
            name: name.to_owned(),
            inside: vec![],
        });
    }
    let found = list
        .iter_mut()
        .find(|e| e.name == name)
        .expect("just added");
    rest.map_or(Ok(()), |rest| {
        add_expansion(&mut found.inside, rest, depth + 1)
    })
}

impl FilterOperator {
    /// The operator by its name.
    pub(crate) fn read(name: &str) -> Option<Self> {
        Some(match name {
            "eq" => Self::Eq,
            "neq" => Self::Neq,
            "gt" => Self::Gt,
            "gte" => Self::Gte,
            "lt" => Self::Lt,
            "lte" => Self::Lte,
            "like" => Self::Like,
            "ilike" => Self::Ilike,
            "in" => Self::In,
            "nin" => Self::Nin,
            "is" => Self::Is,
            "isnot" => Self::IsNot,
            "has" => Self::Has,
            _ => return None,
        })
    }
}
