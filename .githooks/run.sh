#!/bin/sh
# hf-guard checks its own repository: the one built here, or the one installed. Without it nothing is committed.
root=$(cd "$(dirname "$0")/.." && pwd)
for program in "$HF_GUARD_PROGRAM" "$root/target/release/hf-guard" "$HOME/.hf-guard/hf-guard"; do
	for file in "$program" "$program.exe"; do
		[ -f "$file" ] && exec "$file" own-hook "$@"
	done
done
echo "hf-guard is neither built nor installed, so nothing was checked -- refused. Run: cargo build --release" >&2
exit 1
