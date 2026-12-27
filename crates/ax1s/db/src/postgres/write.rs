//! Values on their way to Postgres.

use crate::Value;
use bytes::{BufMut, BytesMut};
use std::error::Error;
use tokio_postgres::types::{Format, IsNull, ToSql, Type, to_sql_checked};

type Fault = Box<dyn Error + Sync + Send>;

/// Numbers, bools and bytes are sent as they are. Everything else is sent as text, and Postgres
/// reads it as whatever the column is: a UUID, a date, a decimal, the value of an enum.
impl ToSql for Value {
    fn to_sql(&self, ty: &Type, out: &mut BytesMut) -> Result<IsNull, Fault> {
        if matches!(self, Value::Null) {
            return Ok(IsNull::Yes);
        }
        if !binary(self, ty) {
            out.put_slice(self.clone().into_text().as_bytes());
            return Ok(IsNull::No);
        }
        match (self, ty) {
            (Value::Int(n), &Type::INT2) => out.put_i16((*n).try_into()?),
            (Value::Int(n), &Type::INT4) => out.put_i32((*n).try_into()?),
            (Value::Int(n), &Type::FLOAT4) => out.put_f32(*n as f32),
            (Value::Int(n), &Type::FLOAT8) => out.put_f64(*n as f64),
            (Value::Int(n), _) => out.put_i64(*n),
            (Value::Float(n), &Type::FLOAT4) => out.put_f32(*n as f32),
            (Value::Float(n), _) => out.put_f64(*n),
            (Value::Bool(b), _) => out.put_u8(u8::from(*b)),
            (Value::Text(text), _) => out.put_slice(text.as_bytes()),
            (Value::Bytes(bytes), _) => out.put_slice(bytes),
            (Value::Uuid(id), _) => out.put_slice(id.as_bytes()),
            (other, ty) => return Err(format!("{} cannot be sent as {ty}", other.name()).into()),
        }
        Ok(IsNull::No)
    }

    fn accepts(_: &Type) -> bool {
        true
    }

    fn encode_format(&self, ty: &Type) -> Format {
        if binary(self, ty) { Format::Binary } else { Format::Text }
    }

    to_sql_checked!();
}

fn binary(value: &Value, ty: &Type) -> bool {
    match value {
        Value::Null => true,
        Value::Int(_) => {
            matches!(*ty, Type::INT2 | Type::INT4 | Type::INT8 | Type::FLOAT4 | Type::FLOAT8)
        }
        Value::Float(_) => matches!(*ty, Type::FLOAT4 | Type::FLOAT8),
        Value::Bool(_) => *ty == Type::BOOL,
        Value::Text(_) => matches!(*ty, Type::TEXT | Type::VARCHAR | Type::BPCHAR | Type::NAME),
        Value::Bytes(_) => *ty == Type::BYTEA,
        Value::Uuid(_) => *ty == Type::UUID,
        _ => false,
    }
}
