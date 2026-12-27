//! The Lua scripts. Each runs as one step: nobody sees half of it.

use redis::Script;

pub struct Scripts {
    pub push: Script,
    pub take: Script,
    pub settle: Script,
    pub extend: Script,
    pub look: Script,
    pub change: Script,
    pub counts: Script,
}

macro_rules! script {
    ($file:literal) => {
        Script::new(concat!(include_str!("jobs.lua"), include_str!($file)))
    };
}

impl Scripts {
    pub fn new() -> Self {
        Self {
            push: script!("push.lua"),
            take: script!("take.lua"),
            settle: script!("settle.lua"),
            extend: script!("extend.lua"),
            look: script!("look.lua"),
            change: script!("change.lua"),
            counts: script!("counts.lua"),
        }
    }
}
