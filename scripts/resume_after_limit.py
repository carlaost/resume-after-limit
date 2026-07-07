#!/usr/bin/env python3
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
STATE_DIR = HOME / '.claude' / 'resume-after-limit'
JOBS_DIR = STATE_DIR / 'jobs'
LOG_DIR = STATE_DIR / 'logs'
DEFAULT_TZ = 'Europe/Amsterdam'

RATE_LIMIT_RE = re.compile(r"You've hit your .*?(?:session limit|usage limit).*?resets\s+([^·\n]+?)(?:\s*\(([^)]+)\))?(?:$|[·\n])", re.I)
TIME_RE = re.compile(r'^(\d{1,2})(?::(\d{2}))?\s*([ap]m)?$', re.I)


def project_key(cwd: str) -> str:
    return cwd.rstrip('/').replace('/', '-') or '-'


def iter_json_objects(path: Path):
    with path.open(errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:
                continue


def text_from_record(rec):
    msg = rec.get('message') or {}
    content = msg.get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(str(part.get('text', '')) for part in content if isinstance(part, dict))
    content = rec.get('content')
    if isinstance(content, str):
        return content
    return ''



def parse_timestamp(value):
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except Exception:
        return None


def short(text, width=88):
    text = ' '.join(str(text).split())
    if len(text) <= width:
        return text
    return text[: max(0, width - 1)] + '…'


def summarize_transcript(path: Path):
    summary = {
        'path': path,
        'session_id': path.stem,
        'cwd': '',
        'title': '',
        'last_prompt': '',
        'last_limit_text': '',
        'last_limit_at': None,
        'mtime': dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc),
    }
    for rec in iter_json_objects(path):
        if rec.get('sessionId'):
            summary['session_id'] = rec.get('sessionId')
        if rec.get('cwd'):
            summary['cwd'] = rec.get('cwd')
        if rec.get('type') == 'ai-title' and rec.get('aiTitle'):
            summary['title'] = rec.get('aiTitle')
        if rec.get('type') == 'last-prompt' and rec.get('lastPrompt'):
            summary['last_prompt'] = rec.get('lastPrompt')
        text = text_from_record(rec)
        if rec.get('error') == 'rate_limit' or rec.get('apiErrorStatus') == 429 or ('hit your' in text and 'limit' in text):
            summary['last_limit_text'] = text
            summary['last_limit_at'] = parse_timestamp(rec.get('timestamp'))
    return summary


def session_files(cwd: str, all_projects=False):
    projects = HOME / '.claude' / 'projects'
    if all_projects:
        files = list(projects.glob('*/*.jsonl'))
    else:
        pdir = projects / project_key(cwd)
        files = list(pdir.glob('*.jsonl')) if pdir.exists() else []
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def choose_session(cwd: str, all_projects=False, limit=20):
    summaries = [summarize_transcript(p) for p in session_files(cwd, all_projects)]
    summaries = [s for s in summaries if s['last_limit_text'] and RATE_LIMIT_RE.search(s['last_limit_text'])]
    summaries.sort(key=lambda s: s['last_limit_at'] or s['mtime'], reverse=True)
    summaries = summaries[:limit]
    if not summaries:
        scope = 'all projects' if all_projects else cwd
        raise SystemExit(f'No rate-limited Claude sessions found for {scope}.')
    if not sys.stdin.isatty():
        raise SystemExit('Session picker requires an interactive terminal. Pass --session-id/--transcript for non-interactive use.')

    print('Rate-limited Claude sessions:')
    for i, item in enumerate(summaries, 1):
        when = item['last_limit_at'].astimezone().strftime('%Y-%m-%d %H:%M %Z') if item['last_limit_at'] else item['mtime'].astimezone().strftime('%Y-%m-%d %H:%M %Z')
        label = item['title'] or item['last_prompt'] or item['session_id']
        cwd_label = item['cwd'] or str(item['path'].parent)
        print(f'{i:2d}. {when}  {item["session_id"]}')
        print(f'    {short(label)}')
        print(f'    {short(cwd_label)}')
        print(f'    {short(item["last_limit_text"], 110)}')
    while True:
        raw = input('Select session number (or q to cancel): ').strip().lower()
        if raw in {'q', 'quit', 'cancel', ''}:
            raise SystemExit('Cancelled.')
        if raw.isdigit() and 1 <= int(raw) <= len(summaries):
            chosen = summaries[int(raw) - 1]
            print(f'Selected {chosen["session_id"]}')
            return chosen['path']
        print(f'Enter a number from 1 to {len(summaries)}, or q.')

def newest_session_for_cwd(cwd: str):
    pdir = HOME / '.claude' / 'projects' / project_key(cwd)
    if not pdir.exists():
        raise SystemExit(f'No Claude project transcript directory found for {cwd}: {pdir}')
    files = sorted(pdir.glob('*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise SystemExit(f'No Claude session transcripts found in {pdir}')
    return files[0]


def find_latest_rate_limit(transcript: Path):
    last = None
    for rec in iter_json_objects(transcript):
        if rec.get('error') == 'rate_limit' or rec.get('apiErrorStatus') == 429 or 'hit your' in text_from_record(rec):
            text = text_from_record(rec)
            if 'hit your' in text and ('limit' in text or rec.get('error') == 'rate_limit'):
                last = (rec, text)
    return last


def parse_reset(text: str, now: dt.datetime):
    m = RATE_LIMIT_RE.search(text)
    if not m:
        if 'monthly spend limit' in text.lower():
            raise SystemExit('Latest limit is an org monthly spend limit, not a timed session reset. I cannot schedule this automatically unless Claude gives a reset time.')
        raise SystemExit(f'Could not find a reset time in latest rate-limit text: {text!r}')
    raw = m.group(1).strip().rstrip('.')
    tz_name = (m.group(2) or DEFAULT_TZ).strip()
    try:
        zone = ZoneInfo(tz_name)
    except Exception:
        zone = ZoneInfo(DEFAULT_TZ)
    local_now = now.astimezone(zone)

    # Common Claude wording: "1:20am" / "7:50pm" / "4:30pm".
    tm = TIME_RE.match(raw.lower().replace(' ', ''))
    if tm:
        hour = int(tm.group(1))
        minute = int(tm.group(2) or '0')
        ampm = (tm.group(3) or '').lower()
        if ampm == 'pm' and hour != 12:
            hour += 12
        if ampm == 'am' and hour == 12:
            hour = 0
        reset = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if reset <= local_now:
            reset += dt.timedelta(days=1)
        return reset

    # Accept an ISO-ish timestamp if Anthropic ever changes the wording.
    try:
        parsed = dt.datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=zone)
        return parsed.astimezone(zone)
    except Exception:
        raise SystemExit(f'Unsupported reset time format: {raw!r}')



def load_cron_env():
    env = os.environ.copy()
    env.setdefault('HOME', str(HOME))
    env.setdefault('USER', os.environ.get('USER', HOME.name))
    nvm_bin = HOME / '.nvm' / 'versions' / 'node' / 'v22.18.0' / 'bin'
    path_parts = [str(nvm_bin), '/opt/homebrew/bin', '/opt/homebrew/sbin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin']
    existing_path = env.get('PATH', '')
    if existing_path:
        path_parts.append(existing_path)
    env['PATH'] = ':'.join(dict.fromkeys(path_parts))
    env.setdefault('NVM_BIN', str(nvm_bin))
    env.setdefault('NVM_DIR', str(HOME / '.nvm'))

    env_file = HOME / '.claude' / 'env.zsh'
    if env_file.exists():
        for line in env_file.read_text(errors='ignore').splitlines():
            line = line.strip()
            if not line.startswith('export ') or '=' not in line:
                continue
            key, val = line[len('export '):].split('=', 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                env[key] = val
    return env

def crontab_lines():
    proc = subprocess.run(['crontab', '-l'], text=True, capture_output=True)
    if proc.returncode != 0:
        return []
    return proc.stdout.splitlines()


def install_crontab(lines):
    data = '\n'.join(lines).rstrip() + '\n'
    proc = subprocess.run(['crontab', '-'], input=data, text=True, capture_output=True)
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.strip() or 'failed to install crontab')


def remove_marker(marker: str):
    lines = [ln for ln in crontab_lines() if marker not in ln]
    install_crontab(lines)


def schedule(args):
    cwd = str(Path(args.cwd).resolve())
    message = args.message.strip() or 'pick up where you left off'
    if args.transcript:
        transcript = Path(args.transcript).expanduser()
    elif args.no_picker:
        transcript = newest_session_for_cwd(cwd)
    else:
        transcript = choose_session(cwd, not args.current_project, args.limit)
    session_id = args.session_id or transcript.stem
    latest = find_latest_rate_limit(transcript)
    if not latest:
        raise SystemExit(f'No rate-limit message found in {transcript}')
    rec, text = latest
    record_ts = rec.get('timestamp')
    try:
        base_time = dt.datetime.fromisoformat(str(record_ts).replace('Z', '+00:00')) if record_ts else dt.datetime.now(dt.timezone.utc)
    except Exception:
        base_time = dt.datetime.now(dt.timezone.utc)
    reset_at = parse_reset(text, base_time) + dt.timedelta(minutes=args.grace_minutes)
    if reset_at <= dt.datetime.now(reset_at.tzinfo):
        raise SystemExit(
            'The latest timed rate-limit reset in this session has already passed '
            f'({reset_at.strftime("%Y-%m-%d %H:%M %Z")}). Run Claude normally, or wait for the next limit message.'
        )

    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    job_id = f'{session_id}-{reset_at.strftime("%Y%m%d%H%M")}'
    job = {
        'job_id': job_id,
        'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        'cwd': cwd,
        'session_id': session_id,
        'message': message,
        'transcript': str(transcript),
        'reset_at': reset_at.isoformat(),
        'claude_bin': args.claude_bin or shutil.which('claude') or '/Users/carlaostmann/.nvm/versions/node/v22.18.0/bin/claude',
    }
    job_path = JOBS_DIR / f'{job_id}.json'
    job_path.write_text(json.dumps(job, indent=2) + '\n')

    script = Path(__file__).resolve()
    marker = f'# claude-resume-after-limit {job_id}'
    minute, hour, day, month = reset_at.minute, reset_at.hour, reset_at.day, reset_at.month
    command = f'{minute} {hour} {day} {month} * /usr/bin/python3 {script} --run {job_path}'
    lines = [ln for ln in crontab_lines() if job_id not in ln]
    lines.extend(['', marker, command])
    install_crontab(lines)

    print(f'Scheduled Claude resume for session {session_id}')
    print(f'Project: {cwd}')
    print(f'When: {reset_at.strftime("%Y-%m-%d %H:%M %Z")}')
    print(f'Message: {message}')
    print(f'Job: {job_path}')
    print(f'Log dir: {LOG_DIR}')


def run_job(job_path_arg: str):
    job_path = Path(job_path_arg).expanduser()
    job = json.loads(job_path.read_text())
    marker = f'# claude-resume-after-limit {job["job_id"]}'
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f'{job["job_id"]}-{dt.datetime.now().strftime("%Y%m%d-%H%M%S")}.log'
    cmd = [job['claude_bin'], '--resume', job['session_id'], '--print', job['message']]
    status = 127
    with log_path.open('a') as log:
        log.write(f'[{dt.datetime.now().isoformat()}] cwd={job["cwd"]}\n')
        log.write('command: ' + ' '.join(cmd) + '\n')
        log.flush()
        try:
            proc = subprocess.run(cmd, cwd=job['cwd'], env=load_cron_env(), text=True, stdout=log, stderr=subprocess.STDOUT)
            status = proc.returncode
        finally:
            log.write(f'[{dt.datetime.now().isoformat()}] exit={status}\n')
    remove_marker(marker)
    try:
        job_path.unlink()
    except FileNotFoundError:
        pass
    raise SystemExit(status)


def main():
    ap = argparse.ArgumentParser(description='Schedule Claude Code to resume after a rate-limit reset. By default, opens an all-projects terminal picker.')
    ap.add_argument('--cwd', default=os.getcwd())
    ap.add_argument('message_words', nargs='*', help='message to send after reset; defaults to pick up where you left off')
    ap.add_argument('--message', default='')
    ap.add_argument('--session-id')
    ap.add_argument('--current-project', action='store_true', help='picker only shows timed rate-limited sessions from the current project')
    ap.add_argument('--no-picker', action='store_true', help='do not show picker; use newest current-project transcript unless --session-id/--transcript is provided')
    ap.add_argument('--limit', type=int, default=20, help='maximum sessions to show in picker')
    ap.add_argument('--transcript')
    ap.add_argument('--claude-bin')
    ap.add_argument('--grace-minutes', type=int, default=2)
    ap.add_argument('--run')
    args = ap.parse_args()
    if args.message_words and not args.message:
        args.message = ' '.join(args.message_words)
    if args.run:
        run_job(args.run)
    schedule(args)

if __name__ == '__main__':
    main()
