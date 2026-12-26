//! What an address and its headers may be.

use std::collections::BTreeMap;

use kernel::{App, Error, Result, net};
use serde_json::json;

use crate::names;

/// What is sent with every message beside our own headers. Their values are sealed: only their names are shown.
pub fn sealed_headers(
    app: &App,
    given: Option<&BTreeMap<String, String>>,
) -> Result<(Option<Vec<String>>, Option<Vec<u8>>)> {
    let Some(given) = given else {
        return Ok((None, None));
    };
    if given.len() > 20 {
        return Err(Error::invalid("At most 20 headers."));
    }
    for (name, value) in given {
        let low = name.to_ascii_lowercase();
        if http::HeaderName::from_bytes(low.as_bytes()).is_err()
            || http::HeaderValue::from_str(value).is_err()
            || value.len() > 4000
        {
            return Err(Error::invalid(format!(
                "\"{name}\" cannot be sent as a header."
            )));
        }
        if crate::wire::is_hop(&low)
            || low.starts_with("webhook-")
            || matches!(
                low.as_str(),
                "host" | "content-type" | "content-length" | "user-agent"
            )
        {
            return Err(Error::invalid(format!("The header {name} is ours.")));
        }
    }
    Ok((
        Some(given.keys().cloned().collect()),
        Some(
            app.seal
                .seal("webhook headers", json!(given).to_string().as_bytes()),
        ),
    ))
}

/// Refuses an address, events or a description that cannot be used.
pub fn check_endpoint(
    app: &App,
    url: Option<&str>,
    events: Option<&[String]>,
    description: Option<&str>,
) -> Result<()> {
    if let Some(url) = url {
        if url.len() > 2000 {
            return Err(Error::invalid("The address is too long.").code("invalid_url"));
        }
        net::check(url, app.settings.functions.private_network)?;
    }
    if let Some(events) = events {
        if events.is_empty() || events.len() > 50 {
            return Err(
                Error::invalid("Say which events it is told about: 1 to 50.").code("invalid_event"),
            );
        }
        for event in events {
            names::events(event)?;
        }
    }
    if description.is_some_and(|d| d.len() > 1000) {
        return Err(Error::invalid("The description is too long."));
    }
    Ok(())
}
