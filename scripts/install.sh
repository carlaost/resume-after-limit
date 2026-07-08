#!/bin/sh
set -eu

repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
target_dir=${1:-"$HOME/.local/bin"}

mkdir -p "$target_dir"

ln -sf "$repo_dir/scripts/resume_after_limit.py" "$target_dir/claude-resume-after-limit"
ln -sf "$target_dir/claude-resume-after-limit" "$target_dir/resume-after-limit"
ln -sf "$target_dir/claude-resume-after-limit" "$target_dir/resume"
chmod +x "$repo_dir/scripts/resume_after_limit.py"

printf 'Installed commands in %s:\n' "$target_dir"
printf '  claude-resume-after-limit\n'
printf '  resume-after-limit\n'
printf '  resume\n'
