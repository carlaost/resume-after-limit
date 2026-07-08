---
name: resume-after-limit
description: Deterministic local helper for scheduling Claude Code to resume a session after a timed rate-limit reset.
---

Use the executable `resume` from a shell in the project directory. The installer also exposes `resume-after-limit` and `claude-resume-after-limit`. Do not use a Claude slash command for this workflow, because slash commands are prompt-backed and consume model usage.
