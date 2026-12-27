//! A piece of SQL and the values that belong to it, kept apart.

use crate::{Engine, Error, Result, ToValue, Value};
use std::ops::{Add, AddAssign};

/// SQL with its values beside it. Made by [`sql!`](crate::sql), and joined with `+=`.
///
/// ```
/// use ax1s_db::sql;
/// let city = Some("Lagos");
///
/// let mut query = sql!("select * from users where true");
/// if let Some(city) = city {
///     query += sql!(" and city = {city}");
/// }
/// ```
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Sql {
    text: String,
    /// Where in the text values stand, and which of them stands there.
    places: Vec<(usize, usize)>,
    values: Vec<Value>,
    /// The text says itself where its values stand: `$1`, `$2`.
    numbered: bool,
}

impl Sql {
    /// Text that is not known when you compile, such as the name of a table.
    ///
    /// **It is not checked or quoted.** Never put in it what someone sent you.
    pub fn raw(text: impl Into<String>) -> Self {
        Self { text: text.into(), ..Self::default() }
    }

    /// Text made while running, that already says where its values stand: `$1` is the first.
    /// For Postgres only.
    ///
    /// ```
    /// use ax1s_db::Sql;
    /// let (column, name) = ("name", "Ada");
    /// let query = Sql::numbered(format!("select * from users where {column} = $1"), &[&name]);
    /// ```
    ///
    /// **The text is not checked**, like that of [`Sql::raw`].
    pub fn numbered(text: impl Into<String>, values: &[&(dyn ToValue + Sync)]) -> Self {
        let values = values.iter().map(|value| value.to_value()).collect();
        Self { text: text.into(), values, numbered: true, ..Self::default() }
    }

    /// Adds text, as it is.
    pub fn text(&mut self, text: &str) -> &mut Self {
        self.text.push_str(text);
        self
    }

    /// Adds a value, a [`list`], or another piece of SQL.
    pub fn bind(&mut self, value: impl Bind) -> &mut Self {
        value.bind(self);
        self
    }

    /// How many values there are.
    pub fn count(&self) -> usize {
        self.values.len()
    }

    /// The text, without its values.
    pub fn as_str(&self) -> &str {
        &self.text
    }

    /// The first word, in small letters.
    #[cfg(feature = "sqlite")]
    pub(crate) fn first_word(&self) -> String {
        let word = self.text.trim_start().split(|c: char| !c.is_ascii_alphabetic()).next();
        word.unwrap_or_default().to_ascii_lowercase()
    }

    /// The text for this database, and the values in order.
    pub(crate) fn render(self, engine: Engine) -> Result<(String, Vec<Value>)> {
        if let Some(Value::Wrong(why)) = self.values.iter().find(|v| matches!(v, Value::Wrong(_))) {
            return Err(Error::internal(why.clone()));
        }
        if self.numbered && engine != Engine::Postgres {
            return Err(Error::internal("Only Postgres takes the SQL of `Sql::numbered`."));
        }
        if self.places.is_empty() {
            return Ok((self.text, self.values));
        }
        let mut text = String::with_capacity(self.text.len() + self.places.len() * 4);
        let mut from = 0;
        for (place, value) in &self.places {
            text.push_str(&self.text[from..*place]);
            from = *place;
            match engine {
                Engine::Postgres => {
                    text.push('$');
                    text.push_str(&(value + 1).to_string());
                }
                Engine::MySql | Engine::Sqlite => text.push('?'),
            }
        }
        text.push_str(&self.text[from..]);
        // A `?` has no number: a value that stands in two places is sent twice.
        let each_once = self.places.iter().enumerate().all(|(i, (_, value))| i == *value);
        if engine == Engine::Postgres || each_once {
            return Ok((text, self.values));
        }
        Ok((text, self.places.iter().map(|(_, value)| self.values[*value].clone()).collect()))
    }
}

impl AddAssign for Sql {
    fn add_assign(&mut self, other: Sql) {
        let (start, first) = (self.text.len(), self.values.len());
        self.text.push_str(&other.text);
        self.places.extend(other.places.into_iter().map(|(at, i)| (at + start, i + first)));
        self.values.extend(other.values);
        if other.numbered && first > 0 {
            let why = "`Sql::numbered` can only be the beginning of a query.";
            self.values.push(Value::Wrong(why.into()));
        }
        self.numbered |= other.numbered;
    }
}

impl Add for Sql {
    type Output = Sql;

    fn add(mut self, other: Sql) -> Sql {
        self += other;
        self
    }
}

/// What may stand between braces in [`sql!`](crate::sql): a value, a [`list`] or more SQL.
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot stand in a query",
    note = "wrap it in `Json(…)` to keep it as JSON, use `list(…)` for `in (…)`, or implement `ToValue`"
)]
pub trait Bind {
    /// Adds itself to the end of the query.
    fn bind(&self, sql: &mut Sql);

    /// Adds itself once more. `first` is the number its value got the first time, from 0.
    #[doc(hidden)]
    fn again(&self, sql: &mut Sql, first: usize) {
        let _ = first;
        self.bind(sql);
    }
}

impl<T: ToValue + ?Sized> Bind for T {
    fn bind(&self, sql: &mut Sql) {
        sql.places.push((sql.text.len(), sql.values.len()));
        sql.values.push(self.to_value());
    }

    fn again(&self, sql: &mut Sql, first: usize) {
        sql.places.push((sql.text.len(), first));
    }
}

impl Bind for Sql {
    fn bind(&self, sql: &mut Sql) {
        *sql += self.clone();
    }
}

impl Bind for &Sql {
    fn bind(&self, sql: &mut Sql) {
        *sql += (*self).clone();
    }
}

/// Several values with commas between them. Made by [`list`].
#[derive(Debug, Clone)]
pub struct List(Vec<Value>);

/// Several values, for `in (…)`. With none, nothing matches.
///
/// ```
/// use ax1s_db::{list, sql};
/// let ids = [1, 2, 3];
/// let query = sql!("select * from users where id in ({list(ids)})");
/// ```
pub fn list<T: ToValue>(values: impl IntoIterator<Item = T>) -> List {
    List(values.into_iter().map(|value| value.to_value()).collect())
}

impl Bind for List {
    fn bind(&self, sql: &mut Sql) {
        if self.0.is_empty() {
            sql.text.push_str("null");
        }
        for (i, value) in self.0.iter().enumerate() {
            if i > 0 {
                sql.text.push_str(", ");
            }
            sql.places.push((sql.text.len(), sql.values.len()));
            sql.values.push(value.clone());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sql;

    #[test]
    fn values_never_reach_the_text() {
        let name = "x'; drop table users; --".to_owned();
        let more = sql!("c = {name.len()}");
        let mut query = sql!("select '{{}}' from t where a = {name}");
        query += sql!(" and b in ({list([1, 2])}) and {more}");
        let (text, values) = query.clone().render(Engine::Postgres).unwrap();
        assert_eq!(text, "select '{}' from t where a = $1 and b in ($2, $3) and c = $4");
        assert_eq!(values, [name.to_value(), 1.to_value(), 2.to_value(), 24.to_value()]);
        let (text, _) = query.render(Engine::Sqlite).unwrap();
        assert_eq!(text, "select '{}' from t where a = ? and b in (?, ?) and c = ?");
    }

    #[test]
    fn a_value_named_twice_is_sent_once() {
        let (a, b) = (1, 2);
        let query = sql!("x = {a} or y = {b} or z = {a}") + sql!(" or w = {b}");
        let (text, values) = query.clone().render(Engine::Postgres).unwrap();
        assert_eq!(text, "x = $1 or y = $2 or z = $1 or w = $3");
        assert_eq!(values, [1.to_value(), 2.to_value(), 2.to_value()]);
        let (_, values) = query.render(Engine::MySql).unwrap();
        assert_eq!(values, [1, 2, 1, 2].map(|n| n.to_value()));
    }

    #[test]
    fn numbered_text_goes_first() {
        let query = Sql::numbered("a = $1", &[&1]) + sql!(" and b = {2}");
        let (text, values) = query.clone().render(Engine::Postgres).unwrap();
        assert_eq!((text.as_str(), values.len()), ("a = $1 and b = $2", 2));
        assert!(query.clone().render(Engine::MySql).is_err());
        assert!((sql!("c = {3}") + query).render(Engine::Postgres).is_err());
    }
}
