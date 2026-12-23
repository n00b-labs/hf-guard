"""The command `hf upload` against a local server. Needs PYTHONPATH=<guard>/site."""

import http.server, json, os, shutil, subprocess, sys, tempfile, threading

T = tempfile.mkdtemp()
os.chdir(T)
os.mkdir("dirty")
os.mkdir("clean")
open("dirty/config.json", "w").write(json.dumps({"_name_or_path": "C:\\Users\\someone1\\m"}))
open("clean/a.txt", "w").write("hello")
reqs = []


class H(http.server.BaseHTTPRequestHandler):
    def do(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        reqs.append(self.command + " " + self.path)
        ok = "repos/create" in self.path
        b = json.dumps({"url": base + "/a/b", "name": "a/b", "id": "1"}).encode() if ok else b""
        self.send_response(200 if ok else 403)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = do_PUT = do_HEAD = do

    def log_message(self, *a):
        pass


s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
base = "http://127.0.0.1:%d" % s.server_port
threading.Thread(target=s.serve_forever, daemon=True).start()
env = dict(os.environ, HF_ENDPOINT=base, HF_TOKEN="x", PYTHONIOENCODING="utf-8")
hf = shutil.which("hf")
bad = 0
for d in ("dirty", "clean"):
    reqs.clear()
    r = subprocess.run(
        [hf, "upload", "a/b", d, "."],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=50,
    )
    refused = "would publish" in r.stdout + r.stderr
    sent = any("preupload" in x for x in reqs)
    ok = refused != sent and refused == (d == "dirty")
    bad += not ok
    print("ok  " if ok else "FAIL", "hf upload", d, reqs, "" if ok else r.stdout + r.stderr)
print("FAILURES", bad)
sys.exit(bool(bad))
