//! `claude-statusline update` against a release folder on disk (curl reads file:// URLs).

use std::env::consts::{ARCH, EXE_SUFFIX, OS};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

const CURRENT: &str = concat!("claude-statusline ", env!("CARGO_PKG_VERSION"));
const NEWER: &str = "claude-statusline 9.9.9";

struct Setup {
    root: PathBuf,
    exe: PathBuf,
    asset: PathBuf,
}

impl Setup {
    /// An installed copy of the program, in a folder with a space in its name.
    fn new(test: &str) -> Setup {
        let root = Path::new(env!("CARGO_TARGET_TMPDIR")).join(format!("update {test}"));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("release")).unwrap();
        let exe = root.join(format!("claude-statusline{EXE_SUFFIX}"));
        fs::copy(env!("CARGO_BIN_EXE_claude-statusline"), &exe).unwrap();
        let asset = format!("release/claude-statusline-{OS}-{ARCH}{EXE_SUFFIX}");
        let asset = root.join(asset);
        Setup { root, exe, asset }
    }

    /// Returns whether it succeeded, and what it printed.
    fn update(&self) -> (bool, String) {
        let release = self.root.join("release").display().to_string();
        let release = release.replace('\\', "/").replace(' ', "%20");
        let url = format!("file:///{}", release.trim_start_matches('/'));
        let output = Command::new(&self.exe)
            .arg("update")
            .env("STATUSLINE_BASE_URL", url)
            .output()
            .unwrap();
        let printed = [output.stdout, output.stderr].concat();
        let printed = String::from_utf8_lossy(&printed).into_owned();
        (output.status.success(), printed)
    }

    fn version(&self, name: &str) -> String {
        let program = self.root.join(format!("{name}{EXE_SUFFIX}"));
        let output = Command::new(program).arg("--version").output().unwrap();
        String::from_utf8(output.stdout).unwrap().trim().to_string()
    }

    fn files(&self) -> usize {
        fs::read_dir(&self.root).unwrap().count() - 1 // the release folder
    }
}

/// The program with another version number in it.
fn newer_program() -> Vec<u8> {
    assert_eq!(
        CURRENT.len(),
        NEWER.len(),
        "NEWER must be as long as CURRENT"
    );
    let mut program = fs::read(env!("CARGO_BIN_EXE_claude-statusline")).unwrap();
    let places: Vec<usize> = (0..program.len() - CURRENT.len())
        .filter(|&i| program[i..].starts_with(CURRENT.as_bytes()))
        .collect();
    assert!(!places.is_empty());
    for i in places {
        program[i..i + NEWER.len()].copy_from_slice(NEWER.as_bytes());
    }
    program
}

#[test]
fn replaces_the_program_and_keeps_the_old_one() {
    let setup = Setup::new("newer");
    fs::write(&setup.asset, newer_program()).unwrap();
    if cfg!(target_os = "macos") {
        // macOS doesn't run a changed program until it's signed again
        let signed = Command::new("codesign")
            .args(["-f", "-s", "-"])
            .arg(&setup.asset)
            .status();
        assert!(signed.unwrap().success());
    }
    let (ok, printed) = setup.update();
    assert!(ok, "{printed}");
    assert_eq!(setup.version("claude-statusline"), NEWER);
    assert_eq!(setup.version("claude-statusline.old"), CURRENT);
    assert_eq!(setup.files(), 2);
}

#[test]
fn does_nothing_when_already_up_to_date() {
    let setup = Setup::new("same");
    fs::copy(&setup.exe, &setup.asset).unwrap();
    let (ok, printed) = setup.update();
    assert!(ok && printed.contains("already the latest"), "{printed}");
    assert_eq!(setup.files(), 1);
}

#[test]
fn keeps_the_program_when_the_download_is_broken() {
    let setup = Setup::new("broken");
    fs::write(&setup.asset, "<html>not a program</html>").unwrap();
    let (ok, printed) = setup.update();
    assert!(!ok && printed.contains("Not updated"), "{printed}");
    assert_eq!(setup.version("claude-statusline"), CURRENT);
    assert_eq!(setup.files(), 1);
}

#[test]
fn keeps_the_program_when_there_is_no_download() {
    let setup = Setup::new("missing");
    let (ok, printed) = setup.update();
    assert!(!ok && printed.contains("couldn't download"), "{printed}");
    assert_eq!(setup.version("claude-statusline"), CURRENT);
    assert_eq!(setup.files(), 1);
}
