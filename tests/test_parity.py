#!/usr/bin/env python3
"""Parity test: the Rust, Python and PowerShell versions must print byte-identical lines.

Usage: python tests/test_parity.py [--show]
  --show  also print each rendered line with the color codes stripped

Uses the newest Rust build in target/. Set RUST_EXE to pick another one.
Uses pwsh if installed, otherwise Windows PowerShell. Set PS_EXE to pick one.
A version that isn't there is skipped.

Every run points CLAUDE_CONFIG_DIR at a folder of test settings (empty by default), so the
advisor part never depends on your real ~/.claude/settings.json.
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
NO_CONFIG = os.path.join(TMP, 'no-config')  # never created, so there's no settings.json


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


def setting(value):
    return json.dumps({'advisorModel': value})


NO_FILE = object()  # transcript_path set, but the file doesn't exist


def advisor(name, user=None, local=None, project=None, env=None, base=None, transcript=None):
    """A case with its own settings files, given as raw text (None = no file).

    transcript is the raw text of the session transcript (see jl); it's passed as
    transcript_path in the input.
    """
    root = os.path.join(TMP, re.sub(r'[^a-z0-9]+', '-', name.lower()))
    files = {('config', 'settings.json'): user,
             ('project', '.claude', 'settings.local.json'): local,
             ('project', '.claude', 'settings.json'): project,
             ('session.jsonl',): None if transcript is NO_FILE else transcript}
    for rel, text in files.items():
        if text is not None:
            path = os.path.join(root, *rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8', newline='') as f:
                f.write(text)
    payload = dict(base or {'model': {'display_name': 'Opus 5.5'}})
    payload['workspace'] = {'project_dir': os.path.join(root, 'project')}
    if transcript is not None:
        payload['transcript_path'] = os.path.join(root, 'session.jsonl')
    return name, json.dumps(payload), {'CLAUDE_CONFIG_DIR': os.path.join(root, 'config'), **(env or {})}


def jl(*entries):
    """Transcript lines the way Claude Code writes them: compact JSON, one per line."""
    return ''.join(json.dumps(e, separators=(',', ':'), ensure_ascii=False) + '\n' for e in entries)


def reply(model='claude-opus-5-5', **extra):
    """An assistant entry. Claude Code puts an advisorModel on every one, even with no advisor on."""
    return {'type': 'assistant', 'advisorModel': 'claude-opus-5-6',
            'message': {'model': model, 'role': 'assistant', 'content': [{'type': 'text', 'text': 'ok ✨ ő'}]}, **extra}


def advisor_tool(model, available=True, **extra):
    """What Claude Code adds when an advisor is turned on or off for the conversation."""
    return {'isSidechain': False, 'attachment': {'type': 'advisor_tool', 'available': available, 'model': model},
            'type': 'attachment', **extra}


def on(model):
    """The start of a conversation that runs with an advisor."""
    return advisor_tool(model), reply()


COMPACTED = {'type': 'system', 'subtype': 'compact_boundary', 'content': 'Conversation compacted'}


def command_output(text):
    """What /advisor leaves in the transcript."""
    return {'type': 'user', 'message': {'role': 'user',
                                        'content': f'<local-command-stdout>{text}</local-command-stdout>'}}


def tool_result(text):
    return {'type': 'user', 'message': {'role': 'user',
                                        'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': text}]}}


TAIL = 16 * 1024 * 1024  # how much of the transcript the scripts read, from the end


def filler(size):
    """Exactly `size` bytes of complete transcript lines that decide nothing."""
    base = len(jl(tool_result('')))
    lines = []
    while size - (base + 1000) >= base:
        lines.append(tool_result('x' * 1000))
        size -= base + 1000
    lines.append(tool_result('x' * (size - base)))
    return jl(*lines)


def window(offset):
    """An advisor_tool entry that starts `offset` bytes after the start of the window, then a reply.

    Negative: the window starts inside the line before it. 0: exactly at its start.
    Positive: inside the entry, so it's cut off and can't decide.
    """
    line, last = jl(advisor_tool('claude-opus-5-5')), jl(reply())
    return jl(tool_result('y' * 100)) + line + filler(TAIL - len((line + last).encode('utf-8')) + offset) + last



KEEPS = ('Advisor set to Fable 5.1\nThe current conversation keeps Opus 5.5 as its advisor model until /clear '
         'or /compact, so the tool it has already declared stays unchanged; turning the advisor on or off '
         'applies right away.')
WEAKER = ('Advisor set to Sonnet 5\nSonnet 5 is less capable than the current main model (Opus 5.5), so the '
          'advisor will not activate. Choose a more capable model.')
UNSUPPORTED = ('Advisor set to Opus 5.5\nHaiku 3 (claude-3-haiku) does not support the advisor. It will '
               'activate when you switch to a supported main model.')


# Notes Claude Code 2.1.288 adds after /advisor
KEEPS_NEW = ('Advisor set to Opus 5.5\nThe current conversation keeps Fable 5.1 as its advisor until /clear or '
             '/compact, so the prompt it has already sent stays unchanged; the new setting applies from there and '
             'in new conversations.')
RUNS_WITHOUT = ('Advisor set to Opus 5.5\nThe current conversation runs without the advisor until /clear or '
                '/compact, so the prompt it has already sent stays unchanged; the new setting applies from there '
                'and in new conversations.')
REFUSED = ('Advisor set to Opus 5.5\nThe API refused the advisor for the current conversation, so it runs '
           'without one until /clear or /compact; the setting applies from there and in new conversations.')
DISABLED_KEEPS = ('Advisor disabled\nThe current conversation keeps Fable 5.1 as its advisor until /clear or '
                  '/compact, so the prompt it has already sent stays unchanged; the new setting applies from there '
                  'and in new conversations.')
WEAKER_KEEPS = ('Advisor set to Sonnet 5\nNote: Sonnet 5 is less capable than the current main model (Opus 5.5), '
                'so the advisor will not activate. Choose a more capable advisor, or switch to a smaller main '
                'model.\nThe current conversation keeps Fable 5.1 as its advisor until /clear or /compact, so the '
                'prompt it has already sent stays unchanged; the new setting applies from there and in new '
                'conversations.')


OFF = {'CLAUDE_CODE_DISABLE_ADVISOR_TOOL': '1'}

ADVISOR_CASES = [
    advisor('advisor no settings files'),
    advisor('advisor key absent', user='{"theme": "dark"}'),
    advisor('advisor fable', user=setting('fable')),
    advisor('advisor opus', user=setting('opus')),
    advisor('advisor sonnet', user=setting('sonnet')),
    advisor('advisor claude-opus-5-5', user=setting('claude-opus-5-5')),
    advisor('advisor claude-fable-5-1', user=setting('claude-fable-5-1')),
    advisor('advisor claude-sonnet-5', user=setting('claude-sonnet-5')),
    advisor('advisor dated haiku id', user=setting('claude-haiku-4-5-20251001')),
    advisor('advisor uppercase alias', user=setting('FABLE')),
    advisor('advisor padded alias', user=setting(' fable ')),
    advisor('advisor unknown name', user=setting('my-gateway-model')),
    advisor('advisor null', user=setting(None)),
    advisor('advisor empty string', user=setting('')),
    advisor('advisor number', user=setting(5)),
    advisor('advisor wrong key case', user='{"AdvisorModel": "opus"}'),
    advisor('advisor malformed user file', user='{"advisorModel": "opus",'),
    advisor('advisor user file with BOM', user='﻿' + setting('opus')),
    advisor('advisor top-level array', user='[{"advisorModel": "opus"}]'),
    advisor('advisor local beats user', user=setting('fable'), local=setting('opus')),
    advisor('advisor project beats user', user=setting('fable'), project=setting('sonnet')),
    advisor('advisor local beats project', project=setting('sonnet'), local=setting('claude-opus-5-5')),
    advisor('advisor local null turns off', user=setting('fable'), local=setting(None)),
    advisor('advisor project without key', user=setting('fable'), project='{"theme": "dark"}'),
    advisor('advisor malformed local skipped', user=setting('fable'), local='not json'),
    advisor('advisor disabled by env 1', user=setting('fable'), env=OFF),
    advisor('advisor disabled by env true', user=setting('fable'), env={'CLAUDE_CODE_DISABLE_ADVISOR_TOOL': 'True'}),
    advisor('advisor env 0 keeps it', user=setting('fable'), env={'CLAUDE_CODE_DISABLE_ADVISOR_TOOL': '0'}),
    advisor('advisor in full line', user=setting('fable'), base=json.loads(full())),
    # The session transcript beats settings; settings are the fallback
    advisor('transcript opus session', user=setting('fable'), transcript=jl(*on('claude-opus-5-5'))),
    advisor('transcript advisor off in session', user=setting('fable'), transcript=jl(reply())),
    advisor('transcript skips synthetic', user=setting('fable'),
            transcript=jl(reply(model='<synthetic>'))),
    advisor('transcript advisor no longer available', user=setting('fable'),
            transcript=jl(*on('claude-opus-5-5'), advisor_tool('claude-opus-5-5', available=False))),
    advisor('transcript compacted without advisor', user=setting('fable'),
            transcript=jl(*on('claude-opus-5-5'), COMPACTED, reply())),
    advisor('transcript compacted with advisor', user=setting('fable'),
            transcript=jl(reply(), COMPACTED, *on('claude-opus-5-5'))),
    advisor('transcript skips sidechain', user=setting('fable'),
            transcript=jl(*on('claude-opus-5-5'), advisor_tool('claude-fable-5-1', isSidechain=True))),
    advisor('transcript /advisor set to', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output('Advisor set to Opus 5.5'))),
    advisor('transcript /advisor disabled', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output('Advisor disabled'))),
    advisor('transcript /advisor keeps note', user=setting('fable'),
            transcript=jl(*on('claude-opus-5-5'), command_output(KEEPS))),
    advisor('transcript /advisor will not activate', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output(WEAKER))),
    advisor('transcript /advisor will activate when', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output(UNSUPPORTED))),
    advisor('transcript /advisor keeps note 2.1.288', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output(KEEPS_NEW))),
    advisor('transcript /advisor runs without', user=setting('fable'),
            transcript=jl(reply(), command_output(RUNS_WITHOUT))),
    advisor('transcript /advisor refused', user=setting('fable'),
            transcript=jl(reply(), command_output(REFUSED))),
    advisor('transcript /advisor disabled keeps', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output(DISABLED_KEEPS))),
    advisor('transcript /advisor weaker keeps', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output(WEAKER_KEEPS))),
    advisor('transcript /advisor for this session', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output(
                'Advisor set to Opus 5.5 for this session — run /advisor in the terminal to change your '
                'default'))),
    advisor('transcript /advisor this session only', user=setting('fable'),
            transcript=jl(*on('claude-fable-5-1'), command_output('Advisor set to Opus 5.5 (this session only)'))),
    advisor('transcript reply after /advisor wins', user=setting('opus'),
            transcript=jl(command_output('Advisor set to Opus 5.5'), *on('claude-fable-5-1'))),
    advisor('transcript tool result ignored', user=setting('opus'),
            transcript=jl(*on('claude-fable-5-1'),
                          tool_result('<local-command-stdout>Advisor set to Opus 5.5</local-command-stdout>'))),
    advisor('transcript half-written last line', user=setting('fable'),
            transcript=jl(*on('claude-opus-5-5')) + '{"attachment":{"type":"advisor_tool","available":true,"model":"cl'),
    advisor('transcript half an emoji', user=setting('fable'),
            transcript=jl(reply()).replace('ok ✨', '\\ud83d')),
    advisor('transcript reply without a model', user=setting('fable'),
            transcript=jl(reply(message={'role': 'assistant'}))),
    advisor('transcript CRLF', user=setting('fable'), transcript=jl(*on('claude-opus-5-5')).replace('\n', '\r\n')),
    advisor('transcript window starts before entry', user=setting('fable'), transcript=window(-20)),
    advisor('transcript window starts at entry', user=setting('fable'), transcript=window(0)),
    advisor('transcript window cuts entry', user=setting('fable'), transcript=window(1)),
    advisor('transcript missing file', user=setting('fable'), transcript=NO_FILE),
    advisor('transcript empty file', user=setting('fable'), transcript=''),
    advisor('transcript nothing decisive', user=setting('fable'),
            transcript=jl(tool_result('hi'), command_output('Something else'))),
    advisor('transcript env disable wins', user=setting('fable'), transcript=jl(*on('claude-opus-5-5')), env=OFF),
]

# Expected advisor for every advisor case: a script that ignored the transcript or settings
# would still match the other script, so parity alone can't catch it
EXPECT_ADVISOR = {
    'advisor no settings files': 'none selected', 'advisor key absent': 'none selected', 'advisor fable': 'Fable',
    'advisor opus': 'Opus', 'advisor sonnet': 'Sonnet', 'advisor claude-opus-5-5': 'Opus 5.5',
    'advisor claude-fable-5-1': 'Fable 5.1', 'advisor claude-sonnet-5': 'Sonnet 5',
    'advisor dated haiku id': 'Haiku 4.5', 'advisor uppercase alias': 'Fable', 'advisor padded alias': 'Fable',
    'advisor unknown name': 'my-gateway-model', 'advisor null': 'none selected', 'advisor empty string': 'none selected',
    'advisor number': 'none selected', 'advisor wrong key case': 'none selected', 'advisor malformed user file': 'none selected',
    'advisor user file with BOM': 'Opus', 'advisor top-level array': 'none selected', 'advisor local beats user': 'Opus',
    'advisor project beats user': 'Sonnet', 'advisor local beats project': 'Opus 5.5',
    'advisor local null turns off': 'none selected', 'advisor project without key': 'Fable',
    'advisor malformed local skipped': 'Fable', 'advisor disabled by env 1': 'off',
    'advisor disabled by env true': 'off', 'advisor env 0 keeps it': 'Fable', 'advisor in full line': 'Fable',
    'transcript opus session': 'Opus 5.5', 'transcript advisor off in session': 'none selected',
    'transcript skips synthetic': 'Fable', 'transcript advisor no longer available': 'none selected',
    'transcript compacted without advisor': 'none selected', 'transcript compacted with advisor': 'Opus 5.5',
    'transcript skips sidechain': 'Opus 5.5', 'transcript /advisor set to': 'Opus 5.5',
    'transcript /advisor disabled': 'none selected', 'transcript /advisor keeps note': 'Opus 5.5',
    'transcript /advisor will not activate': 'none selected', 'transcript /advisor will activate when': 'none selected',
    'transcript reply after /advisor wins': 'Fable 5.1', 'transcript tool result ignored': 'Fable 5.1',
    'transcript half-written last line': 'Opus 5.5', 'transcript CRLF': 'Opus 5.5',
    'transcript window starts before entry': 'Opus 5.5', 'transcript window starts at entry': 'Opus 5.5',
    'transcript window cuts entry': 'Fable',
    'transcript missing file': 'Fable', 'transcript empty file': 'Fable', 'transcript nothing decisive': 'Fable',
    'transcript /advisor keeps note 2.1.288': 'Fable 5.1', 'transcript /advisor runs without': 'none selected',
    'transcript /advisor refused': 'none selected', 'transcript /advisor disabled keeps': 'Fable 5.1',
    'transcript /advisor weaker keeps': 'Fable 5.1', 'transcript /advisor for this session': 'Opus 5.5',
    'transcript /advisor this session only': 'Opus 5.5',
    'transcript half an emoji': 'none selected', 'transcript reply without a model': 'none selected',
    'transcript env disable wins': 'off',
}

# Exact bytes, so the versions can't all be wrong the same way and still match
MODEL = f'{CYAN}Opus 5.5{R}{DIM} | {R}'
NONE = f'\x1b[33mnone selected{R}'
EXPECT = {
    'advisor fable': f'{MODEL}{DIM}advisor:{R} {CYAN}Fable{R}\n',
    'advisor claude-opus-5-5': f'{MODEL}{DIM}advisor:{R} {CYAN}Opus 5.5{R}\n',
    'advisor key absent': f'{MODEL}{DIM}advisor:{R} {NONE}\n',
    'transcript opus session': f'{MODEL}{DIM}advisor:{R} {CYAN}Opus 5.5{R}\n',
    'transcript advisor off in session': f'{MODEL}{DIM}advisor:{R} {NONE}\n',
    'advisor disabled by env 1': f'{MODEL}{DIM}advisor:{R} {DIM}off{R}\n',
}

GREEN, YELLOW, RED = '32', '33', '31'
OFF_ADVISOR = f'{DIM}advisor:{R} {NONE}{DIM} | {R}'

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
EXPECT['cache warm 1h 47m left'] = f'{MODEL}{OFF_ADVISOR}{DIM}cache{R} \x1b[32m({clock(N + 2820)} · 47m){R}\n'
EXPECT['ctx percent matches the tokens'] = f'{MODEL}{OFF_ADVISOR}{DIM}Ctx:{R} \x1b[32m9%{R} {DIM}(86.9k/1M){R}\n'
EXPECT['half an emoji in another field'] = f'{MODEL}{DIM}advisor:{R} {NONE}\n'
EXPECT['cache expired'] = f'{MODEL}{OFF_ADVISOR}{DIM}cache{R} \x1b[31mcold{R}\n'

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
# (name, payload, extra env); only the advisor cases need their own settings
CASES += [(name, payload) for name, payload, _, _ in CACHE_CASES]
CASES = [(name, payload, {}) for name, payload in CASES] + ADVISOR_CASES

# Expected colors, so the test catches all versions being wrong in the same way.
COLOR_NAMES = {'32': 'green', '33': 'yellow', '31': 'red', '34': 'blue', '94': 'bright-blue',
               '35': 'magenta', '1;95': 'bold-bright-magenta', '1;36': 'bold-cyan', '90': 'gray'}
EXPECTED_COLORS = {
    'full payload': ['effort blue', 'advisor yellow', 'ctx green', '5h red', 'wk yellow'],
    'advisor in full line': ['effort blue', 'advisor bold-cyan', 'ctx green', '5h red', 'wk yellow'],
    'advisor fable': ['advisor bold-cyan'], 'advisor key absent': ['advisor yellow'],
    'transcript opus session': ['advisor bold-cyan'], 'transcript advisor off in session': ['advisor yellow'],
    'advisor disabled by env 1': ['advisor gray'], 'transcript /advisor runs without': ['advisor yellow'],
    'transcript /advisor keeps note 2.1.288': ['advisor bold-cyan'],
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
                          ('advisor', r'advisor:\x1b\[0m \x1b\[([0-9;]+)m[A-Za-z]'),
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
    env.pop('CLAUDE_CODE_DISABLE_ADVISOR_TOOL', None)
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
        _, payload, extra_env = case
        return run(py_cmd, payload, extra_env), {v: run(cmd, payload, extra_env) for v, (cmd, _) in others.items()}

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run_all, CASES))

    for (name, _, _), (b, outputs) in zip(CASES, results):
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
        if name in EXPECT_ADVISOR:
            m = re.search(r'advisor: (.*?)(?: \||$)', strip(b))
            got = m[1] if m else None
            check(f'advisor: {name}', got == EXPECT_ADVISOR[name],
                  f'      want: {EXPECT_ADVISOR[name]!r}\n      got : {got!r}', strip(b))
        if name in EXPECT_CACHE:
            want_part = EXPECT_CACHE[name][0]
            got = next((p for p in strip(b).split(' | ') if p.startswith('cache ')), None)
            check(f'cache: {name}', got == want_part, f'      want: {want_part!r}\n      got : {got!r}', strip(b))

    # The advisor part sits between effort and Ctx
    line = strip(run(py_cmd, CASES[0][1]))
    check('advisor placement', 'effort: medium | advisor: none selected | Ctx: 8%' in line, f'      got: {line}', line)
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
