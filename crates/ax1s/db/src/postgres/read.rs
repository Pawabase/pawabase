//! Values on their way from Postgres.

use crate::{Record, Result, Value, error};
use chrono::{DateTime, NaiveDate, NaiveDateTime, NaiveTime, Utc};
use std::{error::Error, sync::Arc};
use tokio_postgres::{
    Column, Row,
    types::{FromSql, Kind, Type},
};
use uuid::Uuid;

type Fault = Box<dyn Error + Sync + Send>;

pub fn names(columns: &[Column]) -> Arc<[String]> {
    columns.iter().map(|column| column.name().to_owned()).collect()
}

pub fn record(row: &Row, names: &Arc<[String]>) -> Result<Record> {
    let values = (0..row.len())
        .map(|i| match row.try_get::<_, Option<Value>>(i) {
            Ok(value) => Ok(value.unwrap_or(Value::Null)),
            Err(error) => Err(error::other(error)),
        })
        .collect::<Result<_>>()?;
    Ok(Record::new(names.clone(), values))
}

impl<'a> FromSql<'a> for Value {
    fn from_sql(ty: &Type, raw: &'a [u8]) -> Result<Self, Fault> {
        Ok(match *ty {
            Type::BOOL => Value::Bool(bool::from_sql(ty, raw)?),
            Type::INT2 => Value::Int(i16::from_sql(ty, raw)?.into()),
            Type::INT4 => Value::Int(i32::from_sql(ty, raw)?.into()),
            Type::INT8 => Value::Int(i64::from_sql(ty, raw)?),
            Type::OID => Value::Int(u32::from_sql(ty, raw)?.into()),
            Type::FLOAT4 => Value::Float(f32::from_sql(ty, raw)?.into()),
            Type::FLOAT8 => Value::Float(f64::from_sql(ty, raw)?),
            Type::BYTEA => Value::Bytes(raw.to_vec()),
            Type::JSON => Value::Json(serde_json::from_slice(raw)?),
            // The first byte is the version.
            Type::JSONB => Value::Json(serde_json::from_slice(raw.get(1..).unwrap_or_default())?),
            Type::TIMESTAMPTZ => Value::Time(DateTime::<Utc>::from_sql(ty, raw)?),
            Type::TIMESTAMP => Value::Time(NaiveDateTime::from_sql(ty, raw)?.and_utc()),
            Type::DATE => Value::Text(NaiveDate::from_sql(ty, raw)?.to_string()),
            Type::TIME => Value::Text(NaiveTime::from_sql(ty, raw)?.to_string()),
            Type::UUID => Value::Uuid(Uuid::from_sql(ty, raw)?),
            Type::NUMERIC => Value::Text(numeric(raw).ok_or("this is not a decimal")?),
            Type::VOID => Value::Null,
            _ => match ty.kind() {
                Kind::Array(_) => Value::Array(
                    Vec::<Option<Value>>::from_sql(ty, raw)?
                        .into_iter()
                        .map(|value| value.unwrap_or(Value::Null))
                        .collect(),
                ),
                Kind::Domain(inner) => Value::from_sql(inner, raw)?,
                Kind::Enum(_) => Value::Text(std::str::from_utf8(raw)?.to_owned()),
                _ if String::accepts(ty) => Value::Text(String::from_sql(ty, raw)?),
                _ => {
                    return Err(format!(
                        "a column of type {ty} cannot be read. Write `column::text` in the query"
                    )
                    .into());
                }
            },
        })
    }

    fn accepts(_: &Type) -> bool {
        true
    }
}

/// An exact decimal: groups of four digits, and where the point stands.
fn numeric(raw: &[u8]) -> Option<String> {
    let word = |i: usize| Some(i16::from_be_bytes(raw.get(i * 2..i * 2 + 2)?.try_into().ok()?));
    let (groups, weight, sign, scale) = (word(0)?, word(1)?, word(2)? as u16, word(3)?);
    match sign {
        0xC000 => return Some("NaN".into()),
        0xD000 => return Some("Infinity".into()),
        0xF000 => return Some("-Infinity".into()),
        _ => {}
    }
    let group = |i: i32| match usize::try_from(i) {
        Ok(at) if i < i32::from(groups) => word(at + 4),
        _ => Some(0),
    };
    let weight = i32::from(weight);
    let mut text = String::new();
    if weight < 0 {
        text.push('0');
    }
    for i in 0..=weight {
        let digits = group(i)?;
        text.push_str(&if i == 0 { digits.to_string() } else { format!("{digits:04}") });
    }
    let scale = usize::try_from(scale).ok()?;
    if scale > 0 {
        let mut fraction = String::new();
        let mut i = weight + 1;
        while fraction.len() < scale {
            fraction.push_str(&format!("{:04}", group(i)?));
            i += 1;
        }
        fraction.truncate(scale);
        text.push('.');
        text.push_str(&fraction);
    }
    if sign == 0x4000 {
        text.insert(0, '-');
    }
    Some(text)
}
