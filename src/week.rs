//! weekly-usage.txt in Claude Code's config folder: how the weekly limit changed this week.
//! One line per change: time of the reply, percent used, reset time (unix seconds).

use std::fs;
use std::io::{ErrorKind, Write};

use serde_json::Value;

use crate::{Input, number, ttl_seconds};

/// The newest reply of any session wins: idle sessions keep reporting the number from their
/// last one, and Anthropic can lower the usage in the middle of a week. Errors are ignored:
/// the status line matters more.
pub fn save(input: &Input) -> Option<()> {
    let limit = input.rate_limits.as_ref()?.get("seven_day")?;
    let used = format!("{:.1}", number(limit, "used_percentage")?);
    let resets_at = number(limit, "resets_at")?.floor() as i64;
    // Every reply renews the prompt cache
    let cache = input.prompt_cache.as_ref()?;
    let ttl = ttl_seconds(cache.get("ttl").and_then(Value::as_str)?)?;
    let reply_at = number(cache, "expires_at")?.floor() as i64 - ttl;

    let path = crate::advisor::config_dir()?.join("weekly-usage.txt");
    let saved = match fs::read_to_string(&path) {
        Ok(saved) => saved,
        Err(e) if e.kind() == ErrorKind::NotFound => String::new(),
        Err(_) => return None,
    };
    let line = format!("{reply_at} {used} {resets_at}\n");
    if let Some((last_reply, last_used, last_reset)) = saved.lines().next_back().and_then(parse) {
        let new = (reply_at, used.parse().ok()?);
        // Reset times less than an hour apart belong to the same week
        let same_week = (resets_at - last_reset).abs() < 3600;
        if new <= (last_reply, last_used) || same_week && new.1 == last_used {
            return None;
        }
        if same_week {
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
