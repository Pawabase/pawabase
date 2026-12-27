//! The SQL that differs between databases.

use super::Row;
use ax1s_db::{Engine, Sql, sql};

/// Puts entries in, over those that are there.
pub(super) fn put(engine: Engine, rows: &[Row<'_>]) -> Sql {
    let mut query = sql!("insert into ax1s_cache (name, value, gone) values ");
    for (i, Row { name, value, gone }) in rows.iter().enumerate() {
        query.text(if i == 0 { "" } else { ", " });
        query += sql!("({name}, {value}, {gone})");
    }
    query.text(match engine {
        Engine::MySql => " as new on duplicate key update value = new.value, gone = new.gone",
        _ => " on conflict (name) do update set value = excluded.value, gone = excluded.gone",
    });
    query
}

/// Notes the tags of entries: tag, name and when it is gone.
pub(super) fn put_tags(engine: Engine, rows: &[(&str, &str, i64)]) -> Sql {
    let mut query = sql!("insert into ax1s_cache_tags (tag, name, gone) values ");
    for (i, (tag, name, gone)) in rows.iter().enumerate() {
        query.text(if i == 0 { "" } else { ", " });
        query += sql!("({tag}, {name}, {gone})");
    }
    query.text(match engine {
        Engine::MySql => " as new on duplicate key update gone = new.gone",
        _ => " on conflict (tag, name) do update set gone = excluded.gone",
    });
    query
}

/// Puts an entry in if there is none, and changes one row if it did. In MySQL, one that expired
/// must be deleted first.
pub(super) fn add(engine: Engine, row: &Row<'_>, now: i64) -> Sql {
    let Row { name, value, gone } = row;
    match engine {
        Engine::MySql => {
            sql!(
                "insert ignore into ax1s_cache (name, value, gone) values ({name}, {value}, {gone})"
            )
        }
        _ => sql!(
            "insert into ax1s_cache as c (name, value, gone) values ({name}, {value}, {gone})
             on conflict (name) do update set value = excluded.value, gone = excluded.gone
             where c.gone <= {now}"
        ),
    }
}

/// Makes room for [`add`], in MySQL.
pub(super) fn remove_expired(name: &str, now: i64) -> Sql {
    sql!("delete from ax1s_cache where name = {name} and gone <= {now}")
}

/// Adds to a number, or puts it in. When what is there is not a number, the new value is null,
/// and the table does not take that. Only MySQL cannot give the result back.
pub(super) fn increment(engine: Engine, name: &str, by: i64, gone: i64, now: i64) -> Sql {
    let text = by.to_string();
    match engine {
        Engine::Postgres => sql!(
            "insert into ax1s_cache as c (name, value, gone) values ({name}, {text}, {gone})
             on conflict (name) do update set
               value = case when c.gone <= {now} then excluded.value
                 when c.value ~ '^-?[0-9]{{1,19}}$' then (c.value::bigint + {by})::text end,
               gone = case when c.gone <= {now} then excluded.gone else c.gone end
             returning value"
        ),
        Engine::MySql => sql!(
            "insert into ax1s_cache (name, value, gone) values ({name}, {text}, {gone}) as new
             on duplicate key update
               value = case when ax1s_cache.gone <= {now} then new.value
                 when regexp_like(ax1s_cache.value, '^-?[0-9]{{1,19}}$')
                 then cast(cast(ax1s_cache.value as signed) + {by} as char) end,
               gone = case when ax1s_cache.gone <= {now} then new.gone else ax1s_cache.gone end"
        ),
        // SQLite would make a number that is too large into one with a comma.
        _ => sql!(
            "insert into ax1s_cache as c (name, value, gone) values ({name}, {text}, {gone})
             on conflict (name) do update set
               value = case when c.gone <= {now} then excluded.value
                 when cast(cast(c.value as integer) as text) = c.value
                   and typeof(cast(c.value as integer) + {by}) = 'integer'
                 then cast(cast(c.value as integer) + {by} as text) end,
               gone = case when c.gone <= {now} then excluded.gone else c.gone end
             returning value"
        ),
    }
}

/// Everything that begins with this.
pub(super) fn clear(engine: Engine, table: &str, prefix: &str) -> Sql {
    let mut query = Sql::raw(format!("delete from {table}"));
    if !prefix.is_empty() {
        let length = match engine {
            Engine::MySql => prefix.len(),
            _ => prefix.chars().count(),
        };
        query.text(&format!(" where substr(name, 1, {length}) = "));
        query += sql!("{prefix}");
    }
    query
}

/// Deletes a few of those whose time is over.
pub(super) fn sweep(engine: Engine, now: i64) -> [Sql; 2] {
    let some = |table: &str, key: &str| {
        let mut query = Sql::raw(format!("delete from {table} where "));
        if engine != Engine::MySql {
            query.text(&format!("({key}) in (select {key} from {table} where "));
        }
        query += sql!("gone <= {now} limit 500");
        query.text(match engine {
            Engine::MySql => "",
            Engine::Postgres => " for update skip locked)",
            _ => ")",
        });
        query
    };
    [some("ax1s_cache", "name"), some("ax1s_cache_tags", "tag, name")]
}
