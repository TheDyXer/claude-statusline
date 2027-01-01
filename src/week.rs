//! weekly-usage.txt and five-hour-usage.txt in Claude Code's config folder: how each limit changed
//! since its last reset. One line per change: time of the reply, percent used, reset time (unix seconds).

use std::fs;
use std::io::{ErrorKind, Write};
use std::path::PathBuf;

use serde_json::Value;

use crate::{Input, number, ttl_seconds};

/// The newest reply of any session wins: idle sessions keep reporting the number from their
/// last one, and Anthropic can lower the usage in the middle of a week. Errors are ignored:
/// the status line matters more.
pub fn save(input: &Input) {
    save_limit(input, "seven_day", "weekly-usage.txt");
    save_limit(input, "five_hour", "five-hour-usage.txt");
}

/// Claude Code's config folder.
fn config_dir() -> Option<PathBuf> {
    let config = std::env::var_os("CLAUDE_CONFIG_DIR").filter(|dir| !dir.is_empty());
    config
        .map(PathBuf::from)
        .or_else(|| Some(std::env::home_dir()?.join(".claude")))
}

fn save_limit(input: &Input, name: &str, file: &str) -> Option<()> {
    let limit = input.rate_limits.as_ref()?.get(name)?;
    let used = format!("{:.1}", number(limit, "used_percentage")?);
    let resets_at = number(limit, "resets_at")?.floor() as i64;
    // Every reply renews the prompt cache
    let cache = input.prompt_cache.as_ref()?;
    let ttl = ttl_seconds(cache.get("ttl").and_then(Value::as_str)?)?;
    let reply_at = number(cache, "expires_at")?.floor() as i64 - ttl;

    let path = config_dir()?.join(file);
    let saved = match fs::read_to_string(&path) {
        Ok(saved) => saved,
        Err(e) if e.kind() == ErrorKind::NotFound => String::new(),
        Err(_) => return None,
    };
    let line = format!("{reply_at} {used} {resets_at}\n");
    if let Some((last_reply, last_used, last_reset)) = saved.lines().next_back().and_then(parse) {
        let new = (reply_at, used.parse().ok()?);
        // Reset times less than an hour apart belong to the same window
        let same_window = (resets_at - last_reset).abs() < 3600;
        if new <= (last_reply, last_used) || same_window && new.1 == last_used {
            return None;
        }
        if same_window {
            let mut file = fs::OpenOptions::new().append(true).open(path).ok()?;
            return file.write_all(line.as_bytes()).ok();
        }
    }
    fs::write(path, line).ok()
}

fn parse(line: &str) -> Option<(i64, f64, i64)> {
    let mut fields = line.split(' ');
    Some((
        fields.next()?.parse().ok()?,
        fields.next()?.parse().ok()?,
        fields.next()?.parse().ok()?,
    ))
}
