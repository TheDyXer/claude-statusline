#!/usr/bin/env python3
"""Parity test: the Rust, Python and PowerShell versions must print byte-identical lines.

Usage: python tests/test_parity.py [--show]
  --show  also print each rendered line with the color codes stripped

Uses the newest Rust build in target/. Set RUST_EXE to pick another one.
Uses pwsh if installed, otherwise Windows PowerShell. Set PS_EXE to pick one.
A version that isn't there is skipped.

Every run points CLAUDE_CONFIG_DIR at a test folder, so the usage files in your real ~/.claude
are never touched.
"""
import atexit
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PS1 = os.path.join(ROOT, 'statusline.ps1')
PY = os.path.join(ROOT, 'statusline.py')
RUST_BUILDS = [os.path.join(ROOT, 'target', profile, 'claude-statusline' + ('.exe' if os.name == 'nt' else ''))
               for profile in ('release', 'debug')]

N = 1790424000  # fixed "now" (2026-09-26 12:00 UTC)
H, D = 3600, 86400
BADGE = '\x1b[30;48;5;208m work \x1b[0m'
DIM, CYAN, R = '\x1b[90m', '\x1b[1;36m', '\x1b[0m'

TMP = tempfile.mkdtemp(prefix='statusline-test-')
atexit.register(shutil.rmtree, TMP, True)
NO_CONFIG = os.path.join(TMP, 'no-config')  # never created, so no usage files are written


def full(**over):
    d = {
        'model': {'display_name': 'Opus 5.5'},
        'effort': {'level': 'medium'},
        'context_window': {'total_input_tokens': 15500, 'context_window_size': 200000, 'used_percentage': 8},
        'rate_limits': {
            'five_hour': {'used_percentage': 62, 'resets_at': N + 7530},
            'seven_day': {'used_percentage': 41, 'resets_at': N + 3 * D + 14 * H + 120},
        },
    }
    d.update(over)
    return json.dumps(d)


def limits(five=None, week=None):
    rl = {}
    if five is not None:
        rl['five_hour'] = five
    if week is not None:
        rl['seven_day'] = week
    return json.dumps({'model': {'display_name': 'Opus 5.5'}, 'rate_limits': rl})


def ctx(pct, used=None, total=None):
    cw = {'used_percentage': pct}
    if used is not None:
        cw['total_input_tokens'] = used
    if total is not None:
        cw['context_window_size'] = total
    return json.dumps({'model': {'display_name': 'Opus 5.5'}, 'context_window': cw})


def cache(**pc):
    return json.dumps({'model': {'display_name': 'Opus 5.5'}, 'prompt_cache': pc})


def warm(left, ttl='1h', **extra):
    """A warm cache that goes cold `left` seconds after the test's "now"."""
    return {'warm': True, 'caching_observed': True, 'ttl': ttl, 'expires_at': N + left, **extra}


def clock(ts):
    return time.strftime('%H:%M', time.localtime(int(ts)))


# Exact bytes, so the versions can't all be wrong the same way and still match
MODEL = f'{CYAN}Opus 5.5{R}{DIM} | {R}'
EXPECT = {}

GREEN, YELLOW, RED = '32', '33', '31'

# (name, prompt_cache input or a full line, expected cache part with colors stripped
# (None = hidden), expected color)
CACHE_CASES = [
    ('cache warm 1h 47m left', cache(**warm(47 * 60)), f'cache ({clock(N + 2820)} · 47m)', GREEN),
    ('cache 1h 12m00s left green', cache(**warm(720)), f'cache ({clock(N + 720)} · 12m)', GREEN),
    ('cache 1h 11m59s left yellow', cache(**warm(719)), f'cache ({clock(N + 719)} · 11m)', YELLOW),
    ('cache 5m 60s left green', cache(**warm(60, ttl='5m')), f'cache ({clock(N + 60)} · 1m)', GREEN),
    ('cache 5m 59s left yellow', cache(**warm(59, ttl='5m')), f'cache ({clock(N + 59)} · <1m)', YELLOW),
    ('cache ttl 10m parses', cache(**warm(100, ttl='10m')), f'cache ({clock(N + 100)} · 1m)', YELLOW),
    ('cache ttl unreadable stays green', cache(**warm(10, ttl='weird')), f'cache ({clock(N + 10)} · <1m)', GREEN),
    ('cache ttl missing stays green', cache(warm=True, expires_at=N + 10), f'cache ({clock(N + 10)} · <1m)', GREEN),
    ('cache float expires_at', cache(**warm(1500.9)), f'cache ({clock(N + 1500)} · 25m)', GREEN),
    ('cache expired', cache(**warm(-1)), 'cache cold', RED),
    ('cache expires right now', cache(**warm(0)), 'cache cold', RED),
    ('cache not warm', cache(warm=False, caching_observed=True, ttl='1h', expires_at=None), 'cache cold', RED),
    ('cache warm without expires_at', cache(warm=True, caching_observed=True, ttl='1h'), 'cache cold', RED),
    ('cache warm as a string', cache(**warm(600, warm='true')), 'cache cold', RED),
    ('cache expires_at as a string', cache(**warm(0, expires_at=str(N + 600))), 'cache cold', RED),
    ('cache caching not reported', cache(warm=False, caching_observed=False, ttl='5m', expires_at=None), None, None),
    ('cache not an object', json.dumps({'model': {'display_name': 'Opus 5.5'}, 'prompt_cache': 'warm'}), None, None),
    ('cache in full line', full(prompt_cache=warm(47 * 60)), f'cache ({clock(N + 2820)} · 47m)', GREEN),
]
EXPECT_CACHE = {name: (part, color) for name, _, part, color in CACHE_CASES}
EXPECT['cache warm 1h 47m left'] = f'{MODEL}{DIM}cache{R} \x1b[32m({clock(N + 2820)} · 47m){R}\n'
EXPECT['ctx percent matches the tokens'] = f'{MODEL}{DIM}Ctx:{R} \x1b[32m9%{R} {DIM}(86.9k/1M){R}\n'
EXPECT['half an emoji in another field'] = f'{CYAN}Opus 5.5{R}\n'
EXPECT['cache expired'] = f'{MODEL}{DIM}cache{R} \x1b[31mcold{R}\n'

CASES = [
    ('full payload', full()),
    ('session start', json.dumps({'model': {'display_name': 'Opus 5.5'},
                                  'context_window': {'total_input_tokens': 0, 'context_window_size': 200000,
                                                     'used_percentage': None, 'current_usage': None}})),
    ('empty object', '{}'),
    ('invalid json', 'not json'),
    ('unicode model', json.dumps({'model': {'display_name': 'Ópus ✨'}})),
    *[(f'effort {lv}', full(effort={'level': lv})) for lv in ('low', 'medium', 'high', 'xhigh', 'max', 'turbo', 'High')],
    ('half an emoji in another field', json.dumps({'model': {'display_name': 'Opus 5.5'}, 'session_name': 'a \ud83d'})),
    ('ctx tokens 999/1000', ctx(49.6, 999, 1000)),
    ('ctx tokens 15550/1M', ctx(79.4, 15550, 1000000)),
    ('ctx tokens 1.25M/1M', ctx(80, 1250000, 1000000)),
    ('ctx tokens 999999/200k', ctx(23.5, 999999, 200000)),
    ('ctx tokens 1000/200k', ctx(24.5, 1000, 200000)),
    ('ctx percent matches the tokens', ctx(22, 86999, 1000000)),
    ('ctx 49.6 rounds up to yellow', ctx(49.6)),
    ('ctx 79.4 stays yellow', ctx(79.4)),
    ('ctx 80 red', ctx(80)),
    ('ctx 23.5 round-half-even', ctx(23.5)),
    ('ctx 24.5 round-half-even', ctx(24.5)),
    ('ctx size 0', ctx(10, 500, 0)),
    ('ctx tokens null', ctx(10)),
    ('5h grace raw green', limits({'used_percentage': 3, 'resets_at': N + 18000 - 300})),
    ('5h grace raw yellow', limits({'used_percentage': 55, 'resets_at': N + 18000 - 300})),
    ('5h pace yellow', limits({'used_percentage': 45, 'resets_at': N + 9000})),
    ('5h pace red', limits({'used_percentage': 45, 'resets_at': N + 14400})),
    ('5h pace green at 75%', limits({'used_percentage': 75, 'resets_at': N + 900})),
    ('5h 90 always red', limits({'used_percentage': 90, 'resets_at': N + 900})),
    ('5h 89.5 rounds to 90', limits({'used_percentage': 89.5, 'resets_at': N + 900})),
    ('5h no resets_at', limits({'used_percentage': 60})),
    ('5h reset passed', limits({'used_percentage': 30, 'resets_at': N - 10})),
    ('5h reset beyond window', limits({'used_percentage': 30, 'resets_at': N + 20000})),
    ('5h <1m', limits({'used_percentage': 30, 'resets_at': N + 30})),
    ('5h 45m', limits({'used_percentage': 30, 'resets_at': N + 2730})),
    ('5h 1h 00m', limits({'used_percentage': 30, 'resets_at': N + 3610})),
    ('5h float resets_at', limits({'used_percentage': 30.4, 'resets_at': N + 7530.7})),
    ('wk 1d 0h', limits(week={'used_percentage': 20, 'resets_at': N + D + 30})),
    ('wk 6d 23h', limits(week={'used_percentage': 5, 'resets_at': N + 6 * D + 23 * H + 1800})),
    ('wk 23h 05m', limits(week={'used_percentage': 20, 'resets_at': N + 23 * H + 330})),
    ('wk day 6 at 60% green', limits(week={'used_percentage': 60, 'resets_at': N + D})),
    ('wk day 1 at 45% red', limits(week={'used_percentage': 45, 'resets_at': N + 6 * D})),
    ('wk only (no 5h)', limits(week={'used_percentage': 41, 'resets_at': N + 3 * D})),
]
CASES += [(name, payload) for name, payload, _, _ in CACHE_CASES]

# Expected colors, so the test catches all versions being wrong in the same way.
COLOR_NAMES = {'32': 'green', '33': 'yellow', '31': 'red', '34': 'blue', '94': 'bright-blue',
               '35': 'magenta', '1;95': 'bold-bright-magenta', '1;36': 'bold-cyan', '90': 'gray'}
EXPECTED_COLORS = {
    'full payload': ['effort blue', 'ctx green', '5h red', 'wk yellow'],
    'effort low': ['effort plain'], 'effort medium': ['effort blue'], 'effort high': ['effort bright-blue'],
    'effort xhigh': ['effort magenta'], 'effort max': ['effort bold-bright-magenta'],
    'effort turbo': ['effort plain'], 'effort High': ['effort bright-blue'],
    'ctx 49.6 rounds up to yellow': ['ctx yellow'], 'ctx 79.4 stays yellow': ['ctx yellow'],
    'ctx 80 red': ['ctx red'], 'ctx 23.5 round-half-even': ['ctx green'],
    'ctx tokens 1.25M/1M': ['ctx red'],
    '5h grace raw green': ['5h green'], '5h grace raw yellow': ['5h yellow'],
    '5h pace yellow': ['5h yellow'], '5h pace red': ['5h red'], '5h pace green at 75%': ['5h green'],
    '5h 90 always red': ['5h red'], '5h 89.5 rounds to 90': ['5h red'], '5h no resets_at': ['5h yellow'],
    '5h reset passed': ['5h green'], '5h reset beyond window': ['5h green'],
    'wk 1d 0h': ['wk green'], 'wk day 6 at 60% green': ['wk green'], 'wk day 1 at 45% red': ['wk red'],
    'cache in full line': ['ctx green', 'cache green', '5h red'],
}
NAMES = {'32': 'green', '33': 'yellow', '31': 'red'}
for _name, _, _part, _color in CACHE_CASES:
    if _color:
        EXPECTED_COLORS.setdefault(_name, []).append(f'cache {NAMES[_color]}')


def colors_in(line):
    found = []
    for part, pattern in (('effort', r'effort:\x1b\[0m (?:\x1b\[([0-9;]+)m)?[A-Za-z]'),
                          ('ctx', r'Ctx:\x1b\[0m \x1b\[([0-9;]+)m\d'),
                          ('cache', r'cache\x1b\[0m \x1b\[([0-9;]+)m[(a-z]'),
                          ('5h', r'5h\x1b\[0m \x1b\[([0-9;]+)m\d'),
                          ('wk', r'wk\x1b\[0m \x1b\[([0-9;]+)m\d')):
        m = re.search(pattern, line)
        if m:
            found.append(f'{part} {COLOR_NAMES.get(m.group(1), "plain") if m.group(1) else "plain"}')
    return found


def run(cmd, payload, extra_env=None):
    env = dict(os.environ, STATUSLINE_NOW=str(N), CLAUDE_CONFIG_DIR=NO_CONFIG)
    env.update(extra_env or {})
    return subprocess.run(cmd, input=payload.encode('utf-8'), capture_output=True, env=env, timeout=30).stdout


def strip(b):
    return re.sub(r'\x1b\[[0-9;]*m', '', b.decode('utf-8', 'replace')).rstrip('\n')


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    show = '--show' in sys.argv
    ps_exe = os.environ.get('PS_EXE') or shutil.which('pwsh') or shutil.which('powershell')
    ps_cmd = [ps_exe, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', PS1] if ps_exe else None
    py_cmd = [sys.executable, PY]
    rust_exe = os.environ.get('RUST_EXE') or max(filter(os.path.exists, RUST_BUILDS), key=os.path.getmtime, default=None)
    others = {}  # name: (command, label option)
    if rust_exe:
        others['rust'] = [os.path.abspath(rust_exe)], '--label'
    if ps_cmd:
        others['ps1'] = ps_cmd, '-Label'
    print(f'python: {sys.executable}\nrust: {rust_exe or "no build found (skipped)"}\n'
          f'powershell: {ps_exe or "not found (skipped)"}\n')

    failures = 0
    total = 0

    def check(name, ok, detail, rendered):
        nonlocal failures, total
        total += 1
        failures += not ok
        print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'  ->  {rendered}' if show else ''))
        if not ok:
            print(detail)

    def run_all(case):
        _, payload = case
        return run(py_cmd, payload), {v: run(cmd, payload) for v, (cmd, _) in others.items()}

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run_all, CASES))

    for (name, _), (b, outputs) in zip(CASES, results):
        for version, a in outputs.items():
            ok = a == b and b.endswith(b'\n') and b.count(b'\n') == 1
            check(f'parity {version}: {name}', ok, f'      {version}: {a!r}\n      py: {b!r}', strip(b))
        if name in EXPECTED_COLORS:
            got = colors_in(b.decode('utf-8'))
            missing = [c for c in EXPECTED_COLORS[name] if c not in got]
            check(f'colors: {name}', not missing, f'      expected {missing}, got {got}', strip(b))
        if name in EXPECT:
            want = EXPECT[name].encode('utf-8')
            check(f'exact: {name}', b == want, f'      want: {want!r}\n      got : {b!r}', strip(b))
        if name in EXPECT_CACHE:
            want_part = EXPECT_CACHE[name][0]
            got = next((p for p in strip(b).split(' | ') if p.startswith('cache ')), None)
            check(f'cache: {name}', got == want_part, f'      want: {want_part!r}\n      got : {got!r}', strip(b))

    # The cache part sits between Ctx and 5h
    line = strip(run(py_cmd, full(prompt_cache=warm(47 * 60))))
    check('cache placement', 'Ctx: 8% (15.5k/200k) | cache (' in line and ' · 47m) | 5h 62%' in line,
          f'      got: {line}', line)

    # weekly-usage.txt and five-hour-usage.txt: one line per change. The newest reply wins, so an idle session can't put
    # its old number back, but a real drop counts.
    week, later = N + 3 * D, N + 10 * D
    first, rise, drop = f'{N} 41.0 {week}', f'{N + 60} 98.5 {week}', f'{N + 90} 20.0 {week}'
    steps = [  # (what, reply time after N, used, resets_at, lines in the file afterwards)
        ('first number', 0, 41, week, [first]),
        ('same number', 30, 41, week, [first]),
        ('rise', 60, 98.5, week, [first, rise]),
        ('idle session', 50, 97, week, [first, rise]),
        ('last week', -D, 99, N - 4 * D, [first, rise]),
        ('drop', 90, 20, week, [first, rise, drop]),
        ('idle session after a drop', 60, 98.5, week, [first, rise, drop]),
        ('no reply time', None, 99, week, [first, rise, drop]),
        ('no reset time', 120, 99, None, [first, rise, drop]),
        ('new week starts over', 180, 2, later, [f'{N + 180} 2.0 {later}']),
        ('subagents after the last reply', 180, 3, later, [f'{N + 180} 2.0 {later}', f'{N + 180} 3.0 {later}']),
        ('damaged file starts over', 180, 3, later, [f'{N + 180} 3.0 {later}']),
    ]
    limit_files = {'seven_day': 'weekly-usage.txt', 'five_hour': 'five-hour-usage.txt'}
    for (version, cmd), (limit, name) in itertools.product(
            {'py': py_cmd, **{v: cmd for v, (cmd, _) in others.items()}}.items(), limit_files.items()):
        path = os.path.join(TMP, f'{limit}-{version}', name)
        os.makedirs(os.path.dirname(path))
        for what, reply_at, used, resets_at, want in steps:
            if what.startswith('damaged'):
                with open(path, 'w') as f:
                    f.write('half a li')
            payload = {'rate_limits': {limit: {'used_percentage': used, 'resets_at': resets_at}}}
            if reply_at is not None:
                payload['prompt_cache'] = warm(3600 + reply_at)
            run(cmd, json.dumps(payload), {'CLAUDE_CONFIG_DIR': os.path.dirname(path)})
            try:
                with open(path, encoding='utf-8', newline='') as f:
                    got = f.read()
            except OSError as e:
                got = str(e)
            check(f'{name} {version}: {what}', got == ''.join(w + '\n' for w in want),
                  f'      want: {want!r}\n      got : {got!r}', got)
        only = os.listdir(os.path.dirname(path))
        check(f'{name} {version}: no file for a limit the plan lacks', only == [name], f'      got: {only}', '')
    check('missing config folder stays missing', not os.path.exists(NO_CONFIG), f'      {NO_CONFIG} exists', '')

    for name, payload in (('badge + full payload', CASES[0][1]), ('badge alone', '{}')):
        plain = run(py_cmd, payload).decode('utf-8').rstrip('\n')
        want = (f'{BADGE} {plain}' if plain else BADGE) + '\n'
        got_py = run(py_cmd + ['--label', 'work'], payload).decode('utf-8')
        check(f'badge py: {name}', got_py == want, f'      want: {want!r}\n      got : {got_py!r}', strip(got_py.encode()))
        for version, (cmd, label_option) in others.items():
            got = run(cmd + [label_option, 'work'], payload).decode('utf-8')
            check(f'badge {version}: {name}', got == want, f'      want: {want!r}\n      got : {got!r}', strip(got.encode()))

    print(f'\n{total - failures}/{total} passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
