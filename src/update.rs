//! `claude-statusline update`: replace this program with the latest release.

use std::env::consts::{ARCH, EXE_SUFFIX, OS};
use std::fs;
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};

use crate::VERSION;

const RELEASES: &str = "https://github.com/TheDyXer/claude-statusline/releases";
const SAMPLE: &str = r#"{"model":{"display_name":"Opus"},"context_window":{"used_percentage":12,"total_input_tokens":24000,"context_window_size":200000}}"#;

/// The new version must run and print a correct line before it replaces this one, which is
/// kept next to it as claude-statusline.old.
pub fn run() -> Result<String, String> {
    let exe = std::env::current_exe().map_err(|e| format!("can't find this program: {e}"))?;
    // Follow a symlink, so the link survives (on Windows this would give a \\?\ path)
    let exe = if cfg!(unix) {
        exe.canonicalize().unwrap_or(exe)
    } else {
        exe
    };
    let new = exe.with_file_name(format!("claude-statusline.new{EXE_SUFFIX}"));
    let old = exe.with_file_name(format!("claude-statusline.old{EXE_SUFFIX}"));

    let program = download()?;
    let result = install(&program, &exe, &new, &old);
    // Already renamed after an update; still there if anything went wrong
    let _ = fs::remove_file(&new);
    result
}

fn download() -> Result<Vec<u8>, String> {
    // STATUSLINE_BASE_URL is for tests
    let base = std::env::var("STATUSLINE_BASE_URL")
        .unwrap_or_else(|_| format!("{RELEASES}/latest/download"));
    let url = format!("{base}/claude-statusline-{OS}-{ARCH}{EXE_SUFFIX}");
    // curl comes with Windows 10+, macOS and most Linux systems, and follows proxy settings
    let output = Command::new("curl")
        .args([
            "-fsSL",
            "--connect-timeout",
            "20",
            "--max-time",
            "300",
            &url,
        ])
        .stderr(Stdio::inherit())
        .output()
        .map_err(|e| format!("can't run curl: {e}"))?;
    if !output.status.success() {
        return Err(format!("couldn't download {url}"));
    }
    Ok(output.stdout)
}

fn install(program: &[u8], exe: &Path, new: &Path, old: &Path) -> Result<String, String> {
    fs::write(new, program).map_err(|e| format!("can't write {}: {e}", new.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(new, fs::Permissions::from_mode(0o755))
            .map_err(|e| format!("can't make {} executable: {e}", new.display()))?;
    }

    let version = output_of(new, &["--version"], "")?;
    let version = version.trim();
    if version == VERSION {
        return Ok(format!("{VERSION} is already the latest version."));
    }
    if !version.starts_with("claude-statusline ")
        || !output_of(new, &[], SAMPLE)?.contains("(24k/200k)")
    {
        return Err("the downloaded version doesn't work here".into());
    }

    // Windows can't overwrite a running program, but it can rename it
    fs::rename(exe, old).map_err(|e| format!("can't rename {}: {e}", exe.display()))?;
    if let Err(e) = fs::rename(new, exe) {
        let restored = fs::rename(old, exe);
        let hint = match restored {
            Ok(()) => String::new(),
            Err(_) => format!(" (your old version is at {})", old.display()),
        };
        return Err(format!("can't replace {}: {e}{hint}", exe.display()));
    }
    Ok(format!(
        "Updated {VERSION} to {version}. What's new: {RELEASES}\nThe old version is at {}",
        old.display()
    ))
}

fn output_of(program: &Path, args: &[&str], input: &str) -> Result<String, String> {
    let run = || {
        let mut child = Command::new(program)
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        if let Some(mut stdin) = child.stdin.take() {
            // Not reading its input is fine, --version doesn't
            let _ = stdin.write_all(input.as_bytes());
        }
        child.wait_with_output()
    };
    let output = run().map_err(|e| format!("the downloaded version doesn't start: {e}"))?;
    Ok(String::from_utf8_lossy(&output.stdout).into_owned())
}
