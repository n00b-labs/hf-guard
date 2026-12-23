//! hf-guard doctor: is everything in place, and does an upload with something private really get refused?
//!
//! The tries use an invented path and stay on this machine: uploads go to a closed local port, pushes to a temporary
//! folder. The answer names no entry of the user's lists and not the home folder.
//!
//! Every problem comes with the next step. With --fix the ones in hf-guard's own things are repaired first.
use crate::install::{
    self, EXE, FILES, UPDATE_GIT, call, for_new_programs, git_is_old, hook_command, in_path, path_variable, variable,
};
use crate::rules::{self, Rules, rx};
use regex::Regex;
use std::ffi::OsString;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const REPORT: &str = "please report it: https://github.com/n00b-labs/hf-guard/issues";

#[derive(Default)]
struct Report {
    problems: usize,
    /// Some of them are in what hf-guard owns: --fix repairs these.
    ours: bool,
    /// Before a repair only problems are shown.
    before: bool,
    /// After a repair the advice to repair helps nobody.
    after: bool,
    /// Without readable lists every upload is refused, which is no other problem.
    no_lists: bool,
}

impl Report {
    fn say(&self, mark: &str, text: &str) {
        let home = rules::user_home().to_string_lossy().into_owned();
        let mut text = text.to_string();
        if home.len() > 3 {
            // Windows takes the name in any case and with either slash.
            let any = regex::escape(&home).replace(r"\\", r"[\\/]");
            let any = format!(r"{}{any}\b", if cfg!(windows) { "(?i)" } else { "" });
            text = Regex::new(&any).unwrap().replace_all(&text, "~").into_owned();
        }
        println!("{mark:<4}{}", text.trim_end().replace('\n', "\n      "));
    }
    fn ok(&self, text: &str) {
        if !self.before {
            self.say("ok", text);
        }
    }
    fn note(&self, text: &str) {
        if !self.before {
            self.say("--", text);
        }
    }
    /// What is wrong, and what the user does about it.
    fn bad(&mut self, text: &str, step: &str) {
        self.problems += 1;
        self.say("!!", &format!("{text}\n{step}"));
    }
    /// The same for what --fix repairs.
    fn ours(&mut self, text: &str) {
        self.ours = true;
        if self.before {
            self.bad(text, "");
        } else if self.after {
            self.bad(text, &format!("the repair did not help; {REPORT}"));
        } else {
            self.bad(text, &format!("run: {}", me("doctor --fix")));
        }
    }
}

/// The program that runs now: the installed one may be missing.
fn me(what: &str) -> String {
    let exe = std::env::current_exe().unwrap_or_else(|_| rules::home().join(EXE));
    let path = std::env::var("PATH").unwrap_or_default();
    // The first one on PATH is what the shell would run.
    let first = std::env::split_paths(&path).map(|x| x.join(EXE)).find(|x| x.is_file());
    let short = first.is_some_and(|x| x.canonicalize().ok() == exe.canonicalize().ok());
    if short { format!("hf-guard {what}") } else { call(&exe, what, true) }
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

pub fn doctor(fix: bool) -> Result<bool, String> {
    let home = std::path::absolute(rules::home()).map_err(|e| e.to_string())?;
    let exe = home.join(EXE);
    println!("hf-guard {} on {}\n", env!("CARGO_PKG_VERSION"), std::env::consts::OS);
    let mut r = Report { before: fix, ..Report::default() };
    // An old download must not judge a newer install, nor put itself in its place.
    if let Ok((true, out, _)) = run(Command::new(&exe).arg("--version"), "", 20)
        && install::numbers(&out) > install::numbers(env!("CARGO_PKG_VERSION"))
    {
        let step = format!("ask that one: {}", call(&exe, if fix { "doctor --fix" } else { "doctor" }, true));
        r.bad(&format!("this is an old copy, installed is {}", out.trim()), &step);
        return Ok(false);
    }
    check(&mut r, &home);
    let mut failed = vec![];
    if fix && r.ours {
        println!("\nRepairing.");
        failed = install::repair(&home);
        println!("Checking again.\n");
        r = Report { after: failed.is_empty(), ..Report::default() };
        for e in &failed {
            r.bad(
                &format!("the repair failed: {e}"),
                "solve what it says, or close the program that holds the file, then try again",
            );
        }
        check(&mut r, &home);
    } else if fix {
        println!("{}Nothing to repair.", if r.problems > 0 { "\n" } else { "" });
    }
    let count = match r.problems {
        0 => "All is well.".into(),
        1 => "1 problem.".into(),
        n => format!("{n} problems."),
    };
    let again = if !failed.is_empty() { "doctor --fix" } else { "doctor" };
    let again = if r.problems > 0 { format!(" Then check again: {}", me(again)) } else { String::new() };
    println!("\n{count}{again}");
    Ok(r.problems == 0)
}

fn check(r: &mut Report, home: &Path) {
    let (exe, site) = (home.join(EXE), home.join("site"));
    program(r, &exe, &site);
    lists(r, home);
    git(r, &exe);
    command(r, home);
    python(r, home);
    if std::env::var("HF_GUARD_SKIP").is_ok_and(|x| x == "1") {
        let step = if cfg!(windows) {
            "remove it: Remove-Item Env:HF_GUARD_SKIP in PowerShell, set HF_GUARD_SKIP= in cmd, unset HF_GUARD_SKIP in \
             Git Bash\nif a new terminal has it again, delete it from the user variables of Windows"
        } else {
            "run: unset HF_GUARD_SKIP\nif a new terminal has it again, remove it from your shell profile"
        };
        r.bad("HF_GUARD_SKIP=1 is set here: nothing is checked", step);
    }
}

fn program(r: &mut Report, exe: &Path, site: &Path) {
    if !exe.is_file() {
        r.ours(&format!("the program is not in its place: {}", exe.display()));
    } else {
        let mine = format!("hf-guard {}", env!("CARGO_PKG_VERSION"));
        match run(Command::new(exe).arg("--version"), "", 20) {
            Ok((true, out, _)) if out.trim() == mine => r.ok(&format!("program: {}", exe.display())),
            Ok((true, out, _)) => r.ours(&format!("installed is {}, this one is {mine}", out.trim())),
            Ok((_, _, err)) => r.ours(&format!("the installed program does not run: {}", last_line(&err))),
            Err(e) => r.ours(&format!(
                "the installed program does not run: {e}\nif an antivirus blocks it, allow it there first"
            )),
        }
    }
    let changed =
        |(name, text): &&(&str, &str)| std::fs::read(site.join(name)).ok().as_deref() != Some(text.as_bytes());
    match FILES.iter().find(changed) {
        Some((name, _)) => r.ours(&format!("missing or changed: {}", site.join(name).display())),
        None => r.ok("files for Python"),
    }
}

fn lists(r: &mut Report, home: &Path) {
    let rules = match Rules::load() {
        Ok(x) => x,
        Err(e) => {
            r.no_lists = true;
            return r.bad(
                &format!("your lists cannot be read, so every upload is refused: {e}"),
                &format!("make allow.txt and deny.txt in {} plain files that you may read", home.display()),
            );
        }
    };
    // Such an entry lets every path through.
    let wide = rx!(Regex, r"(?i)^(?:[a-z]:)?[\\/]*(?:(?:home|users|mnt|volumes)[\\/]*)?$");
    if rules.allow.iter().any(|x| wide.is_match(x)) {
        r.bad(
            "allow.txt has an entry as wide as a whole drive or all home folders",
            &format!("open {} and name only the folder that may be public", home.join("allow.txt").display()),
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
    let old = git_is_old(&version);
    if old {
        let text = format!("{} does not run hooks from its config: pushes are not checked", version.trim());
        r.bad(&text, UPDATE_GIT);
    }
    let get = |key: &str| {
        run(Command::new("git").args(["config", "--global", "--get", key]), "", 20).map_or(String::new(), |x| x.1)
    };
    let command = get("hook.hf-guard.command");
    if command.trim().is_empty() || get("hook.hf-guard.event").trim() != "pre-push" {
        return r.ours("the hook is not in git's global config: pushes are not checked");
    }
    if command.trim() != hook_command(exe) {
        return r.ours("git's hook was changed, or it is that of another copy of hf-guard");
    }
    let enabled =
        run(Command::new("git").args(["config", "--global", "--type=bool", "--get", "hook.hf-guard.enabled"]), "", 20);
    if enabled.is_ok_and(|x| x.1.trim() == "false") {
        return r.ours("git's hook is switched off: pushes are not checked");
    }
    if old || r.no_lists {
        return;
    }
    match try_push() {
        Ok(None) => r.ok(&format!("git push: a private path was refused, a clean push passed ({})", version.trim())),
        Ok(Some(text)) if text.ends_with("too common") => {
            r.bad(&text, "open deny.txt and make the shortest entries longer")
        }
        Ok(Some(text)) => r.bad(
            &text,
            "hf-guard's own settings are right; look for others that change hooks:\n\
             git config --show-origin --get-regexp hook",
        ),
        Err(e) => r.bad(
            &format!("the push could not be tried: {e}"),
            &format!("hf-guard's own settings are right; solve what git says here, or {REPORT}"),
        ),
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
    if err.contains(": denied word: ") {
        return Ok(Some("a push without anything private was refused: an entry in deny.txt is too common".into()));
    }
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
            if folder.is_absolute() && path.is_file() && !out.contains(&path) {
                out.push(path);
            }
        }
    }
    out.truncate(8);
    out
}

/// Is `hf-guard` alone a command?
fn command(r: &mut Report, home: &Path) {
    let folder = home.to_string_lossy();
    match for_new_programs(&path_variable()) {
        Some(x) if in_path(&x, &folder) => r.ok("PATH has the folder of hf-guard"),
        Some(_) => r.ours("PATH does not have the folder of hf-guard: the command `hf-guard` is not found"),
        None if in_path(&std::env::var("PATH").unwrap_or_default(), &folder) => r.ok("PATH has the folder of hf-guard"),
        None => r.note("PATH does not have the folder of hf-guard: the command `hf-guard` is not found"),
    }
}

fn python(r: &mut Report, home: &Path) {
    let site = &home.join("site");
    let name = variable();
    let flat = |x: &Path| x.to_string_lossy().replace('\\', "/").trim_end_matches('/').to_lowercase();
    // Python runs only the first sitecustomize.py it finds. Ours runs the next one too.
    let wrong = |value: OsString| {
        for folder in std::env::split_paths(&value).filter(|x| !x.as_os_str().is_empty()) {
            if flat(&folder) == flat(site) {
                return None;
            }
            if folder.join("sitecustomize.py").is_file() {
                return Some(format!(
                    "names {} first, and its sitecustomize.py hides that of hf-guard",
                    folder.display()
                ));
            }
        }
        Some(format!("does not name {}", site.display()))
    };
    let here = wrong(std::env::var_os(&name).unwrap_or_default());
    match (for_new_programs(&name).map(|x| wrong(x.into())), here) {
        (Some(Some(text)), _) | (None, Some(text)) if cfg!(windows) => {
            r.ours(&format!("the user variable {name} {text}: uploads from Python are not checked"));
        }
        (Some(None), Some(_)) => r.bad(
            "this terminal was opened before the install or repair: uploads from Python in it are not checked",
            "close it, or the whole editor it belongs to, and open it again",
        ),
        #[cfg(not(windows))]
        (None, Some(text)) => {
            let (line, file) = install::profile_line(home);
            r.bad(
                &format!("{name} {text}: uploads from Python are not checked"),
                &format!("add this line at the end of {file}, unless it is there, and open a new terminal:\n{line}"),
            );
        }
        _ => r.ok(&format!("{name} is set")),
    }
    // Python runs files of the folder it is started in: this one is empty, the user's may hold anything.
    let empty = tempfile::tempdir().ok();
    let try_one = |path: PathBuf| {
        let Some(empty) = &empty else {
            return (path, Err("no temporary folder can be made".into()));
        };
        let mut c = Command::new(&path);
        c.current_dir(empty.path())
            .args(["-c", TRY_PYTHON])
            .env(&name, site)
            .env("PYTHONPATH", site)
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONDONTWRITEBYTECODE", "1")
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
                "if a ._pth file lies beside it, rename that file; else upload with another Python",
            );
        } else if x["hub"].is_null() {
            r.ok(&format!("{label}, huggingface_hub is not installed in it"));
        } else if get("error") == "HfGuardError" && get("text").contains("would publish") {
            r.ok(&format!("{label}, huggingface_hub {}: a private path was refused", get("hub")));
        } else if r.no_lists {
            r.note(&format!("{label}: not tried without your lists"));
        } else if get("error") == "HfGuardError" {
            r.ours(&format!("{label}, huggingface_hub {}: every upload is refused\n{}", get("hub"), get("text")));
        } else if get("hub") == "broken" {
            r.bad(
                &format!("{label}\nits huggingface_hub cannot be imported: {}", last_line(&get("text"))),
                "install huggingface_hub again in this Python",
            );
        } else {
            let text = format!(
                "{label}, huggingface_hub {}: the private path was NOT refused ({}: {})",
                get("hub"),
                get("error"),
                last_line(&get("text"))
            );
            // With other files in place of ours that is no wonder.
            if r.ours { r.ours(&text) } else { r.bad(&text, REPORT) }
        }
    }
    if seen.is_empty() {
        r.note("no Python was found on PATH");
    }
}
