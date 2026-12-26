//! What a live query reads, from the options the client sent.

use kernel::{Error, Result};
use serde_json::{Map, Value};

/// What a live query reads.
#[derive(Clone, Debug, PartialEq)]
pub struct LiveQuery {
    pub table: String,
    pub(crate) params: Vec<(String, String)>,
    pub(crate) limit: u64,
    pub(crate) offset: u64,
}

impl LiveQuery {
    /// The client's options, as `/rest/v1` takes them.
    pub fn read(table: &str, query: &Map<String, Value>) -> Result<Self> {
        let bad = |text: String| Error::invalid(text).code("bad_request");
        let text = |v: &Value| match v {
            Value::String(s) => s.clone(),
            other => other.to_string(),
        };
        let number = |name: &str, or: u64, least: u64, most: u64| match query
            .get(name)
            .filter(|v| !v.is_null())
        {
            None => Ok(or),
            Some(v) => v
                .as_u64()
                .or_else(|| v.as_str()?.parse().ok())
                .filter(|n| (least..=most).contains(n))
                .ok_or_else(|| bad(format!("{name} is a number from {least} to {most}."))),
        };
        let mut params = Vec::new();
        for (name, value) in query.iter().filter(|(_, v)| !v.is_null()) {
            match name.as_str() {
                "filter" => {
                    for (field, value) in value
                        .as_object()
                        .ok_or_else(|| bad("filter is an object: field and value.".into()))?
                    {
                        params.push((format!("filter[{field}]"), text(value)));
                    }
                }
                "sort" | "select" | "q" => params.push((name.clone(), text(value))),
                "limit" | "offset" => {}
                other => {
                    return Err(bad(format!(
                        "A live query knows no \"{other}\": filter, sort, select, q, \
                         limit and offset."
                    )));
                }
            }
        }
        params.sort();
        Ok(Self {
            table: table.into(),
            params,
            limit: number("limit", 20, 1, 200)?,
            offset: number("offset", 0, 0, 1_000_000)?,
        })
    }

    /// The pages that hold these rows: one when the offset starts a page, else two.
    pub(crate) fn pages(&self) -> std::ops::RangeInclusive<u64> {
        self.offset / self.limit + 1..=(self.offset + self.limit - 1) / self.limit + 1
    }

    /// One page of it, as an address of our own.
    pub(crate) fn path(&self, page: u64) -> Result<String> {
        let mut url = reqwest::Url::parse("http://x/rest/v1").map_err(Error::internal)?;
        url.path_segments_mut()
            .map_err(|()| Error::internal("a path"))?
            .push(&self.table);
        url.query_pairs_mut()
            .extend_pairs(&self.params)
            .append_pair("page", &page.to_string())
            .append_pair("per_page", &self.limit.to_string())
            .append_pair("count", "true");
        Ok(format!(
            "{}?{}",
            url.path(),
            url.query().unwrap_or_default()
        ))
    }
}
