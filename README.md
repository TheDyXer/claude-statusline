# claude-statusline

A status line for [Claude Code](https://code.claude.com/docs/en/statusline) that shows your model, effort level, [advisor](https://code.claude.com/docs/en/advisor), context usage, when the [prompt cache](https://code.claude.com/docs/en/prompt-caching) goes cold, and your 5-hour and weekly usage limits.

The usage limits are colored by **pace**, not just by how high the number is. They turn red when you're on track to run out before the limit resets. 60% used on the last day of the week is fine, but 45% on the first day is not.

![Three example status lines: all green, a 5-hour limit burning too fast, and a remote machine with a badge](assets/preview.svg)

Already using it? See [Update](#update).

## Install

There are three versions that print exactly the same line. Pick one:

| Version | Needs | Time per refresh* |
|---|---|---|
| **Rust program** (recommended) | nothing | 7 ms |
| `statusline.py` | Python 3 | 71 ms |
| `statusline.ps1` | Windows PowerShell 5.1 or PowerShell 7 | 317 ms |

<sub>* Measured on one Windows 11 PC, including starting Python or PowerShell.</sub>

Paste this into Claude Code:

```text
Install the status line from https://github.com/TheDyXer/claude-statusline for me:

1. Version: Rust program
   (If this says Python or PowerShell instead, download statusline.py or statusline.ps1 from https://raw.githubusercontent.com/TheDyXer/claude-statusline/main/ in step 2, and read it before saving: it should only read JSON from stdin, this session's transcript and Claude Code's settings files, keep weekly-usage.txt and five-hour-usage.txt in my Claude config folder, and print one line.)
2. Download the file for this machine from https://github.com/TheDyXer/claude-statusline/releases/latest/download/ into my Claude config folder (~/.claude, which is %USERPROFILE%\.claude on Windows). Save it as claude-statusline (claude-statusline.exe on Windows), and make it executable on macOS and Linux.
   - Windows: claude-statusline-windows-x86_64.exe
   - macOS: claude-statusline-macos-aarch64 (Apple silicon) or claude-statusline-macos-x86_64 (Intel)
   - Linux: claude-statusline-linux-x86_64 or claude-statusline-linux-aarch64
3. Back up ~/.claude/settings.json, then set only its "statusLine" key and keep everything else:
   "statusLine": { "type": "command", "command": "<command>", "refreshInterval": 30 }
   Use absolute paths with forward slashes in <command>:
   - Rust program: <full path to>/claude-statusline (with .exe on Windows)
   - Python: <full path to python> <full path to>/statusline.py
   - PowerShell: pwsh -NoProfile -ExecutionPolicy Bypass -File <full path to>/statusline.ps1
     (use powershell instead of pwsh if PowerShell 7 isn't installed)
4. Badge label: none
   (If this says a name instead of "none", add --label NAME to the end of the command, or -Label NAME for PowerShell.)
5. Test the command by piping in {"model":{"display_name":"Opus"},"context_window":{"used_percentage":12,"total_input_tokens":24000,"context_window_size":200000}}
   It should print "Opus | advisor: none selected | Ctx: 12% (24k/200k)" with color codes. If I have an advisor set, it shows that model instead of "none selected". Show me the result.
```

The status line appears after your next message. To show a badge, for example to tell a remote server apart from your own computer, change `Badge label: none` to a name before pasting. To switch from a script to the Rust program, paste the same prompt.

<details>
<summary>Install by hand instead</summary>

**macOS / Linux**

```sh
os=$(uname -s | sed 's/Darwin/macos/; s/Linux/linux/')
arch=$(uname -m | sed 's/arm64/aarch64/')
curl -fsSL "https://github.com/TheDyXer/claude-statusline/releases/latest/download/claude-statusline-$os-$arch" -o ~/.claude/claude-statusline
chmod +x ~/.claude/claude-statusline
```

Then add this to `~/.claude/settings.json`:

```json
"statusLine": {
  "type": "command",
  "command": "~/.claude/claude-statusline",
  "refreshInterval": 30
}
```

**Windows**

```powershell
curl.exe -fsSL https://github.com/TheDyXer/claude-statusline/releases/latest/download/claude-statusline-windows-x86_64.exe -o "$HOME\.claude\claude-statusline.exe"
```

Then add this to `%USERPROFILE%\.claude\settings.json`, with your user name in the path:

```json
"statusLine": {
  "type": "command",
  "command": "C:/Users/YOU/.claude/claude-statusline.exe",
  "refreshInterval": 30
}
```

**From source**

With [Rust](https://rustup.rs) installed, `cargo install --locked --git https://github.com/TheDyXer/claude-statusline` puts it in `~/.cargo/bin`.

**The scripts**

Download `statusline.py` or `statusline.ps1` from this repo into `~/.claude`, and use one of these commands:

```text
python3 ~/.claude/statusline.py
pwsh -NoProfile -ExecutionPolicy Bypass -File C:/Users/YOU/.claude/statusline.ps1
```

Use `powershell` instead of `pwsh` if you only have Windows PowerShell 5.1.

</details>

## Update

**The Rust program** updates itself:

```sh
~/.claude/claude-statusline update
```

On Windows, in PowerShell: `& "$HOME\.claude\claude-statusline.exe" update`

It downloads the latest release with `curl` and checks that it runs before replacing anything. The version you had stays next to it as `claude-statusline.old`. It only checks for updates when you run this.

**The scripts:** paste this into Claude Code:

```text
Update my Claude Code status line from https://github.com/TheDyXer/claude-statusline:

1. Read the "statusLine" command in my ~/.claude/settings.json (%USERPROFILE%\.claude on Windows). Note which script it runs (statusline.py or statusline.ps1) and any --label / -Label. If it runs claude-statusline, run that program with "update" instead and stop. If it runs none of these, stop and tell me to use the install prompt.
2. Download the latest version of that same script to a temporary folder and compare it with my current copy:
   https://raw.githubusercontent.com/TheDyXer/claude-statusline/main/statusline.py
   https://raw.githubusercontent.com/TheDyXer/claude-statusline/main/statusline.ps1
   If my copy has edits that look like my own customizations rather than an older version, list them and ask me before continuing.
3. If it runs statusline.py, move me to the Rust program. It prints the same line, faster and without Python:
   - Download the file for this machine from https://github.com/TheDyXer/claude-statusline/releases/latest/download/ into the folder settings.json is in. Save it as claude-statusline (claude-statusline.exe on Windows), and make it executable on macOS and Linux.
     Windows: claude-statusline-windows-x86_64.exe
     macOS: claude-statusline-macos-aarch64 (Apple silicon) or claude-statusline-macos-x86_64 (Intel)
     Linux: claude-statusline-linux-x86_64 or claude-statusline-linux-aarch64
   - Test it before changing anything: pipe in {"model":{"display_name":"Opus"},"context_window":{"used_percentage":12,"total_input_tokens":24000,"context_window_size":200000}}, with --label NAME if I had a label. It should print my label, the model, the advisor and "Ctx: 12% (24k/200k)". If there's no file for this machine or it doesn't work, change nothing and do step 4 instead.
   - Back up settings.json, then change only "command" in "statusLine" to <full path to>/claude-statusline (with .exe on Windows), with forward slashes and the same --label NAME. Keep everything else.
   - Leave statusline.py where it is, so I can go back. Show me the test result, the old command and the new one, and tell me that "claude-statusline update" updates it from now on. Then stop.
4. If it runs statusline.ps1: if my copy is identical to the latest one, tell me it's already up to date and stop. Otherwise, read the new one before saving: it should only read JSON from stdin, this session's transcript and Claude Code's settings files, keep weekly-usage.txt and five-hour-usage.txt in my Claude config folder, and print one line. Summarize what changed in a few lines. Back up my current script next to it as <name>.bak, then replace it. Don't change settings.json. Run its command with the same JSON as in step 3 piped in, and show me the result.
```

This moves `statusline.py` to the Rust program and updates `statusline.ps1` in place. To stay on Python, add "Keep the Python script and update it as in step 4" to the end of the prompt.

Your badge label and other settings stay as they are, and your old script is kept. If you've edited the script yourself, the prompt asks before replacing your edits.

## What it shows

| Part | Example | Color |
|---|---|---|
| Badge (optional) | `server` | black on orange, only with `--label` / `-Label` |
| Model | `Opus 5.5` | bold cyan |
| Effort level | `effort: high` | `low` plain, `medium` blue, `high` bright blue, `xhigh` magenta, `max` bold bright magenta |
| Advisor | `advisor: Fable 5.1` or `advisor: none selected` | model in bold cyan, `none selected` in yellow |
| Context window | `Ctx: 8% (15.5k/200k)` | green below 50%, yellow 50–79%, red 80% and up |
| Prompt cache | `cache (14:32 · 47m)` or `cache cold` | green, yellow in the last 20% of the cache's lifetime, `cold` in red |
| 5-hour limit | `5h 62% (16:05 · 2h 05m)` | by pace (see below) |
| Weekly limit | `wk 41% (Wed 04:02 · 3d 14h)` | by pace (see below) |

Reset and expiry times are in your local time, followed by a countdown. Once a reset time has passed, the countdown is left off.

Parts with no data are hidden and don't leave a placeholder. The usage limits only appear on Pro and Max plans, after the first reply in a session. The effort level only appears for models that support it. The cache part appears after the first reply, and is hidden if your provider doesn't report caching.

### The context part

The percentage is the share of the model's full context window, so it always matches the two numbers after it. Claude Code may compact the conversation before it reaches 100%: that depends on the auto-compact window, which can be smaller than the context window (see `/autocompact`).

### The cache part

It shows when the session's prompt cache goes cold, and how long that is from now. Once it's cold, your next message re-processes the whole conversation instead of reading it from the cache, which uses more of your limits or costs more. The cache's lifetime is 1 hour or 5 minutes. A 5-minute cache is yellow only in its last minute, so with the 30-second refresh you'll see yellow for a refresh or two. The switch to `cold` happens right on time, because Claude Code redraws the status line the moment a warm cache expires.

### The advisor part

The advisor part is always shown, and each session shows its own advisor. If you run `/advisor opus` in one session and `/advisor fable` in another, each line says what that session uses.

Claude Code doesn't send the advisor to status line scripts, and `settings.json` only holds the last choice saved from any session. So the status line reads it from two places:

1. **This session's transcript** (the file in `transcript_path`, last 16 MB). Claude Code adds an `advisor_tool` entry there when an advisor is turned on or off, and again after each compaction. A conversation with replies but no such entry has no advisor. `/advisor` also writes a message there right away, so a change shows up before the next reply. This covers `claude --advisor` sessions too, from the first reply on.
2. **The settings files**, when the transcript doesn't say yet: a new session before its first reply, or right after `/clear`. These are checked in the same order Claude Code uses:
   1. `.claude/settings.local.json` in the project
   2. `.claude/settings.json` in the project
   3. `~/.claude/settings.json`, or the folder in `CLAUDE_CONFIG_DIR`

The line catches up within 30 seconds of a change. A short name like `fable` shows as `Fable`, and a full model ID like `claude-opus-5-5` shows as `Opus 5.5`.

It shows `none selected` in yellow when the session's replies go out without an advisor, or when nothing sets one. That includes picking an advisor the main model can't use, since the replies then go out without it. When `CLAUDE_CODE_DISABLE_ADVISOR_TOOL` is set in the environment the status line runs in, advisors are turned off entirely and it shows a gray `off`.

Sometimes `/advisor` saves a new choice but says the current conversation keeps its old advisor, or runs without one, until `/clear` or `/compact`. The line then shows what the conversation actually uses.

Replies also carry an `advisorModel`, but it's there even when no advisor is on, so the status line ignores it.

The `/advisor` messages come from Claude Code 2.1.288 and the transcript format from 2.1.358. If a later version changes them, this part can be wrong (most likely `none selected`) until the status line is updated too.

### The usage files

Each time the weekly limit changes, the status line adds a line to `weekly-usage.txt` in `~/.claude` (or the folder in `CLAUDE_CONFIG_DIR`), so other programs, such as [claude-meter](https://github.com/TheDyXer/claude-meter), can show it or work out your pace. If your plan has a 5-hour limit, `five-hour-usage.txt` does the same for that one. A line holds the time of the reply it came with, the percent used and the reset time (both times in unix seconds), and nothing else:

```text
1790424000 41.0 1790683200
1790425830 42.0 1790683200
```

The newest reply of any session wins, so an idle session can't put its old number back. Each file starts over when its limit resets, and never leaves your computer.

## How pace colors work

The status line estimates where you'll end up at reset if you keep going at your current rate. That's the percent used divided by how much of the window has passed.

| Projected at reset | Color |
|---|---|
| below 80% | green |
| 80–100% | yellow |
| over 100% (you'll run out before the reset) | red |

For example, 41% used halfway through the week projects to 82%, so it's yellow.

Two exceptions:

- 90% or more used is always red, because you're about to hit the limit either way.
- In the first 10% of a window (30 minutes of the 5-hour window, about 17 hours of the week), the estimate jumps around too much. So it uses the same thresholds as the context window instead.

## Requirements

- Claude Code with status line support. The usage limits need v2.1.251 or later.
- The Rust program: Windows, macOS or Linux, on a 64-bit Intel/AMD or ARM processor. `update` needs `curl`, which comes with Windows 10+, macOS and most Linux systems.
- The scripts: Python 3 (tested with 3.12 and 3.14), or Windows PowerShell 5.1 or PowerShell 7 (tested with 5.1 and 7.6).
- A terminal with 256 colors, for the badge. Everything else uses basic ANSI colors.

`refreshInterval: 30` redraws the line every 30 seconds, so the countdowns stay current while Claude Code is idle. Each run takes well under a second.

## Customizing

The thresholds are in `raw_color` and `pace_color` in `src/main.rs` and `statusline.py`, and in `Get-RawColor` and `Get-PaceColor` in `statusline.ps1`. The three versions are meant to print exactly the same thing. If you change them, run the tests:

```sh
cargo build
cargo test                          # the update command
python tests/test_parity.py --show  # the status line
```

The second test feeds 125 sample inputs to all three versions, at a fixed test time, with test settings files and session transcripts for the advisor part. It checks that the output matches byte for byte, and that the colors are the expected ones. It uses the newest build in `target/`, and `pwsh` if it's installed, or Windows PowerShell otherwise. Set `RUST_EXE` or `PS_EXE` to choose. A version that isn't there is skipped.

To publish a release, change `version` in `Cargo.toml`, then push a tag with the same number, like `v1.0.1`. GitHub Actions tests and builds it for every system.

## License

[MIT](LICENSE). This is not affiliated with Anthropic.
