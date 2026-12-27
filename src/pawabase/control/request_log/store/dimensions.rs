//! Counts by route, address, key, country, status and program.

use crate::engine::Result;
use deadpool_postgres::GenericClient;
use serde_json::json;

use super::column;
use crate::control::request_log::dimensions::Dimensions;

/// Adds the counts to those already there.
pub async fn dimensions(client: &impl GenericClient, dimensions: Dimensions) -> Result<()> {
    if dimensions.is_empty() {
        return Ok(());
    }
    let rows = dimensions.into_sorted();
    // Postgres has no array of arrays with rows of their own, so each list of groups goes as JSON
    // and becomes an array again in the statement.
    let latency = column!(rows, |(_, sum)| json!(sum.latency));
    let statement = client
        .prepare_cached(
            "INSERT INTO control.dims AS x
            SELECT b, d, name, n, us, bi, bo,
                ARRAY(SELECT jsonb_array_elements_text(lat)::bigint), e4, e5
            FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::bigint[], $5::bigint[],
                $6::bigint[], $7::bigint[], $8::jsonb[], $9::bigint[], $10::bigint[])
                u(b, d, name, n, us, bi, bo, lat, e4, e5)
            ON CONFLICT (dim, bucket, name) DO UPDATE SET n = x.n + excluded.n,
                dur_us = x.dur_us + excluded.dur_us,
                bytes_in = x.bytes_in + excluded.bytes_in,
                bytes_out = x.bytes_out + excluded.bytes_out,
                lat = control.plus(x.lat, excluded.lat),
                e4 = x.e4 + excluded.e4, e5 = x.e5 + excluded.e5",
        )
        .await?;
    client
        .execute(
            &statement,
            &[
                &column!(rows, |(key, _)| key.0),
                &column!(rows, |(key, _)| key.1),
                &column!(rows, |(key, _)| &key.2),
                &column!(rows, |(_, sum)| sum.count),
                &column!(rows, |(_, sum)| sum.us),
                &column!(rows, |(_, sum)| sum.bytes_in),
                &column!(rows, |(_, sum)| sum.bytes_out),
                &latency,
                &column!(rows, |(_, sum)| sum.refused),
                &column!(rows, |(_, sum)| sum.failed),
            ],
        )
        .await?;
    Ok(())
}
