#!/bin/sh
# Global pre-push hook (git config --global hook.hf-guard.*). Arguments: remote name, URL.
host() {
	h=${1#*://}; h=${h%%/*}; h=${h##*@}; h=${h%%:*}; h=${h%.}
	printf %s "$h" | tr A-Z a-z
}
is_hub() {
	case "$1" in huggingface.co|*.huggingface.co|hf.co|*.hf.co) return 0 ;; esac
	return 1
}
if ! is_hub "$(host "$1")"; then
	h=$(host "$2")
	case "$2" in
		http://*|https://*|/*|.*|?:*|file:*) ;;
		*:*) is_hub "$h" || h=$(ssh -G "$h" 2>/dev/null | sed -n 's/^hostname //p') ;;  # an alias from ~/.ssh/config
	esac
	is_hub "$h" || exit 0
fi
dir=$(cd "$(dirname "$0")" && pwd)
command -v cygpath >/dev/null 2>&1 && dir=$(cygpath -m "$dir")
for py in py python3 python; do
	if "$py" -I -c 'import sys; sys.exit(sys.version_info < (3, 7))' >/dev/null 2>&1; then
		exec "$py" -I "$dir/hf_guard.py" pre-push "$@"
	fi
done
echo "hf-guard: no working Python, so nothing was checked -- push refused." >&2
exit 1
