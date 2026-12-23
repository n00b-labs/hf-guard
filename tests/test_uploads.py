"""Every upload call of the installed huggingface_hub against a local server. Needs PYTHONPATH=<guard>/site."""

import http.server, io, json, os, sys, tempfile, threading

T = tempfile.mkdtemp()
os.chdir(T)
os.mkdir("dirty")
os.mkdir("clean")
open("dirty/config.json", "w").write(json.dumps({"_name_or_path": "C:\\Users\\someone1\\m"}))
open("clean/a.txt", "w").write("hello")
reqs = []


class H(http.server.BaseHTTPRequestHandler):
    def do(self):
        reqs.append(self.command + " " + self.path)
        self.send_response(403)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = do_PUT = do_HEAD = do

    def log_message(self, *a):
        pass


s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=s.serve_forever, daemon=True).start()
os.environ["HF_ENDPOINT"] = "http://127.0.0.1:%d" % s.server_port
import huggingface_hub as h
from huggingface_hub import HfApi, CommitOperationAdd as Op
from huggingface_hub.utils._runtime import is_xet_available

print("==", h.__version__, "xet", is_xet_available())
api = HfApi(token="x")
D = open("dirty/config.json", "rb").read()
bad = 0


def t(n, f, block):
    global bad
    reqs.clear()
    try:
        f()
        r = "returned"
    except Exception as e:
        r = type(e).__name__
        r += "(wrong)" * (r == "HfGuardError" and "would publish" not in str(e))
    ok = (r == "HfGuardError" and not reqs) if block else (r != "HfGuardError" and len(reqs) > 0)
    bad += not ok
    print("ok  " if ok else "FAIL", n, r, len(reqs), "requests")


for d, b in (("dirty", True), ("clean", False)):
    c = D if b else b"hello"
    p = d + ("/config.json" if b else "/a.txt")
    t(d + " upload_file path", lambda: api.upload_file(path_or_fileobj=p, path_in_repo="a", repo_id="a/b"), b)
    t(
        d + " upload_file BytesIO",
        lambda: api.upload_file(path_or_fileobj=io.BytesIO(c), path_in_repo="a", repo_id="a/b"),
        b,
    )
    t(
        d + " module upload_file",
        lambda: h.upload_file(path_or_fileobj=c, path_in_repo="a", repo_id="a/b", token="x"),
        b,
    )
    t(d + " upload_folder", lambda: api.upload_folder(folder_path=d, repo_id="a/b"), b)
    t(d + " module upload_folder", lambda: h.upload_folder(folder_path=d, repo_id="a/b", token="x"), b)
    t(
        d + " create_commit generator",
        lambda: api.create_commit("a/b", (o for o in [Op("a", c)]), commit_message="m"),
        b,
    )
    t(d + " preupload_lfs", lambda: api.preupload_lfs_files("a/b", [Op("a", c)]), b)
    t(d + " future", lambda: api.upload_folder(folder_path=d, repo_id="a/b", run_as_future=True).result(), b)
    if hasattr(api, "batch_bucket_files"):
        t(d + " bucket", lambda: api.batch_bucket_files("a/b", add=[(p, "x")]), b)
        t(
            d + " sync_bucket", lambda: api.sync_bucket(d, "hf://buckets/a/b"), False if not b else None
        ) if not b else None
if hasattr(api, "upload_large_folder"):
    t("dirty upload_large_folder", lambda: api.upload_large_folder("a/b", "dirty", repo_type="model"), True)
t(
    "dirty message",
    lambda: api.upload_file(
        path_or_fileobj=b"x", path_in_repo="a", repo_id="a/b", commit_message="from Q:\\projects\\x"
    ),
    True,
)
t("ignored dirty file", lambda: api.upload_folder(folder_path="dirty", repo_id="a/b", ignore_patterns="*.json"), False)


class Gone(io.BytesIO):
    """A file on a drive that goes away: its size is known, its content is not."""

    armed = False

    def seek(self, to, whence=0):
        self.armed = self.armed or whence == 2
        return super().seek(to, whence)

    def read(self, *a):
        if self.armed:
            raise OSError(5, "the drive is gone")
        return super().read(*a)


ended = threading.Event()


def gone():
    try:
        api.upload_file(path_or_fileobj=Gone(b"hello" * 100), path_in_repo="a", repo_id="a/b")
    except Exception:
        ended.set()


reqs.clear()
threading.Thread(target=gone, daemon=True).start()
ok = ended.wait(20)
bad += not ok
print("ok  " if ok else "FAIL", "a file that cannot be read ends with an error, not in waiting")
os.environ["HF_GUARD_SKIP"] = "1"
t("skip", lambda: api.upload_folder(folder_path="dirty", repo_id="a/b"), False)
print("FAILURES", bad)
sys.exit(bool(bad))
