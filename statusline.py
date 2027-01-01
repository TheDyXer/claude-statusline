#!/usr/bin/env python3
"""claude-statusline: Python version (macOS, Linux, or Windows with Python 3).

https://github.com/TheDyXer/claude-statusline

Usage in settings.json:
  python3 /home/<you>/.claude/statusline.py [--label NAME]

Keep in step with src/ (Rust) and statusline.ps1: tests/test_parity.py checks that all three
print identical output.
"""
import argparse
import json
import math
import os
import re
import sys
import time
from datetime import datetime

DOT = '·'

# ANSI color setup
E = '\x1b'
RESET = f'{E}[0m'
DIM = f'{E}[90m'
BOLD_CYAN = f'{E}[1;36m'
GREEN = f'{E}[32m'
YELLOW = f'{E}[33m'
RED = f'{E}[31m'
BADGE = f'{E}[30;48;5;208m'

# low and unknown levels stay uncolored
EFFORT_COLORS = {
    'medium': f'{E}[34m',
    'high': f'{E}[94m',
    'xhigh': f'{E}[35m',
    'max': f'{E}[1;95m',
}

TTL = re.compile(r'([0-9]+)([smh])')
TTL_UNITS = {'s': 1, 'm': 60, 'h': 3600}

# STATUSLINE_NOW (unix seconds) pins the clock for tests
NOW = int(os.environ['STATUSLINE_NOW']) if os.environ.get('STATUSLINE_NOW') else int(time.time())


def raw_color(pct):
    if pct < 50:
        return GREEN
    if pct < 80:
        return YELLOW
    return RED


def pace_color(used, resets_at, window):
    """Color by projected usage at reset if the current rate holds.

    90%+ is always red; the first 10% of a window uses raw thresholds.
    """
    shown = round(used)
    if shown >= 90:
        return RED
    if resets_at <= 0:
        return raw_color(shown)
    elapsed = min(1.0, (window - (resets_at - NOW)) / window)
    if elapsed < 0.1:
        return raw_color(shown)
    projected = used / elapsed
    if projected < 80:
        return GREEN
    if projected <= 100:
        return YELLOW
    return RED


def format_countdown(resets_at):
    secs_left = resets_at - NOW
    if secs_left <= 0:
        return None
    if secs_left < 60:
        return '<1m'
    mins = secs_left // 60
    if mins >= 1440:
        return f'{mins // 1440}d {(mins % 1440) // 60}h'
    if mins >= 60:
        return f'{mins // 60}h {mins % 60:02d}m'
    return f'{mins}m'


def format_tokens(n):
    """850, 1k, 15.5k, 200k, 1.2M (truncated, not rounded)."""
    n = int(n)
    if n < 1000:
        return str(n)
    t, unit = (n // 100, 'k') if n < 1_000_000 else (n // 100_000, 'M')
    if t % 10 == 0:
        return f'{t // 10}{unit}'
    return f'{t // 10}.{t % 10}{unit}'


def format_cache(pc):
    """When the prompt cache goes cold; None hides the part.

    Yellow in the last 20% of the cache's lifetime, "cold" once it has expired.
    """
    if not isinstance(pc, dict) or pc.get('caching_observed') is False:
        return None
    expires = pc.get('expires_at')
    is_number = isinstance(expires, (int, float)) and not isinstance(expires, bool)
    left = int(math.floor(expires)) - NOW if is_number else 0
    if pc.get('warm') is not True or left <= 0:
        return f'{DIM}cache{RESET} {RED}cold{RESET}'
    m = TTL.fullmatch(pc['ttl']) if isinstance(pc.get('ttl'), str) else None
    ttl = int(m[1]) * TTL_UNITS[m[2]] if m else 0
    color = YELLOW if left * 5 < ttl else GREEN
    when = datetime.fromtimestamp(NOW + left).strftime('%H:%M')
    return f'{DIM}cache{RESET} {color}({when} {DOT} {format_countdown(NOW + left)}){RESET}'


def config_dir():
    """Claude Code's config folder."""
    return os.environ.get('CLAUDE_CONFIG_DIR') or os.path.join(os.path.expanduser('~'), '.claude')


def format_limit(name, limit, window, time_format):
    if not isinstance(limit, dict) or limit.get('used_percentage') is None:
        return None
    used = float(limit['used_percentage'])
    resets_at = int(math.floor(float(limit['resets_at']))) if limit.get('resets_at') else 0
    color = pace_color(used, resets_at, window)
    seg = f'{DIM}{name}{RESET} {color}{round(used)}%{RESET}'
    if resets_at > 0:
        when = datetime.fromtimestamp(resets_at).strftime(time_format)
        left = format_countdown(resets_at)
        if left:
            when += f' {DOT} {left}'
        seg += f' {DIM}({when}){RESET}'
    return seg


def build(data, label):
    parts = []

    # 1. Model display name
    model = data.get('model')
    if isinstance(model, dict) and model.get('display_name'):
        parts.append(f'{BOLD_CYAN}{model["display_name"]}{RESET}')

    # 2. Effort level
    effort = data.get('effort')
    if isinstance(effort, dict) and effort.get('level'):
        level = str(effort['level'])
        c = EFFORT_COLORS.get(level.lower())
        val = f'{c}{level}{RESET}' if c else level
        parts.append(f'{DIM}effort:{RESET} {val}')

    # 3. Context window usage
    cw = data.get('context_window')
    if isinstance(cw, dict) and cw.get('used_percentage') is not None:
        pct = float(cw['used_percentage'])
        tokens = ''
        used, total = cw.get('total_input_tokens'), cw.get('context_window_size')
        if used is not None and total is not None and float(total) > 0:
            # used_percentage can be relative to a smaller auto-compact window than context_window_size
            pct = float(used) / float(total) * 100
            tokens = f' {DIM}({format_tokens(used)}/{format_tokens(total)}){RESET}'
        pct = round(pct)
        parts.append(f'{DIM}Ctx:{RESET} {raw_color(pct)}{pct}%{RESET}{tokens}')

    # 4. Prompt cache: when it goes cold
    seg = format_cache(data.get('prompt_cache'))
    if seg:
        parts.append(seg)

    # 5 & 6. Rate limits (5-hour session + 7-day weekly)
    rl = data.get('rate_limits')
    if isinstance(rl, dict):
        for seg in (format_limit('5h', rl.get('five_hour'), 18000, '%H:%M'),
                    format_limit('wk', rl.get('seven_day'), 604800, '%a %H:%M')):
            if seg:
                parts.append(seg)

    line = f'{DIM} | {RESET}'.join(parts)
    if label:
        tag = f'{BADGE} {label} {RESET}'
        line = f'{tag} {line}' if line else tag
    return line


def save_limit(data, name, file):
    """Add a limit to its file in the config folder when it has changed.

    One line per change: time of the reply, percent used, reset time (unix seconds). The newest
    reply of any session wins: idle sessions keep reporting the number from their last one, and
    Anthropic can lower the usage in the middle of a week. Errors are ignored: the status line
    matters more.
    """
    try:
        limit, cache = data['rate_limits'][name], data['prompt_cache']
        used, resets_at = f'{float(limit["used_percentage"]):.1f}', int(math.floor(float(limit['resets_at'])))
        ttl = TTL.fullmatch(cache['ttl'])
        # every reply renews the prompt cache
        reply_at = int(math.floor(cache['expires_at'])) - int(ttl[1]) * TTL_UNITS[ttl[2]]
        path = os.path.join(config_dir(), file)
        mode = 'w'
        try:
            with open(path, encoding='utf-8') as f:
                fields = f.read().splitlines()[-1].split(' ')
            last_reply, last_used, last_reset = int(fields[0]), float(fields[1]), int(fields[2])
        except (FileNotFoundError, IndexError, ValueError):
            pass  # no file yet, or a damaged one: start over
        else:
            # reset times less than an hour apart belong to the same window
            same_window = abs(resets_at - last_reset) < 3600
            if (reply_at, float(used)) <= (last_reply, last_used) or same_window and float(used) == last_used:
                return
            mode = 'a' if same_window else 'w'
        with open(path, mode, encoding='utf-8', newline='\n') as f:
            f.write(f'{reply_at} {used} {resets_at}\n')
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--label')
    args = parser.parse_args()
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    except Exception:
        data = None
    data = data if isinstance(data, dict) else {}
    line = build(data, args.label)
    sys.stdout.buffer.write((line + '\n').encode('utf-8'))
    sys.stdout.buffer.flush()
    save_limit(data, 'seven_day', 'weekly-usage.txt')
    save_limit(data, 'five_hour', 'five-hour-usage.txt')


if __name__ == '__main__':
    main()
