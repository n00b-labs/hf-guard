//! hf-guard doctor: is everything in place, and does an upload with something private really get refused?
//!
//! The tries use an invented path and stay on this machine: uploads go to a closed local port, pushes to a temporary
//! folder. The answer names no entry of the user's lists, so it can be pasted into a bug report.
use crate::install::{EXE, FILES, on_path_of_new_programs, variable};
use crate::rules::{self, Rules, rx};
use regex::Regex;
use std::ffi::OsString;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const REINSTALL: &str = "run: hf-guard install";

#[derive(Default)]
struct Report {
    problems: usize,
}

impl Report {
    fn say(&self, mark: &str, text: &str) {
        let home = rules::user_home().to_string_lossy().into_owned();
        let text =
            if home.len() > 3 { text.replace(&home, "~").replace(&home.replace('\\', "/"), "~") } else { text.into() };
        println!("{mark:<4}{}", text.trim_end().replace('\n', "\n      "));
    }
    fn ok(&self, text: &str) {
        self.say("ok", text);
    }
    fn note(&self, text: &str) {
        self.say("--", text);
    }
    fn bad(&mut self, text: &str, fix: &str) {
        self.problems += 1;
        self.say("!!", &format!("{text}\n{fix}"));
    }
}

/// (it went well, stdout, stderr). A program that hangs is stopped.
fn run(command: &mut Command, input: &str, seconds: u64) -> Result<(bool, String, String), String> {
    let name = command.get_program().to_string_lossy().into_owned();
    let fail = |e: std::io::Error| format!("{name}: {e}");
    let mut p = command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(fail)?;
    let _ = p.stdin.take().unwrap().write_all(input.as_bytes());
    fn all(mut from: impl Read + Send + 'static) -> std::sync::mpsc::Receiver<String> {
        let (to, out) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut data = vec![];
            let _ = from.read_to_end(&mut data);
            let _ = to.send(String::from_utf8_lossy(&data).into_owned());
        });
        out
    }
    let (out, err) = (all(p.stdout.take().unwrap()), all(p.stderr.take().unwrap()));
    let start = Instant::now();
    let status = loop {
        if let Some(x) = p.try_wait().map_err(fail)? {
            break x;
        }
        if start.elapsed() > Duration::from_secs(seconds) {
            let _ = p.kill();
            let _ = p.wait();
            return Err(format!("{name}: no answer in {seconds} seconds"));
        }
        std::thread::sleep(Duration::from_millis(10));
    };
    // A grandchild may keep a pipe open after the end.
    let get = |x: std::sync::mpsc::Receiver<String>| x.recv_timeout(Duration::from_secs(5)).unwrap_or_default();
    Ok((status.success(), get(out), get(err)))
}

fn last_line(text: &str) -> &str {
    text.lines().rev().find(|x| !x.trim().is_empty()).unwrap_or("it said nothing").trim()
}

/// A path that belongs to nobody. Written in parts, because this file may not hold one either.
fn sample() -> String {
    ["", "home", "hf-guard-doctor", "runs"].join("/")
}

pub fn doctor() -> Result<bool, String> {
    let mut r = Report::default();
    let home = std::path::absolute(rules::home()).map_err(|e| e.to_string())?;
    let site = home.join("site");
    println!("hf-guard {} on {}\n", env!("CARGO_PKG_VERSION"), std::env::consts::OS);
    program(&mut r, &home.join(EXE), &site);
    lists(&mut r);
    git(&mut r, &home.join(EXE));
    python(&mut r, &site);
    if std::env::var("HF_GUARD_SKIP").is_ok_and(|x| x == "1") {
        r.bad(
            "HF_GUARD_SKIP=1 is set here: nothing is checked",
            "remove it from this terminal, your shell profile or the user variables",
        );
    }
    println!(
        "\n{}",
        match r.problems {
            0 => "All is well.".into(),
            1 => "1 problem.".into(),
            n => format!("{n} problems."),
        }
    );
    Ok(r.problems == 0)
}

fn program(r: &mut Report, exe: &Path, site: &Path) {
    if !exe.is_file() {
        r.bad(&format!("the program is not in its place: {}", exe.display()), REINSTALL);
    } else {
        let mine = format!("hf-guard {}", env!("CARGO_PKG_VERSION"));
        match run(Command::new(exe).arg("--version"), "", 20) {
            Ok((true, out, _)) if out.trim() == mine => r.ok(&format!("program: {}", exe.display())),
            Ok((true, out, _)) => r.bad(&format!("installed is {}, this one is {mine}", out.trim()), REINSTALL),
            Ok((_, _, err)) => r.bad(&format!("the installed program does not run: {}", last_line(&err)), REINSTALL),
            Err(e) => r.bad(
                &format!("the installed program does not run: {e}"),
                "an antivirus may block it; allow it, or run: hf-guard install",
            ),
        }
    }
    let changed =
        |(name, text): &&(&str, &str)| std::fs::read(site.join(name)).ok().as_deref() != Some(text.as_bytes());
    match FILES.iter().find(changed) {
        Some((name, _)) => r.bad(&format!("missing or changed: {}", site.join(name).display()), REINSTALL),
        None => r.ok("files for Python"),
    }
}

fn lists(r: &mut Report) {
    let rules = match Rules::load() {
        Ok(x) => x,
        Err(e) => {
            let text = format!("your lists cannot be read: {e}");
            return r.bad(&text, "until then every upload is refused; look at allow.txt and deny.txt in ~/.hf-guard");
        }
    };
    // Such an entry lets every path through.
    let wide = rx!(Regex, r"(?i)^(?:[a-z]:)?[\\/]*(?:(?:home|users|mnt|volumes)[\\/]*)?$");
    if rules.allow.iter().any(|x| wide.is_match(x)) {
        r.bad(
            "allow.txt has an entry as wide as a whole drive or all home folders",
            "name the one folder that may be public",
        );
    }
    let deny = rules.deny.iter().filter(|x| x.what == "denied word").count();
    r.ok(&format!("lists: {} in allow.txt, {deny} in deny.txt", rules.allow.len()));
    if deny == 0 {
        r.note("deny.txt is empty: put your name, e-mail and phone number there to have them caught too");
    }
}

fn git(r: &mut Report, exe: &Path) {
    let Ok((true, version, _)) = run(Command::new("git").arg("--version"), "", 20) else {
        return r.note("git is not installed: only uploads from Python are checked");
    };
    let v: Vec<u32> = rx!(Regex, r"\d+").find_iter(&version).take(2).filter_map(|x| x.as_str().parse().ok()).collect();
    if v < vec![2, 54] {
        return r.bad(
            &format!("{} does not run hooks from its config: pushes are not checked", version.trim()),
            "update git to 2.54 or newer",
        );
    }
    let get = |key: &str| {
        run(Command::new("git").args(["config", "--global", "--get", key]), "", 20).map_or(String::new(), |x| x.1)
    };
    let command = get("hook.hf-guard.command");
    if command.trim().is_empty() || get("hook.hf-guard.event").trim() != "pre-push" {
        return r.bad("the hook is not in git's global config: pushes are not checked", REINSTALL);
    }
    if !command.contains(&exe.to_string_lossy().replace('\\', "/").replace('\'', "'\\''")) {
        return r.bad("git's hook names another copy of hf-guard", REINSTALL);
    }
    match try_push() {
        Ok(None) => r.ok(&format!("git push: a private path was refused, a clean push passed ({})", version.trim())),
        Ok(Some(text)) => r.bad(&text, "look for hook.hf-guard.enabled in `git config --show-origin --get-regexp hook`, then run: hf-guard install"),
        Err(e) => r.bad(&format!("the push could not be tried: {e}"), "the settings look right; try it by hand"),
    }
}

/// Pushes for real, but to a folder: git is told that the address of the Hub is there, and may use no network.
/// Returns what is wrong.
fn try_push() -> Result<Option<String>, String> {
    let top = tempfile::tempdir().map_err(|e| e.to_string())?;
    let hub = top.path().join("hub.git").to_string_lossy().replace('\\', "/");
    let url = "https://huggingface.co/hf-guard/doctor";
    let git = |args: &[&str], input: &str| {
        let mut c = Command::new("git");
        c.current_dir(top.path())
            .args(["-c", &format!("url.{hub}.insteadOf={url}"), "-c", &format!("url.{hub}.pushInsteadOf={url}")])
            .args(args);
        for x in ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "HF_GUARD_SKIP"] {
            c.env_remove(x);
        }
        for who in ["AUTHOR", "COMMITTER"] {
            c.env(format!("GIT_{who}_NAME"), "doctor")
                .env(format!("GIT_{who}_EMAIL"), "doctor@users.noreply.huggingface.co");
        }
        c.env("GIT_ALLOW_PROTOCOL", "file").env("GIT_TERMINAL_PROMPT", "0");
        run(&mut c, input, 60)
    };
    let must = |args: &[&str], input: &str| match git(args, input)? {
        (true, out, _) => Ok(out.trim().to_string()),
        (_, _, err) => Err(format!("git {}: {}", args[0], last_line(&err))),
    };
    must(&["init", "-q", "--bare", &hub], "")?;
    must(&["init", "-q", "."], "")?;
    // Made without `git commit`, so no hook or signing of the user takes part.
    let commit = |text: &str| -> Result<String, String> {
        let blob = must(&["hash-object", "-w", "--stdin"], text)?;
        let tree = must(&["mktree"], &format!("100644 blob {blob}\tconfig.txt\n"))?;
        must(&["commit-tree", &tree, "-m", "test"], "")
    };
    let push = |id: String| git(&["push", url, &format!("{id}:refs/heads/main")], "");
    let (went, _, err) = push(commit(&sample())?)?;
    if went {
        return Ok(Some("a push with a private path was NOT refused".into()));
    }
    if !err.contains("hf-guard: this push") {
        return Err(last_line(&err).into());
    }
    let (went, _, err) = push(commit("hello")?)?;
    Ok((!went).then(|| format!("a push without anything private was refused:\n{}", err.trim())))
}

const TRY_PYTHON: &str = r#"
import json, os, sys
out = {"exe": sys.executable, "version": "%d.%d" % sys.version_info[:2], "old": sys.version_info < (3, 8)}
out["file"] = getattr(sys.modules.get("sitecustomize"), "__file__", None)
try:
    import huggingface_hub
    out["hub"] = str(huggingface_hub.__version__)
except ImportError as e:
    out["hub"] = None if getattr(e, "name", "") == "huggingface_hub" else "broken"
if out["hub"]:
    try:
        from huggingface_hub import CommitOperationAdd, HfApi
        add = CommitOperationAdd("config.txt", os.environ["HF_GUARD_SAMPLE"].encode())
        HfApi(endpoint="http://127.0.0.1:9", token="x").create_commit("a/b", [add], commit_message="test")
        out["error"], out["text"] = "", ""
    except BaseException as e:
        out["error"], out["text"] = type(e).__name__, str(e)
print("\n" + json.dumps(out))
"#;

/// Every Python on PATH.
fn pythons() -> Vec<PathBuf> {
    let end = std::env::consts::EXE_SUFFIX;
    let mut out: Vec<PathBuf> = vec![];
    for folder in std::env::split_paths(&std::env::var_os("PATH").unwrap_or_default()) {
        let names: &[&str] = if cfg!(windows) { &["python", "py"] } else { &["python3", "python"] };
        for name in names {
            let path = folder.join(format!("{name}{end}"));
            if path.is_file() && !out.contains(&path) {
                out.push(path);
            }
        }
    }
    out.truncate(8);
    out
}

fn python(r: &mut Report, site: &Path) {
    let name = variable();
    let flat = |x: &Path| x.to_string_lossy().replace('\\', "/").trim_end_matches('/').to_lowercase();
    let has = |value: &OsString| std::env::split_paths(value).any(|x| flat(&x) == flat(site));
    let here = std::env::var_os(&name).is_some_and(|x| has(&x));
    match on_path_of_new_programs() {
        Some(value) if !has(&value.clone().into()) => r.bad(
            &format!("the user variable {name} does not name {}: uploads from Python are not checked", site.display()),
            REINSTALL,
        ),
        Some(_) if !here => r.bad(
            "this terminal was opened before the install: uploads from Python in it are not checked",
            "close it, or the whole editor it belongs to, and open it again",
        ),
        None if !here => r.bad(
            &format!("{name} does not name {}: uploads from Python are not checked", site.display()),
            "run `hf-guard install`, add the line it prints to your shell profile and open a new terminal",
        ),
        _ => r.ok(&format!("{name} is set")),
    }
    let try_one = |path: PathBuf| {
        let mut c = Command::new(&path);
        c.args(["-c", TRY_PYTHON])
            .env(&name, site)
            .env("PYTHONPATH", site)
            .env("PYTHONIOENCODING", "utf-8")
            .env("HF_GUARD_SAMPLE", sample());
        // Should the guard fail, this must still reach nobody.
        c.env("HF_HUB_OFFLINE", "1").env("NO_PROXY", "*").env("no_proxy", "*").env_remove("HF_GUARD_SKIP");
        let answer = run(&mut c, "", 90);
        (path, answer)
    };
    let all: Vec<_> = std::thread::scope(|s| {
        let running: Vec<_> = pythons().into_iter().map(|p| s.spawn(|| try_one(p))).collect();
        running.into_iter().map(|x| x.join().unwrap()).collect()
    });
    let mut seen: Vec<String> = vec![];
    for (path, answer) in all {
        let (out, err) = match answer {
            Ok((_, out, err)) => (out, err),
            Err(e) => {
                r.note(&format!("a Python that does not start: {e}"));
                continue;
            }
        };
        let Ok(x) = serde_json::from_str::<serde_json::Value>(last_line(&out)) else {
            // A link of the Microsoft Store that only opens the shop is no Python.
            if !path.to_string_lossy().contains("WindowsApps") {
                r.note(&format!("a Python that does not work: {}: {}", path.display(), last_line(&err)));
            }
            continue;
        };
        let get = |k: &str| x[k].as_str().unwrap_or("").to_string();
        let exe = get("exe");
        if seen.iter().any(|x| flat(Path::new(x)) == flat(Path::new(&exe))) {
            continue;
        }
        let label = format!("Python {}: {exe}", get("version"));
        seen.push(exe);
        if x["old"] == true {
            r.note(&format!("{label}\nolder than 3.8: not supported"));
        } else if flat(Path::new(&get("file"))) != flat(&site.join("sitecustomize.py")) {
            let other = if x["file"].is_null() {
                "it ignores PYTHONPATH".into()
            } else {
                format!("it loads {} instead", get("file"))
            };
            r.bad(
                &format!("{label}\nuploads from it are not checked: {other}"),
                "it may be an embedded Python with a ._pth file; use another one for uploads",
            );
        } else if x["hub"].is_null() {
            r.ok(&format!("{label}, huggingface_hub is not installed in it"));
        } else if get("error") == "HfGuardError" && get("text").contains("would publish") {
            r.ok(&format!("{label}, huggingface_hub {}: a private path was refused", get("hub")));
        } else if get("error") == "HfGuardError" {
            r.bad(
                &format!("{label}, huggingface_hub {}: every upload is refused\n{}", get("hub"), get("text")),
                REINSTALL,
            );
        } else {
            let text = format!(
                "{label}, huggingface_hub {}: the private path was NOT refused ({}: {})",
                get("hub"),
                get("error"),
                last_line(&get("text"))
            );
            r.bad(&text, "please report it: https://github.com/m-bo-one/hf-guard/issues");
        }
    }
    if seen.is_empty() {
        r.note("no Python was found on PATH");
    }
}
