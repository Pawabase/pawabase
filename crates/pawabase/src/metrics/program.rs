//! What a running program costs, read from the system.
//!
//! On Linux everything is in `/proc`. Elsewhere, which is only while developing, `ps` says how much
//! memory and processor time a program took, and the rest is zero.

/// What one program uses now.
pub struct Program {
    pub memory_mb: f64,
    pub threads: f64,
    /// Open files, connections included.
    pub files: f64,
    /// Processor time since it started, in seconds.
    pub cpu: f64,
}

/// This program and, on Linux, the one it started to run functions, with what Studio calls them.
#[cfg(target_os = "linux")]
pub fn programs() -> Vec<(&'static str, u32)> {
    let me = std::process::id();
    let mut found = vec![("pawabase", me)];
    if let Ok(entries) = std::fs::read_dir("/proc") {
        let child = entries
            .flatten()
            .filter_map(|entry| entry.file_name().to_str()?.parse::<u32>().ok())
            .find(|pid| parent_of(*pid) == Some(me));
        found.extend(child.map(|pid| ("functions", pid)));
    }
    found
}

#[cfg(not(target_os = "linux"))]
pub fn programs() -> Vec<(&'static str, u32)> {
    vec![("pawabase", std::process::id())]
}

/// What `/proc/<pid>/stat` says after the program's name. The name is in brackets and may have
/// spaces of its own, so the fields are counted from the last bracket.
#[cfg(target_os = "linux")]
fn stat(pid: u32) -> Option<Vec<String>> {
    let text = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    let (_, fields) = text.rsplit_once(')')?;
    Some(fields.split_whitespace().map(str::to_owned).collect())
}

#[cfg(target_os = "linux")]
fn parent_of(pid: u32) -> Option<u32> {
    stat(pid)?.get(1)?.parse().ok()
}

impl Program {
    /// `None` when the program has ended, or the system will not say.
    #[cfg(target_os = "linux")]
    pub fn read(pid: u32) -> Option<Self> {
        /// Processor time is counted in ticks: a hundred a second, on every Linux there is.
        const TICKS: f64 = 100.0;

        let stat = stat(pid)?;
        let field = |index: usize| {
            stat.get(index)
                .and_then(|value| value.parse::<f64>().ok())
                .unwrap_or(0.0)
        };
        let status = std::fs::read_to_string(format!("/proc/{pid}/status")).ok()?;
        let kilobytes: f64 = status
            .lines()
            .find_map(|line| line.strip_prefix("VmRSS:"))?
            .trim()
            .trim_end_matches(" kB")
            .trim()
            .parse()
            .ok()?;
        let files = std::fs::read_dir(format!("/proc/{pid}/fd")).map_or(0, Iterator::count);
        Some(Self {
            memory_mb: kilobytes / 1024.0,
            threads: field(17),
            files: files as f64,
            // Its own time, and the system's time on its behalf.
            cpu: (field(11) + field(12)) / TICKS,
        })
    }

    #[cfg(not(target_os = "linux"))]
    pub fn read(pid: u32) -> Option<Self> {
        let output = std::process::Command::new("ps")
            .args(["-o", "rss=,time=", "-p", &pid.to_string()])
            .output()
            .ok()?;
        let text = String::from_utf8(output.stdout).ok()?;
        let mut parts = text.split_whitespace();
        let kilobytes: f64 = parts.next()?.parse().ok()?;
        // `1:02:03`, or `2:03.45`.
        let cpu = parts.next()?.split(':').fold(0.0, |total, part| {
            total * 60.0 + part.parse::<f64>().unwrap_or(0.0)
        });
        Some(Self {
            memory_mb: kilobytes / 1024.0,
            threads: 0.0,
            files: 0.0,
            cpu,
        })
    }
}

/// How much memory the container may use. `None` outside of one, or without a limit.
pub fn memory_limit_mb() -> Option<f64> {
    let text = std::fs::read_to_string("/sys/fs/cgroup/memory.max").ok()?;
    let bytes: f64 = text.trim().parse().ok()?;
    Some(bytes / 1_048_576.0)
}
