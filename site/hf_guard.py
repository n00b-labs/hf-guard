"""Wraps huggingface_hub's uploads: the program hf-guard reads what is sent and says whether it may leave.

Loaded by sitecustomize.py. Standard library only. HF_GUARD_SKIP=1 lets one run through.
"""
import functools
import importlib
import inspect
import json
import os
import subprocess

PROGRAM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "hf-guard.exe" if os.name == "nt" else "hf-guard")


class HfGuardError(RuntimeError):
    pass


def skipped():
    return os.environ.get("HF_GUARD_SKIP") == "1"


def _ask(texts, files, data):
    """Texts and paths go as one line of JSON, contents in memory follow it. Returns the refusal, or ""."""
    question = {"texts": texts, "files": files, "data": [(name, size) for name, size, _ in data]}
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}  # no console window

    def send(part):
        """False: the program has stopped. What it said is read below."""
        try:
            p.stdin.write(part)
            return True
        except OSError:
            return False

    p = subprocess.Popen([PROGRAM, "check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **flags)
    try:
        going = send(json.dumps(question).encode("ascii") + b"\n")
        for _, size, source in data:
            if isinstance(source, bytes):
                going = going and send(source)
                continue
            back = source.tell()
            try:
                source.seek(0)
                while going and size > 0:
                    part = source.read(min(size, 1 << 20))
                    if not part:
                        raise EOFError("a file ended early")
                    going = send(part)
                    size -= len(part)
            finally:
                source.seek(back)
        try:
            p.stdin.close()
        except OSError:
            pass
        answer = p.stdout.read().decode("utf-8")
        error = p.stderr.read().decode("utf-8", "replace").strip()
        if p.wait() or not answer:
            raise RuntimeError(error or "%s stopped with code %s" % (PROGRAM, p.returncode))
        answer = json.loads(answer)
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer["message"]
    finally:
        if p.poll() is None:
            p.kill()
        for pipe in (p.stdin, p.stdout, p.stderr):
            try:
                pipe.close()
            except OSError:
                pass
        p.wait()


_fine = set()  # files that were clean, by size and time: one upload asks for them several times


def _check(pairs, texts=()):
    if skipped():
        return
    try:
        files, data, keys = [], [], []
        for source, name in pairs:
            if isinstance(source, (str, os.PathLike)):
                path = os.path.abspath(os.fspath(source))
                st = os.stat(path)
                key = (path, str(name), st.st_size, st.st_mtime_ns)
                if key not in _fine:
                    files.append((path, str(name)))
                    keys.append(key)
            elif isinstance(source, (bytes, bytearray, memoryview)):
                source = bytes(source)
                data.append((str(name), len(source), source))
            else:
                back = source.tell()
                size = source.seek(0, 2)
                source.seek(back)
                data.append((str(name), size, source))
        texts = [(label, str(text)) for label, text in texts if text]
        refusal = _ask(texts, files, data) if texts or files or data else ""
    except Exception as e:
        raise HfGuardError("hf-guard: the check itself failed (%s: %s), so the upload is refused. "
                           "HF_GUARD_SKIP=1 lets one run through." % (type(e).__name__, e)) from e
    if refusal:
        raise HfGuardError(refusal)
    _fine.update(keys)


def _check_ops(ops, texts=()):
    fresh = [op for op in ops if hasattr(op, "path_or_fileobj") and not getattr(op, "_hf_guard_ok", False)]
    _check(((op.path_or_fileobj, op.path_in_repo) for op in fresh), texts)
    for op in fresh:
        # A path is checked again (cheaply, by size and mtime): the file may change in between.
        if not isinstance(op.path_or_fileobj, (str, os.PathLike)):
            op._hf_guard_ok = True


def _wrap(owner, name, before=None, after=None):
    original = getattr(owner, name)
    signature = inspect.signature(original)

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        if before is not None:
            bound = signature.bind(*args, **kwargs)
            before(bound.arguments)
            args, kwargs = bound.args, bound.kwargs
        result = original(*args, **kwargs)
        if after is not None:
            after(result)
        return result

    setattr(owner, name, wrapper)


def _texts(a):
    return [(k, a.get(k)) for k in ("commit_message", "commit_description")]


def _before_commit(a):
    a["operations"] = list(a["operations"])
    _check_ops(a["operations"], _texts(a))


def _before_additions(a):
    a["additions"] = list(a["additions"])
    _check_ops(a["additions"])


def _before_large_folder(a):
    # Its workers retry any error for ever, so the whole folder is judged before they start.
    from huggingface_hub.utils import filter_repo_objects
    root = os.path.abspath(os.path.expanduser(os.fspath(a["folder_path"])))
    names = [os.path.relpath(os.path.join(d, f), root).replace("\\", "/") for d, _, fs in os.walk(root) for f in fs]
    ignore = a.get("ignore_patterns") or []
    ignore = [ignore] if isinstance(ignore, str) else list(ignore)
    names = filter_repo_objects(names, allow_patterns=a.get("allow_patterns"),
                                ignore_patterns=ignore + [".git", ".git/*", "*/.git", "**/.git/**",
                                                          ".cache/huggingface/*", "**/.cache/huggingface/**"])
    _check((os.path.join(root, n), n) for n in names)


def _before_bucket(a):
    if a.get("add"):
        a["add"] = list(a["add"])
        _check((x.source, x.destination) if hasattr(x, "source") else (x[0], x[1]) for x in a["add"])


def _refuse(*args, **kwargs):
    if not skipped():
        raise HfGuardError("hf-guard: this huggingface_hub has no upload function the guard knows, so uploads are "
                           "refused. Update hf-guard, or set HF_GUARD_SKIP=1 for one run.")


def patch(module):
    if module.__name__.endswith("._commit_api"):
        # Every repository upload asks this first, and it already sends the files' first bytes.
        name = next((n for n in ("_fetch_upload_modes", "fetch_upload_modes") if hasattr(module, n)), None)
        module._hf_guard_ok = name is not None
        if name:
            _wrap(module, name, _before_additions)
        return
    api = module.HfApi
    try:
        # Newer versions load it only at the first upload.
        commit_api = importlib.import_module("huggingface_hub._commit_api")
    except ImportError:
        commit_api = None
    known = getattr(commit_api, "_hf_guard_ok", False) and hasattr(api, "create_commit")
    known = known and (hasattr(api, "_batch_bucket_files") or not hasattr(api, "batch_bucket_files"))
    if not known:
        for name in ("create_commit", "upload_file", "upload_folder", "upload_large_folder", "batch_bucket_files"):
            if hasattr(api, name):
                _wrap(api, name, _refuse)
    else:
        _wrap(api, "create_commit", _before_commit)
        if hasattr(api, "preupload_lfs_files"):
            _wrap(api, "preupload_lfs_files", _before_additions)
        if hasattr(api, "_prepare_upload_folder_additions"):
            _wrap(api, "_prepare_upload_folder_additions", None, _check_ops)
        _wrap(api, "upload_folder", lambda a: _check((), _texts(a)))
        if hasattr(api, "upload_large_folder"):
            _wrap(api, "upload_large_folder", _before_large_folder)
        for name in ("batch_bucket_files", "_batch_bucket_files"):
            if hasattr(api, name):
                _wrap(api, name, _before_bucket)
    # The module's own functions are methods bound before the wrapping: bind them again.
    for name in ("create_commit", "preupload_lfs_files", "upload_file", "upload_folder", "upload_large_folder",
                 "batch_bucket_files"):
        if hasattr(module, name) and hasattr(module, "api") and hasattr(api, name):
            setattr(module, name, getattr(module.api, name))
