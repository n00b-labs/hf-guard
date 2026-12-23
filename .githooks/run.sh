#!/bin/sh
# Runs check.py with the first Python that works. No Python, no commit: nothing passes unchecked.
dir=$(cd "$(dirname "$0")" && pwd)
command -v cygpath >/dev/null 2>&1 && dir=$(cygpath -m "$dir")
for py in py python3 python; do
	if "$py" -I -c 'import sys; sys.exit(sys.version_info < (3, 7))' >/dev/null 2>&1; then
		exec "$py" -I "$dir/check.py" "$@"
	fi
done
echo "No working Python, so nothing was checked -- refused." >&2
exit 1
