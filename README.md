# resume-after-limit

A deterministic Claude Code helper for usage-limit recovery.

This came out of heavy Fable/Opus-maxxing across two Max subscriptions: long multi-agent workflows kept hitting timed session limits, and the useful state was already in Claude's local session transcripts. The missing piece was boring automation: parse the reset time, remember the exact session id, and resume it later with a chosen message.

`resume-after-limit` does that without spending another model turn.

## What it does

Run the command from any terminal:

```sh
resume
```

The installer also exposes the explicit names `resume-after-limit` and
`claude-resume-after-limit`.

By default it opens a deterministic terminal picker across all local Claude projects. Pick the rate-limited session you want to resume. It then:

- reads Claude Code's local JSONL transcript for that session
- finds the latest timed rate-limit message, such as `resets 1:20am (Europe/Amsterdam)`
- installs a one-shot `cron` job for reset time + a small grace period
- later runs `claude --resume <session-id> --print <message>`
- writes logs to `~/.claude/resume-after-limit/logs`
- removes its job file and cron entry after it runs

Default resume message:

```text
pick up where you left off
```

Override it:

```sh
resume "continue the workflow and write the final docs"
```

Limit the picker to the current project:

```sh
resume --current-project
```

Skip the picker and use the newest current-project session transcript:

```sh
resume --no-picker
```

## Why not a Claude slash command?

Claude plugin slash commands are prompt-backed. They can run shell expansions, but invoking them still goes through Claude and consumes a model turn. That is exactly what you do not want when you are out of usage.

This tool is intentionally a normal deterministic executable.

## Install

Clone this repo, then install the command shims into your PATH:

```sh
git clone https://github.com/carlaost/resume-after-limit.git
cd resume-after-limit
scripts/install.sh
```

By default this installs `resume`, `resume-after-limit`, and
`claude-resume-after-limit` into `~/.local/bin`. Pass another target directory
if needed:

```sh
scripts/install.sh /usr/local/bin
```

If you want Claude Code to recognize it as a local plugin/skill too, copy or symlink the repo to:

```sh
~/.claude/skills/resume-after-limit
```

The executable commands remain the supported interface.

## Requirements

- macOS or Linux with `cron`
- Python 3.9+
- Claude Code installed and authenticated
- The machine must be awake at the scheduled time

For cron, the runner tries to reconstruct a usable Claude environment by loading `~/.claude/env.zsh` when present and by adding common Node/Homebrew paths.

## Limitations

- Works for timed session-limit messages containing a reset time.
- Does not automatically handle org monthly spend limits if Claude does not provide a reset time.
- Relies on Claude Code's local transcript layout under `~/.claude/projects`.

## Codex adapter notes

The same pattern should work for Codex with a thin adapter:

- transcript/session discovery: read Codex's local session store instead of `~/.claude/projects`
- rate-limit parser: match Codex's out-of-usage/reset wording
- resume runner: replace `claude --resume <id> --print <message>` with the Codex equivalent once the stable CLI/API resume surface is known
- scheduler: reuse the same one-shot cron/job/log machinery

The core abstraction is small:

```text
list_sessions() -> [{id, cwd, title, last_prompt, transcript_path}]
find_latest_timed_limit(transcript) -> reset_at
resume(session_id, message, cwd) -> subprocess
```

Everything else is product-specific plumbing.
