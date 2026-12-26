//! The advisor this session uses.
//!
//! Claude Code doesn't send the advisor to status line programs, and settings.json only holds
//! the last choice saved from any session. So the session's own transcript comes first, and
//! the settings files are the fallback (a new session before its first reply, or after /clear).

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use serde::Deserialize;
use serde_json::Value;
use serde_json::value::RawValue;

use crate::{Input, text};

/// How much of the session transcript to read, from the end
const TAIL_BYTES: u64 = 16 * 1024 * 1024;
const COMMAND_OUTPUT: &str = "<local-command-stdout>";
const ADVISOR_OUTPUT: &str = "<local-command-stdout>Advisor ";
/// /advisor notes that mean the session runs without an advisor
const NO_ADVISOR_NOTES: [&str; 4] = [
    "runs without the advisor",
    "runs without one",
    "will not activate",
    "will activate when",
];
const WHITESPACE: [char; 4] = [' ', '\t', '\r', '\n'];

/// One transcript line. The message content stays unparsed until it's needed.
#[derive(Deserialize)]
struct Entry<'a> {
    r#type: Option<Value>,
    subtype: Option<Value>,
    #[serde(rename = "isSidechain")]
    is_sidechain: Option<Value>,
    attachment: Option<Value>,
    #[serde(borrow)]
    message: Option<Message<'a>>,
}

#[derive(Deserialize)]
struct Message<'a> {
    model: Option<Value>,
    #[serde(borrow)]
    content: Option<&'a RawValue>,
}

/// Advisors are turned off entirely.
pub fn disabled() -> bool {
    let value = std::env::var("CLAUDE_CODE_DISABLE_ADVISOR_TOOL").unwrap_or_default();
    let value = value.trim_matches(WHITESPACE).to_lowercase();
    ["1", "true", "yes", "on"].contains(&value.as_str())
}

/// The advisor's name or model ID; None when there's none.
pub fn current(input: &Input) -> Option<String> {
    let path = input.transcript_path.as_ref().and_then(Value::as_str);
    path.and_then(|path| from_transcript(Path::new(path)))
        .or_else(|| from_settings(input))
        .filter(|name| !name.is_empty())
}

/// fable -> Fable, claude-opus-5-5 -> Opus 5.5, anything else as-is
pub fn display_name(value: &str) -> String {
    let low = value.to_lowercase();
    let short = |s: &str| matches!(s.len(), 1 | 2) && s.bytes().all(|b| b.is_ascii_digit());
    let word = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_lowercase());
    let capital = |s: &str| s[..1].to_uppercase() + &s[1..];

    if ["fable", "opus", "sonnet", "haiku"].contains(&low.as_str()) {
        return capital(&low);
    }
    let mut parts: Vec<&str> = match low.strip_prefix("claude-") {
        Some(rest) => rest.split('-').collect(),
        None => return value.to_string(),
    };
    // a release date at the end
    parts.pop_if(|last| last.len() == 8 && last.bytes().all(|b| b.is_ascii_digit()));
    match parts[..] {
        [family, major] if word(family) && short(major) => format!("{} {major}", capital(family)),
        [family, major, minor] if word(family) && short(major) && short(minor) => {
            format!("{} {major}.{minor}", capital(family))
        }
        _ => value.to_string(),
    }
}

/// The complete lines in the last TAIL_BYTES of the transcript, and whether that's all of it.
fn read_tail(path: &Path) -> std::io::Result<(Vec<u8>, bool)> {
    let mut file = File::open(path)?;
    let start = file.metadata()?.len().saturating_sub(TAIL_BYTES);
    // One byte before the window tells a cut-off line from one that starts exactly there
    file.seek(SeekFrom::Start(start.saturating_sub(1)))?;
    let mut data = Vec::new();
    file.take(TAIL_BYTES + 1).read_to_end(&mut data)?;
    if start > 0 {
        let first_line = data.iter().position(|&b| b == b'\n');
        data.drain(..first_line.map_or(data.len(), |end| end + 1));
    }
    Ok((data, start == 0))
}

/// The advisor this session last used: a name, "" for none, or None if nothing in the last
/// TAIL_BYTES decides it. The newest decisive entry wins: an advisor_tool entry (written when
/// an advisor is turned on or off, and again after each compaction), or /advisor output, which
/// covers the time before the next reply. A conversation with replies and neither has none.
/// The advisorModel on replies says nothing: it's there even when no advisor is on.
fn from_transcript(path: &Path) -> Option<String> {
    let (data, whole) = read_tail(path).ok()?;
    let mut replied = false;
    let found = data.rsplit(|&b| b == b'\n').find_map(|line| {
        let line = String::from_utf8_lossy(line);
        let relevant = line.contains(r#""type":"advisor_tool""#)
            || line.contains(ADVISOR_OUTPUT)
            || line.contains(r#""subtype":"compact_boundary""#)
            || (!replied && line.contains(r#""type":"assistant""#));
        if !line.starts_with('{') || !relevant {
            return None;
        }
        let entry: Entry = serde_json::from_str(&line).ok()?;
        if entry.is_sidechain == Some(Value::Bool(true)) {
            return None;
        }
        replied |= is_reply(&entry);
        from_entry(&entry)
    });
    found.or_else(|| (whole && replied).then(String::new))
}

fn is_reply(entry: &Entry) -> bool {
    let model = entry
        .message
        .as_ref()
        .and_then(|message| message.model.as_ref());
    entry
        .r#type
        .as_ref()
        .is_some_and(|kind| kind == "assistant")
        && model.is_none_or(|model| model != "<synthetic>")
}

fn from_entry(entry: &Entry) -> Option<String> {
    match entry.r#type.as_ref()?.as_str()? {
        "attachment" => {
            let tool = entry.attachment.as_ref()?;
            if tool.get("type")? != "advisor_tool" {
                return None;
            }
            let on = tool.get("available") == Some(&Value::Bool(true));
            let name = tool.get("model").and_then(Value::as_str).filter(|_| on);
            Some(name.unwrap_or_default().to_string())
        }
        "system" => (entry.subtype.as_ref()? == "compact_boundary").then(String::new),
        "user" => {
            let content = entry.message.as_ref()?.content?.get();
            from_command_output(&serde_json::from_str::<String>(content).ok()?)
        }
        _ => None,
    }
}

/// What /advisor printed. Its note about the current conversation beats the new setting.
/// The texts are from Claude Code 2.1.288.
fn from_command_output(content: &str) -> Option<String> {
    if !content.starts_with(ADVISOR_OUTPUT) {
        return None;
    }
    let output = &content[COMMAND_OUTPUT.len()..];
    let output = output.split("</local-command-stdout>").next()?;
    if let Some(name) = output.lines().find_map(kept_advisor) {
        return Some(name.to_string());
    }
    if NO_ADVISOR_NOTES.iter().any(|note| output.contains(note))
        || output.starts_with("Advisor disabled")
    {
        return Some(String::new());
    }
    let name = output.strip_prefix("Advisor set to ")?.lines().next()?;
    let name = name.split(" (this session only)").next()?;
    let name = name.split(" for this session").next()?;
    Some(name.trim_matches(WHITESPACE).to_string())
}

/// X in "keeps X as its advisor until" or "keeps X as its advisor model until"
fn kept_advisor(line: &str) -> Option<&str> {
    let (_, rest) = line.split_once("keeps ")?;
    let (name, rest) = rest.split_once(" as its advisor")?;
    let rest = rest.strip_prefix(" model").unwrap_or(rest);
    rest.starts_with(" until").then_some(name)
}

/// Claude Code's config folder.
pub fn config_dir() -> Option<PathBuf> {
    let config = std::env::var_os("CLAUDE_CONFIG_DIR").filter(|dir| !dir.is_empty());
    config
        .map(PathBuf::from)
        .or_else(|| Some(std::env::home_dir()?.join(".claude")))
}

/// advisorModel in Claude Code's settings order.
/// The first file that has the key decides, even if its value is null.
fn from_settings(input: &Input) -> Option<String> {
    let mut folders = Vec::new();
    if let Some(project) = text(&input.workspace, "project_dir") {
        let project = Path::new(project).join(".claude");
        folders.push((project.clone(), "settings.local.json"));
        folders.push((project, "settings.json"));
    }
    folders.extend(config_dir().map(|config| (config, "settings.json")));

    let value = folders.iter().find_map(|(folder, name)| {
        let json = std::fs::read(folder.join(name)).ok()?;
        let json = json.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&json);
        let settings: Value = serde_json::from_slice(json).ok()?;
        settings.get("advisorModel").cloned()
    })?;
    Some(value.as_str()?.trim_matches(WHITESPACE).to_string())
}
