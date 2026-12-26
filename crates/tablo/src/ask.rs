//! What an address asks for: filters, order, pages, which fields and what to bring along.

use kernel::{Error, Result, catalog::Table, policy::{Kind, Params, ident}};

const MOST_FILTERS: usize = 30;
pub const MOST_ROWS: i64 = 200;

#[derive(Debug, Default)]
pub struct Ask {
    pub filters: Vec<(String, Op, String)>,
    /// `(field, descending)`
    pub sort: Vec<(String, bool)>,
    pub select: Option<Vec<String>>,
    pub expand: Vec<Expand>,
    pub search: Option<String>,
    pub page: i64,
    pub per_page: i64,
    pub count: bool,
    /// From the last page's `next`; empty asks for the first.
    pub cursor: Option<String>,
    pub on_conflict: Vec<String>,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op { Eq, Neq, Gt, Gte, Lt, Lte, Like, Ilike, In, Nin, Is, IsNot, Has }
#[derive(Clone, Debug, PartialEq)]
pub struct Expand { pub name: String, pub inside: Vec<Expand> }

impl Ask {
    pub fn read(query: &[(String, String)]) -> Result<Self> {
        let mut ask = Self { page: 1, per_page: 20, ..Self::default() };
        let words = |v: &str| -> Vec<String> { v.split(',').map(str::trim).filter(|p| !p.is_empty()).map(str::to_owned).collect() };
        let number = |name: &str, v: &str| v.parse::<i64>().ok().filter(|n| *n >= 1).ok_or_else(|| Error::invalid(format!("{name} must be a number from 1.")));
        let yes = |v: &str| v == "true" || v == "1";
        for (name, value) in query {
            match name.as_str() {
                "page" => ask.page = number(name, value)?.min(1_000_000),
                "per_page" => ask.per_page = number(name, value)?.min(MOST_ROWS),
                "paginate" => if value == "false" { ask.per_page = MOST_ROWS; },
                "sort" => ask.sort = words(value).into_iter().map(|f| match f.strip_prefix('-') { Some(f) => (f.to_owned(), true), None => (f.trim_start_matches('+').to_owned(), false) }).collect(),
                "select" => ask.select = Some(words(value)).filter(|w| !w.is_empty()),
                "expand" => for path in words(value) { add(&mut ask.expand, &path, 0)?; },
                "q" => ask.search = Some(value.trim().chars().take(200).collect::<String>()).filter(|q| !q.is_empty()),
                "count" => ask.count = yes(value),
                "cursor" => ask.cursor = Some(value.clone()),
                "on_conflict" => ask.on_conflict = words(value),
                _ => if let Some(field) = name.strip_prefix("filter[").and_then(|n| n.strip_suffix(']')) {
                    let (op, value) = match value.split_once('.').and_then(|(op, rest)| Some((Op::read(op)?, rest))) { Some((op, rest)) => (op, rest), None => (Op::Eq, value.as_str()) };
                    ask.filters.push((field.to_owned(), op, value.to_owned()));
                },
            }
        }
        if ask.filters.len() > MOST_FILTERS || ask.sort.len() > 6 { return Err(Error::invalid("That is too many filters or fields to sort by.")); }
        Ok(ask)
    }
}
fn add(list: &mut Vec<Expand>, path: &str, depth: usize) -> Result<()> {
    if depth > 3 || list.len() > 10 { return Err(Error::invalid("That expands too much at once.")); }
    let (name, rest) = path.split_once('.').map_or((path, None), |(n, r)| (n, Some(r)));
    if !list.iter().any(|e| e.name == name) { list.push(Expand { name: name.to_owned(), inside: vec![] }); }
    let found = list.iter_mut().find(|e| e.name == name).expect("just added");
    rest.map_or(Ok(()), |rest| add(&mut found.inside, rest, depth + 1))
}
impl Op {
    fn read(name: &str) -> Option<Self> {
        Some(match name { "eq" => Self::Eq, "neq" => Self::Neq, "gt" => Self::Gt, "gte" => Self::Gte, "lt" => Self::Lt, "lte" => Self::Lte, "like" => Self::Like, "ilike" => Self::Ilike,
            "in" => Self::In, "nin" => Self::Nin, "is" => Self::Is, "isnot" => Self::IsNot, "has" => Self::Has, _ => return None })
    }
}
/// A field someone may see, or a sentence saying there is none by that name: a hidden one is not told apart.
pub fn field<'a>(table: &'a Table, name: &str, service: bool) -> Result<&'a kernel::catalog::Column> {
    table.column(name).filter(|_| service || !table.settings.hidden.iter().any(|h| h == name))
        .ok_or_else(|| Error::invalid(format!("{} has no field called \"{name}\".", table.name)).code("unknown_field"))
}
/// One filter as SQL about the row `alias`.
pub fn filter(table: &Table, alias: &str, (name, op, value): &(String, Op, String), service: bool, params: &mut Params) -> Result<String> {
    let bad = || Error::invalid(format!("\"{value}\" is not something \"{name}\" could be.")).code("invalid_filter");
    let (column, ty) = match name.split_once('.') {
        None => { let c = field(table, name, service)?; (format!("{alias}.{}", ident(&c.name)), c.ty.clone()) }
        // inside a JSON field, compared as text
        Some((outer, inner)) => {
            let c = field(table, outer, service)?;
            if Kind::of(&c.ty) != Kind::Json { return Err(Error::invalid(format!("\"{outer}\" has nothing inside it."))); }
            let path = params.list(inner.split('.').map(str::to_owned).collect());
            (format!("({alias}.{} #>> {path})", ident(&c.name)), "text".to_owned())
        }
    };
    let kind = Kind::of(&ty);
    let one = |params: &mut Params, text: &str| -> Result<String> { let place = params.text(kind.parse(text).ok_or_else(bad)?); Ok(if ty == "text" { place } else { format!("({place})::{ty}") }) };
    Ok(match op {
        Op::Eq if value == "null" && kind != Kind::Text => format!("{column} IS NULL"),
        Op::Eq | Op::Neq | Op::Gt | Op::Gte | Op::Lt | Op::Lte => {
            let sign = match op { Op::Eq => "=", Op::Neq => "<>", Op::Gt => ">", Op::Gte => ">=", Op::Lt => "<", _ => "<=" };
            format!("{column} {sign} {}", one(params, value)?)
        }
        Op::Like | Op::Ilike => { let place = params.text(value.replace('*', "%")); format!("{column}::text {} {place}", if *op == Op::Like { "LIKE" } else { "ILIKE" }) }
        Op::In | Op::Nin => {
            let list: Vec<String> = value.trim_start_matches('(').trim_end_matches(')').split(',').filter(|v| !v.is_empty()).map(|v| kind.parse(v.trim()).ok_or_else(bad)).collect::<Result<_>>()?;
            if list.len() > 500 { return Err(Error::invalid("A list in a filter holds at most 500 values.")); }
            let place = params.list(list);
            if *op == Op::In { format!("{column} = ANY(({place})::{ty}[])") } else { format!("{column} <> ALL(({place})::{ty}[])") }
        }
        Op::Is | Op::IsNot => {
            let what = match value.as_str() { "null" => "NULL", "true" if kind == Kind::Bool => "TRUE", "false" if kind == Kind::Bool => "FALSE", _ => return Err(bad()) };
            format!("{column} IS {}{what}", if *op == Op::Is { "" } else { "NOT " })
        }
        Op::Has => match &kind {
            Kind::List(inner) => { let place = params.text(inner.parse(value).ok_or_else(bad)?); format!("{column} @> ARRAY[{place}]::{ty}") }
            Kind::Json => { let place = params.text(serde_json::json!([value]).to_string()); format!("{column} @> ({place})::jsonb") }
            _ => return Err(Error::invalid(format!("\"{name}\" is not a list."))),
        },
    })
}
/// The words looked in, as one text. The search index is made on exactly this.
pub fn searched(table: &Table, alias: &str) -> Option<String> {
    let prefix = if alias.is_empty() { String::new() } else { format!("{alias}.") };
    let fields: Vec<String> = table.settings.search.iter().filter(|f| table.column(f).is_some()).map(|f| format!("coalesce({prefix}{}, '')", ident(f))).collect();
    (!fields.is_empty()).then(|| format!("to_tsvector('simple', {})", fields.join(" || ' ' || ")))
}
/// What someone typed as a search for all of its words, the last of which may be half written.
pub fn words(text: &str) -> Option<String> {
    let words: Vec<String> = text.split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).take(12).map(|w| format!("{}:*", w.to_lowercase())).collect();
    (!words.is_empty()).then(|| words.join(" & "))
}
