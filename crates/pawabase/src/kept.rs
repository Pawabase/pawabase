//! Warnings and errors of the program itself, kept with the project's own lines so Studio shows them.

use kernel::trace;
use tracing::{Event, Level, Subscriber, field::{Field, Visit}};
use tracing_subscriber::{Layer, layer::Context};

pub struct Kept;
#[derive(Default)] struct Words { message: String, more: Vec<String> }
impl Visit for Words {
    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) { if field.name() == "message" { self.message = format!("{value:?}"); } else { self.more.push(format!("{}={value:?}", field.name())); } }
    fn record_str(&mut self, field: &Field, value: &str) { if field.name() == "message" { self.message = value.into(); } else { self.more.push(format!("{}={value}", field.name())); } }
}
impl<S: Subscriber> Layer<S> for Kept {
    fn on_event(&self, event: &Event<'_>, _: Context<'_, S>) {
        let level = *event.metadata().level();
        if level > Level::WARN { return; }
        let mut words = Words::default();
        event.record(&mut words);
        let part = event.metadata().target().split("::").next().unwrap_or_default();
        let source = match part { "tablo" | "pawabase_tablo" => "data", "auth" | "pawabase_auth" => "auth", "files" | "pawabase_files" => "files", "functions" | "pawabase_functions" => "functions", "realtime" | "pawabase_realtime" => "realtime", _ => "control" };
        let message = if words.more.is_empty() { words.message } else { format!("{} ({})", words.message, words.more.join(", ")) };
        trace::say(trace::line(source, if level == Level::ERROR { "error" } else { "warning" }, message));
    }
}
