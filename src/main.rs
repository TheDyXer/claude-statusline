//! claude-statusline: Rust version (Windows, macOS, Linux).
//! https://github.com/TheDyXer/claude-statusline
//!
//! Usage in settings.json:
//!   /home/<you>/.claude/claude-statusline [--label NAME]
//!
//! Keep in step with statusline.py and statusline.ps1: tests/test_parity.py checks that all
//! three print identical output.

mod advisor;
mod update;
mod week;

use std::io::{Read, Write};
use std::process::ExitCode;

use chrono::{Local, TimeZone};
use serde::Deserialize;
use serde_json::Value;

const VERSION: &str = concat!("claude-statusline ", env!("CARGO_PKG_VERSION"));
const USAGE: &str = "Usage:
  claude-statusline [--label NAME]   print the status line for the JSON on stdin
  claude-statusline update           update to the latest release
  claude-statusline --version";

const RESET: &str = "\x1b[0m";
const DIM: &str = "\x1b[90m";
const BOLD_CYAN: &str = "\x1b[1;36m";
const GREEN: &str = "\x1b[32m";
const YELLOW: &str = "\x1b[33m";
const RED: &str = "\x1b[31m";
const BADGE: &str = "\x1b[30;48;5;208m";

/// The parts of Claude Code's input that are used. Everything else is skipped unparsed, so
/// odd text in it (half an emoji in a cut-off session name) can't blank the line.
#[derive(Default, Deserialize)]
#[serde(default)]
struct Input {
    model: Option<Value>,
    effort: Option<Value>,
    context_window: Option<Value>,
    prompt_cache: Option<Value>,
    rate_limits: Option<Value>,
    workspace: Option<Value>,
    transcript_path: Option<Value>,
}

/// A non-empty string field of an object.
fn text<'a>(object: &'a Option<Value>, key: &str) -> Option<&'a str> {
    let value = object.as_ref()?.get(key)?.as_str()?;
    (!value.is_empty()).then_some(value)
}

fn number(object: &Value, key: &str) -> Option<f64> {
    object.get(key)?.as_f64()
}

fn raw_color(pct: f64) -> &'static str {
    if pct < 50.0 {
        GREEN
    } else if pct < 80.0 {
        YELLOW
    } else {
        RED
    }
}

/// Color by projected usage at reset if the current rate holds.
/// 90%+ is always red; the first 10% of a window uses raw thresholds.
fn pace_color(used: f64, resets_at: i64, window: i64, now: i64) -> &'static str {
    let shown = used.round_ties_even();
    if shown >= 90.0 {
        return RED;
    }
    let elapsed = ((window - (resets_at - now)) as f64 / window as f64).min(1.0);
    if resets_at <= 0 || elapsed < 0.1 {
        return raw_color(shown);
    }
    let projected = used / elapsed;
    if projected < 80.0 {
        GREEN
    } else if projected <= 100.0 {
        YELLOW
    } else {
        RED
    }
}

fn countdown(secs: i64) -> Option<String> {
    let mins = secs / 60;
    match secs {
        ..=0 => None,
        1..60 => Some("<1m".into()),
        _ if mins >= 1440 => Some(format!("{}d {}h", mins / 1440, mins % 1440 / 60)),
        _ if mins >= 60 => Some(format!("{}h {:02}m", mins / 60, mins % 60)),
        _ => Some(format!("{mins}m")),
    }
}

/// 850, 1k, 15.5k, 200k, 1.2M (truncated, not rounded)
fn tokens(n: f64) -> String {
    let n = n as i64;
    let (tenths, unit) = match n {
        ..1000 => return n.to_string(),
        1000..1_000_000 => (n / 100, 'k'),
        _ => (n / 100_000, 'M'),
    };
    match tenths % 10 {
        0 => format!("{}{unit}", tenths / 10),
        frac => format!("{}.{frac}{unit}", tenths / 10),
    }
}

fn local_time(timestamp: i64, format: &str) -> Option<String> {
    let time = Local.timestamp_opt(timestamp, 0).single()?;
    Some(time.format(format).to_string())
}

/// "5m" or "1h" in seconds
fn ttl_seconds(ttl: &str) -> Option<i64> {
    let unit = match ttl.chars().last()? {
        's' => 1,
        'm' => 60,
        'h' => 3600,
        _ => return None,
    };
    let digits = &ttl[..ttl.len() - 1];
    let valid = digits.bytes().all(|b| b.is_ascii_digit());
    let count: i64 = digits.parse().ok().filter(|_| valid)?;
    Some(count.saturating_mul(unit))
}

/// Context window usage. The percent comes from the token counts: used_percentage can be
/// relative to a smaller auto-compact window than context_window_size.
fn context_part(window: &Value) -> Option<String> {
    let mut pct = number(window, "used_percentage")?;
    let mut counts = String::new();
    if let (Some(used), Some(total)) = (
        number(window, "total_input_tokens"),
        number(window, "context_window_size"),
    ) && total > 0.0
    {
        pct = used / total * 100.0;
        counts = format!(" {DIM}({}/{}){RESET}", tokens(used), tokens(total));
    }
    let pct = pct.round_ties_even();
    let color = raw_color(pct);
    Some(format!("{DIM}Ctx:{RESET} {color}{pct}%{RESET}{counts}"))
}

/// When the prompt cache goes cold; None hides the part.
/// Yellow in the last 20% of the cache's lifetime, "cold" once it has expired.
fn cache_part(cache: &Value, now: i64) -> Option<String> {
    if !cache.is_object() || cache.get("caching_observed") == Some(&Value::Bool(false)) {
        return None;
    }
    let left = number(cache, "expires_at").map_or(0, |t| t.floor() as i64 - now);
    if cache.get("warm") != Some(&Value::Bool(true)) || left <= 0 {
        return Some(format!("{DIM}cache{RESET} {RED}cold{RESET}"));
    }
    let ttl = cache.get("ttl").and_then(Value::as_str);
    let ttl = ttl.and_then(ttl_seconds).unwrap_or(0);
    let color = if left.saturating_mul(5) < ttl {
        YELLOW
    } else {
        GREEN
    };
    let when = local_time(now + left, "%H:%M")?;
    let left = countdown(left)?;
    Some(format!("{DIM}cache{RESET} {color}({when} · {left}){RESET}"))
}

fn limit_part(name: &str, limit: &Value, window: i64, format: &str, now: i64) -> Option<String> {
    let used = number(limit, "used_percentage")?;
    let resets_at = number(limit, "resets_at").map_or(0, |t| t.floor() as i64);
    let color = pace_color(used, resets_at, window, now);
    let mut part = format!(
        "{DIM}{name}{RESET} {color}{}%{RESET}",
        used.round_ties_even()
    );
    if resets_at > 0 {
        let when = local_time(resets_at, format)?;
        let left = countdown(resets_at - now).map_or(String::new(), |left| format!(" · {left}"));
        part += &format!(" {DIM}({when}{left}){RESET}");
    }
    Some(part)
}

fn build(input: &Input, label: Option<&str>, now: i64) -> String {
    let mut parts = Vec::new();

    if let Some(name) = text(&input.model, "display_name") {
        parts.push(format!("{BOLD_CYAN}{name}{RESET}"));
    }

    if let Some(level) = text(&input.effort, "level") {
        // low and unknown levels stay uncolored
        let value = match level.to_lowercase().as_str() {
            "medium" => format!("\x1b[34m{level}{RESET}"),
            "high" => format!("\x1b[94m{level}{RESET}"),
            "xhigh" => format!("\x1b[35m{level}{RESET}"),
            "max" => format!("\x1b[1;95m{level}{RESET}"),
            _ => level.to_string(),
        };
        parts.push(format!("{DIM}effort:{RESET} {value}"));
    }

    let value = if advisor::disabled() {
        format!("{DIM}off{RESET}")
    } else if let Some(name) = advisor::current(input) {
        format!("{BOLD_CYAN}{}{RESET}", advisor::display_name(&name))
    } else {
        format!("{YELLOW}none selected{RESET}")
    };
    parts.push(format!("{DIM}advisor:{RESET} {value}"));

    parts.extend(input.context_window.as_ref().and_then(context_part));
    parts.extend(input.prompt_cache.as_ref().and_then(|c| cache_part(c, now)));
    if let Some(limits) = &input.rate_limits {
        let limit =
            |key, name, window, format| limit_part(name, limits.get(key)?, window, format, now);
        parts.extend(limit("five_hour", "5h", 18_000, "%H:%M"));
        parts.extend(limit("seven_day", "wk", 604_800, "%a %H:%M"));
    }

    let line = parts.join(&format!("{DIM} | {RESET}"));
    match label {
        Some(label) if !label.is_empty() => format!("{BADGE} {label} {RESET} {line}"),
        _ => line,
    }
}

fn print_line(label: Option<&str>) {
    // STATUSLINE_NOW (unix seconds) pins the clock for tests
    let now = std::env::var("STATUSLINE_NOW")
        .ok()
        .and_then(|now| now.parse().ok())
        .unwrap_or_else(|| Local::now().timestamp());
    let mut json = Vec::new();
    let _ = std::io::stdin().read_to_end(&mut json);
    let input: Input = serde_json::from_slice(&json).unwrap_or_default();
    let line = build(&input, label, now) + "\n";
    // Claude Code may stop listening when a newer refresh starts; that's not an error
    let _ = std::io::stdout().write_all(line.as_bytes());
    week::save(&input);
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    match args[..] {
        [] => print_line(None),
        ["--label", label] => print_line(Some(label)),
        ["--version"] => println!("{VERSION}"),
        ["--help" | "-h"] => println!("{USAGE}"),
        ["update"] => match update::run() {
            Ok(message) => println!("{message}"),
            Err(message) => {
                eprintln!("Not updated: {message}");
                return ExitCode::FAILURE;
            }
        },
        _ => {
            eprintln!("{USAGE}");
            return ExitCode::from(2);
        }
    }
    ExitCode::SUCCESS
}
