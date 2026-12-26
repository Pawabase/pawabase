//! Warnings and errors of the program itself, kept beside the project's own lines.
//!
//! Without this, a warning would only be in the container's output, where the person using Studio
//! never looks. [`Kept`] is a `tracing` layer: it hands every warning and error to
//! [`kernel::trace`], and the request log writes them down with everything else.

use kernel::trace;
use tracing::{
    Event, Level, Subscriber,
    field::{Field, Visit},
};
use tracing_subscriber::{Layer, layer::Context};

/// The layer. It has no state of its own.
pub struct Kept;

/// The message of an event, and its other fields as `name=value`.
#[derive(Default)]
struct Words {
    message: String,
    more: Vec<String>,
}

impl Words {
    fn into_line(self) -> String {
        if self.more.is_empty() {
            self.message
        } else {
            format!("{} ({})", self.message, self.more.join(", "))
        }
    }
}

impl Visit for Words {
    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        if field.name() == "message" {
            self.message = format!("{value:?}");
        } else {
            self.more.push(format!("{}={value:?}", field.name()));
        }
    }

    // Text is taken as it is: the debug form would put it in quotes.
    fn record_str(&mut self, field: &Field, value: &str) {
        if field.name() == "message" {
            self.message = value.into();
        } else {
            self.more.push(format!("{}={value}", field.name()));
        }
    }
}

/// Which part of the server a line is from, going by the crate that wrote it.
fn source_of(target: &str) -> &'static str {
    match target.split("::").next().unwrap_or_default() {
        "tablo" | "pawabase_tablo" => "data",
        "auth" | "pawabase_auth" => "auth",
        "files" | "pawabase_files" => "files",
        "functions" | "pawabase_functions" => "functions",
        "realtime" | "pawabase_realtime" => "realtime",
        _ => "control",
    }
}

impl<S: Subscriber> Layer<S> for Kept {
    fn on_event(&self, event: &Event<'_>, _: Context<'_, S>) {
        let level = *event.metadata().level();
        // `tracing` orders levels by how much they say: info is more than a warning.
        if level > Level::WARN {
            return;
        }
        let mut words = Words::default();
        event.record(&mut words);
        let source = source_of(event.metadata().target());
        let level = if level == Level::ERROR {
            "error"
        } else {
            "warning"
        };
        trace::say(trace::line(source, level, words.into_line()));
    }
}
