#!/bin/sh
# The git hook against local repositories: nothing here reaches the network.
G=${HF_GUARD_DIR:-$(cd "$(dirname "$0")/../target/release" && pwd)}; R=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); command -v cygpath >/dev/null 2>&1 && T=$(cygpath -m "$T")
trap 'cd /; rm -rf "$T"' EXIT
N="$T/new"; mkdir "$N"; E=hf-guard; command -v cygpath >/dev/null 2>&1 && E=hf-guard.exe; cp "$G/$E" "$N/"
export HF_GUARD_HOME="$N"
FAILED="$T/failed"; Z=0000000000000000000000000000000000000000; U=https://huggingface.co/a/b
ok() { echo "ok   $1"; }
fail() { echo "FAIL $1"; cat o 2>/dev/null; echo x >>"$FAILED"; }
export GIT_CONFIG_NOSYSTEM=1 PYTHONDONTWRITEBYTECODE=1 GIT_ALLOW_PROTOCOL=file

# ---- files and LFS
cd "$T"; export GIT_CONFIG_GLOBAL="$T/gc3"; git lfs install --skip-repo >/dev/null; git init -q gw2; cd gw2
hook(){ printf 'refs/heads/m %s refs/heads/m 0000000000000000000000000000000000000000\n' "$(git rev-parse HEAD)" | "$N/$E" pre-push origin "$1" >o 2>&1; e=$?; [ $e = $2 ] && echo "ok   git $3" || fail "git $3 $e"; }
git config user.name t; git config user.email t@users.noreply.huggingface.co; U=https://huggingface.co/a/b; echo hi >a; git add a; git commit -qm "feat: a"; hook $U 0 clean
echo '*.bin filter=lfs -text' >.gitattributes; printf 'x\0C:\\Users\\someone1\\runs\0' >m.bin; git add .gitattributes m.bin; git commit -qm b; hook $U 1 lfs; hook git@hf.co:a/b 1 ssh; hook https://github.com/a/b 0 github

# ---- e-mails
cd "$T"; export GIT_CONFIG_GLOBAL="$T/gc4"; git config --global user.name t; git config --global user.email alice@mail.test
git init -q gm; cd gm; Z=0000000000000000000000000000000000000000
hook(){ printf 'x %s refs/heads/m %s\n' "$(git rev-parse ${5:-HEAD})" "${4:-$Z}" | "$N/$E" pre-push origin "$2" >o 2>&1; e=$?; [ $e = $1 ] && echo "ok   $3" || fail "$3 ($e)"; }
U=https://huggingface.co/a/b; NR=alice@users.noreply.huggingface.co
git commit -q --allow-empty -m one; hook 1 $U "personal author"; OLD=$(git rev-parse HEAD); hook 0 https://github.com/a/b "github untouched"
hook 0 $U "already on the remote" $OLD
git config user.email $NR; git commit -q --amend --no-edit --allow-empty --reset-author; hook 0 $U "after the printed fix"
git commit -q --allow-empty --author "A <alice@mail.test>" -m two; hook 1 $U "author only"; git commit -q --amend --no-edit --allow-empty --reset-author
GIT_COMMITTER_EMAIL=alice@mail.test git commit -q --allow-empty -m three; hook 1 $U "committer only"; git commit -q --amend --no-edit --allow-empty --reset-author; hook 0 $U "clean again"
git commit -q --allow-empty -m "four

Signed-off-by: Alice <alice@mail.test>"; hook 1 $U "signed-off-by"; git commit -q --amend --allow-empty -m "four

Co-Authored-By: X <noreply@anthropic.com>"; hook 0 $U "noreply trailer"
GIT_COMMITTER_EMAIL=alice@mail.test git tag -a v1 -m v1; hook 1 $U "tagger" "" v1
B=$(git rev-parse HEAD); git config user.email alice@mail.test; for i in 1 2 3 4 5; do git commit -q --allow-empty -m c$i; done; hook 1 $U "five commits"
git config user.email $NR; git rebase -q -r --exec "git commit -q --amend --no-edit --allow-empty --reset-author" $B >/dev/null 2>&1; hook 0 $U "after the printed rebase"; [ $(git rev-list --count $B..HEAD) = 5 ] && echo "ok   five commits kept" || fail count
git config user.email alice@mail.test; git commit -q --allow-empty -m w; echo alice@mail.test > "$N/allow.txt"; hook 0 $U "allow.txt"; rm "$N/allow.txt"

git config user.email $NR; git commit -q --amend --no-edit --reset-author --allow-empty; hook 0 $U "before deny.txt"
echo t >"$N/deny.txt"; hook 1 $U "author name in deny.txt"; rm "$N/deny.txt"

# ---- addresses of the Hub, commits it already has, the installed hook
cd "$T"; export GIT_CONFIG_GLOBAL="$T/gc9"; mkdir aw; cd aw
git init -q --bare hub.git; git init -q w; git config --global url."$T/aw/hub.git".insteadOf https://huggingface.co/a/b
cd w; git config user.name x; git config user.email t@users.noreply.huggingface.co; Z=0000000000000000000000000000000000000000
hook(){ printf 'refs/heads/m %s refs/heads/m %s\n' "$(git rev-parse HEAD)" "${5:-$Z}" | "$N/$E" pre-push "$1" "$2" >o 2>&1; e=$?; [ $e = $3 ] && echo "ok   $4" || fail "$4 exit $e"; }
U=https://huggingface.co/a/b
echo 'C:\Users\someone1\runs' >a; git add a; git commit -qm a; hook origin $U 1 dirty
git update-ref refs/remotes/origin/m HEAD; hook origin $U 1 "stale tracking ref"
hook $U D:/x/bare 1 "typed hub url, rewritten"
for u in https://huggingface.co:443/x/y HTTPS://HUGGINGFACE.CO/x/y https://huggingface.co./x/y https://u:t@huggingface.co/x/y git@hf.co:x/y ssh://git@hf.co:22/x/y hf.co:x/y; do hook origin $u 1 "spelling $u"; done
for u in https://github.com/a/hf.co git@github.com:huggingface.co/x.git D:/r/huggingface.co /srv/hf.co ../hf.co https://nothf.co/a; do hook origin $u 0 "not the hub $u"; done
mkdir -p ../bin; printf '#!/bin/sh\n[ "$2" = hf-alias ] && echo "hostname hf.co" || echo "hostname $2"\n' >../bin/ssh; chmod +x ../bin/ssh
PATH="$(cd ../bin && pwd):$PATH"; hook origin git@hf-alias:x/y 1 "ssh alias"; hook origin git@gh-alias:x/y 0 "other alias"
git push -q "$T/aw/hub.git" HEAD:refs/heads/main 2>&1; echo clean >b; git add b; git commit -qm b; hook origin $U 0 "old commit is on the hub"
hook origin $U 0 "same, with sha" "$(git rev-parse HEAD~1)"
# the real hook from the config; then with its folder gone
V=HF_GUARD_TEST_HOOK; HF_GUARD_TEST_VARIABLE=$V HF_GUARD_HOME="$T/aw/g" "$N/$E" install >o || fail install
command -v reg >/dev/null 2>&1 && for v in $V ${V}_PATH; do MSYS_NO_PATHCONV=1 reg delete 'HKCU\Environment' /v $v /f >/dev/null; done
git remote add origin $U; git push -q origin HEAD:refs/heads/main >o 2>&1 && echo "ok   real clean push" || fail "real clean push"
echo 'D: /home/someone1/x' >c; git add c; git commit -qm c; git remote set-url origin $U; git push $U HEAD:refs/heads/main >o 2>&1 && fail "real dirty push went" || grep -q "hf-guard: this push" o && echo "ok   real dirty push refused" || fail "real dirty push"
rm -rf ../g; git init -q --bare ../o.git; git push ../o.git HEAD:refs/heads/main >o 2>&1 && grep -q "program is gone" o && echo "ok   folder gone, push works" || fail "folder gone"

# ---- this repository's own hooks
cd "$T"; unset GIT_CONFIG_GLOBAL; export GIT_CONFIG_GLOBAL="$T/gc5"; git config --global user.name t; git config --global user.email t@mail.test
git init -q own; cd own; cp -r "$R/.githooks" "$R/examples" .; export HF_GUARD_PROGRAM="$N/$E"; git config core.hooksPath .githooks; mkdir tests
want() { w=$1; l=$2; shift 2; "$@" >o 2>&1; e=$?; [ $e -gt 0 ] && e=1; [ $e = $w ] && ok "own: $l" || fail "own: $l"; }
ME=$(basename "$HOME")
git add .; want 0 "clean commit" git commit -m "feat: start"
echo 'C:\Users\someone1\x' >a; git add a; want 1 "path in a file" git commit -m "feat: a"; git mv -f a tests/a
want 0 "invented path in tests" git commit -m "test: a"
echo "C:/Users/$ME/x" >tests/b; git add tests/b; want 1 "own name in tests" git commit -m "test: b"
K=$(printf 'A%.0s' 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34)
echo "k = hf_$K" >tests/k; git reset -q; git add tests/k; want 1 "key in tests" git commit -m "test: k"
echo "word_hf_$K" >tests/k; git add tests/k; want 0 "not a key" git commit -m "test: k"; git add tests/b
want 0 "skipped by hand" git commit --no-verify -m "test: b"
git init -q --bare ../own.git; want 1 "push after a skipped check" git push ../own.git HEAD:refs/heads/main
git reset -q --hard HEAD~1; want 0 "clean push" git push ../own.git HEAD:refs/heads/main
echo 'C:\Users\someone1\y' >tests/y; git add tests/y; git commit -qm "test: y"; cp tests/y y; git add y; git commit -q --no-verify -m "feat: y"
want 1 "a copy from tests, skipped by hand, is stopped at push" git push ../own.git HEAD:refs/heads/main; git reset -q --hard HEAD~2
want 1 "no type" git commit --allow-empty -m "some change"; want 1 "path in the message" git commit --allow-empty -m "fix: read C:/Users/someone1/x"
want 1 "not English" git commit --allow-empty -m "fix: $(printf '\320\264\320\276\320\261\320\260\320\262\320\270\320\273')"
want 0 "scope and !" git commit --allow-empty -m "fix(git)!: x"

n=$(cat "$FAILED" 2>/dev/null | wc -l); echo "FAILURES $((n))"; [ "$((n))" = 0 ]
