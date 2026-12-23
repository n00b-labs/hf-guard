//! Turns hf-guard on and off for this user.
use crate::rules::{self, rx};
use regex::Regex;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

type Result<T> = std::result::Result<T, String>;
pub const FILES: [(&str, &str); 2] = [
    ("sitecustomize.py", include_str!("../site/sitecustomize.py")),
    ("hf_guard.py", include_str!("../site/hf_guard.py")),
];
pub const EXE: &str = if cfg!(windows) { "hf-guard.exe" } else { "hf-guard" };

pub fn variable() -> String {
    std::env::var("HF_GUARD_TEST_VARIABLE").unwrap_or_else(|_| "PYTHONPATH".into())
}

/// All numbers in a text, to compare versions.
pub fn numbers(text: &str) -> Vec<u32> {
    Regex::new(r"\d+").unwrap().find_iter(text).filter_map(|x| x.as_str().parse().ok()).collect()
}

/// Older ones do not run hooks from the config.
pub fn git_is_old(version: &str) -> bool {
    numbers(version) < vec![2, 54]
}

pub const UPDATE_GIT: &str = if cfg!(windows) {
    "update git to 2.54 or newer: winget upgrade --id Git.Git -e"
} else if cfg!(target_os = "macos") {
    "update git to 2.54 or newer: brew install git"
} else {
    "update git to 2.54 or newer, on Ubuntu:\n\
     sudo add-apt-repository ppa:git-core/ppa && sudo apt update && sudo apt install git"
};

/// A command to paste into any shell. With `hide` it does not show the name of the home folder.
///
/// On Windows a path with forward slashes runs in PowerShell, cmd and Git Bash. A quoted one does not run in PowerShell,
/// and `~` not in cmd, so then PowerShell is called by its name: that works in all three.
pub fn call(exe: &Path, what: &str, hide: bool) -> String {
    let short = exe.strip_prefix(rules::user_home()).ok().filter(|_| hide);
    let path = short.unwrap_or(exe).to_string_lossy().into_owned();
    let path = if cfg!(windows) { path.replace('\\', "/") } else { path };
    let safe = path.chars().all(|c| c.is_alphanumeric() || "/:._-~".contains(c));
    let start = if short.is_some() { "~/" } else { "" };
    if cfg!(windows) {
        // Only cmd sets PROMPT.
        if !safe || (short.is_some() && std::env::var_os("PROMPT").is_some()) {
            return format!("powershell -NoProfile \"& '{start}{}' {what}\"", path.replace('\'', "''"));
        }
    } else if !safe {
        return format!("{start}'{}' {what}", path.replace('\'', "'\\''"));
    }
    format!("{start}{path} {what}")
}

/// The line for the shell profile, and the usual file for it.
#[cfg(not(windows))]
pub fn profile_line(home: &Path) -> (String, &'static str) {
    let folder = match home.strip_prefix(rules::user_home()) {
        Ok(x) => format!("$HOME/{}", x.display()),
        Err(_) => home.display().to_string(),
    };
    let shell = std::env::var("SHELL").unwrap_or_default();
    let file = match shell.rsplit('/').next() {
        Some("zsh") => "~/.zshrc",
        Some("bash") if cfg!(target_os = "macos") => "~/.bash_profile",
        Some("bash") => "~/.bashrc",
        _ => "your shell profile",
    };
    (format!("export PATH=\"$PATH:{folder}\" {}=\"{folder}/site${{PYTHONPATH:+:$PYTHONPATH}}\"", variable()), file)
}

/// This one, or one that was moved or deleted since.
fn is_guard(folder: &str, site: &str) -> bool {
    let flat = |x: &str| x.replace('\\', "/").trim_end_matches('/').to_string();
    let same = if cfg!(windows) {
        flat(folder).to_lowercase() == flat(site).to_lowercase()
    } else {
        flat(folder) == flat(site)
    };
    same || Regex::new(r"(?i)(?:^|/)\.?hf-guard(?:-main|-master)?/site$").unwrap().is_match(&flat(folder))
}

fn new_value(old: &str, site: &str, uninstall: bool) -> String {
    let sep = if cfg!(windows) { ';' } else { ':' };
    let kept = old.split(sep).filter(|p| !p.is_empty() && !is_guard(p, site));
    let first = if uninstall { None } else { Some(site) };
    first.into_iter().chain(kept).collect::<Vec<_>>().join(&sep.to_string())
}

/// PATH of the user, so that `hf-guard` alone is a command.
pub fn path_variable() -> String {
    std::env::var("HF_GUARD_TEST_VARIABLE").map_or("Path".into(), |x| x + "_PATH")
}

/// The folder at the end of PATH, or no longer in it. All else stays as it is.
#[cfg(windows)]
fn new_path(old: &str, home: &str, uninstall: bool) -> String {
    let there = in_path(old, home);
    match uninstall {
        true if there => old.split(';').filter(|x| !in_path(x, home)).collect::<Vec<_>>().join(";"),
        false if !there && old.is_empty() => home.into(),
        false if !there => format!("{};{home}", old.trim_end_matches(';')),
        _ => old.into(),
    }
}

pub fn in_path(value: &str, home: &str) -> bool {
    let flat = |x: &str| x.replace('\\', "/").trim_end_matches('/').to_lowercase();
    std::env::split_paths(value).any(|x| flat(&x.to_string_lossy()) == flat(home))
}

/// A variable of the user as programs started from now on will see it; None where only the shell knows.
#[cfg(windows)]
pub fn for_new_programs(name: &str) -> Option<String> {
    use winreg::{RegKey, enums::HKEY_CURRENT_USER};
    let key = RegKey::predef(HKEY_CURRENT_USER).open_subkey("Environment").ok()?;
    Some(key.get_value(name).unwrap_or_default())
}
#[cfg(not(windows))]
pub fn for_new_programs(_: &str) -> Option<String> {
    None
}

/// Changes a variable of the user, or makes one of this kind. What cannot be read is not written either.
#[cfg(windows)]
fn change(name: &str, kind: winreg::enums::RegType, new: impl Fn(&str) -> String) -> Result<()> {
    use winreg::{RegKey, RegValue, enums::*};
    let fail = |e: std::io::Error| format!("the user variable {name}: {e}");
    let key =
        RegKey::predef(HKEY_CURRENT_USER).open_subkey_with_flags("Environment", KEY_READ | KEY_WRITE).map_err(fail)?;
    let (old, kind) = match key.get_raw_value(name) {
        Ok(v) => (key.get_value::<String, _>(name).map_err(fail)?, v.vtype),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => (String::new(), kind),
        Err(e) => return Err(fail(e)),
    };
    let value = new(&old);
    if value == old {
        return Ok(());
    }
    if value.is_empty() {
        return key.delete_value(name).map_err(fail);
    }
    let bytes: Vec<u8> = value.encode_utf16().chain([0]).flat_map(u16::to_le_bytes).collect();
    key.set_raw_value(name, &RegValue { bytes: bytes.into(), vtype: kind }).map_err(fail)
}

#[cfg(windows)]
fn set_variables(home: &Path, uninstall: bool) -> Result<()> {
    use winreg::{RegKey, enums::*};
    let site = home.join("site").to_string_lossy().into_owned();
    // A value of the user hides that of the whole machine, so a new one repeats it.
    let (machine, kind) = RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey(r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")
        .and_then(|x| Ok((x.get_value::<String, _>(variable())?, x.get_raw_value(variable())?.vtype)))
        .unwrap_or((String::new(), REG_SZ));
    change(&variable(), kind, |old| {
        let value = new_value(if old.is_empty() { &machine } else { old }, &site, uninstall);
        if uninstall && value == machine { String::new() } else { value }
    })?;
    // This one Windows joins to that of the machine by itself.
    change(&path_variable(), REG_SZ, |old| new_path(old, &home.to_string_lossy(), uninstall))?;
    // Tells the desktop, so that programs started from now on see the change.
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        HWND_BROADCAST, SMTO_ABORTIFHUNG, SendMessageTimeoutW, WM_SETTINGCHANGE,
    };
    let what: Vec<u16> = "Environment\0".encode_utf16().collect();
    unsafe {
        SendMessageTimeoutW(
            HWND_BROADCAST,
            WM_SETTINGCHANGE,
            0,
            what.as_ptr() as isize,
            SMTO_ABORTIFHUNG,
            5000,
            std::ptr::null_mut(),
        )
    };
    Ok(())
}

#[cfg(not(windows))]
fn set_variables(home: &Path, uninstall: bool) -> Result<()> {
    let (line, file) = profile_line(home);
    let _ = new_value;
    println!("{} {file}:\n  {line}\n", if uninstall { "Remove this line from" } else { "Add this line to" });
    Ok(())
}

fn git(args: &[&str]) -> Result<()> {
    let out = Command::new("git").args(args).output().map_err(|e| format!("git: {e}"))?;
    let why = String::from_utf8_lossy(&out.stderr);
    if out.status.success() { Ok(()) } else { Err(format!("git {}: {}", args[0], why.trim())) }
}

/// Git adds the arguments at the end. With the program gone or empty, pushes everywhere must still work.
pub fn hook_command(exe: &Path) -> String {
    let exe = exe.to_string_lossy().replace('\\', "/").replace('\'', "'\\''");
    format!(
        "test ! -s '{exe}' && echo 'hf-guard: its program is gone, nothing is checked. To remove the hook: \
         git config --global --remove-section hook.hf-guard' >&2 || '{exe}' pre-push"
    )
}

fn set_git_hook(exe: &Path, uninstall: bool) -> Result<()> {
    if uninstall {
        let _ = Command::new("git")
            .args(["config", "--global", "--remove-section", "hook.hf-guard"])
            .stderr(Stdio::null())
            .status();
        let left = Command::new("git").args(["config", "--global", "--get", "hook.hf-guard.command"]).output();
        if left.is_ok_and(|x| x.status.success()) {
            return Err("git's hook could not be removed: its global config may be locked. Try again.".into());
        }
        return Ok(());
    }
    // With an event but no command, git refuses to work at all: the command goes first.
    git(&["config", "--global", "--replace-all", "hook.hf-guard.command", &hook_command(exe)])?;
    git(&["config", "--global", "--replace-all", "hook.hf-guard.event", "pre-push"])?;
    // It may have been switched off. Where it was not, git has nothing to remove and says so with its exit code.
    let _ = Command::new("git").args(["config", "--global", "--unset-all", "hook.hf-guard.enabled"]).status();
    Ok(())
}

fn put_files(home: &Path) -> Result<()> {
    let (exe, site) = (home.join(EXE), home.join("site"));
    let fail = |e: std::io::Error| format!("{}: {e}", home.display());
    std::fs::create_dir_all(&site).map_err(fail)?;
    for (name, text) in FILES {
        std::fs::write(site.join(name), text).map_err(fail)?;
    }
    let me = std::env::current_exe().map_err(fail)?;
    if me.canonicalize().ok() != exe.canonicalize().ok() {
        // A program that runs cannot be overwritten, but it can be moved aside.
        // Older ones go as soon as nothing runs them.
        let olds: Vec<PathBuf> = (1..100).map(|k| home.join(format!("hf-guard.old{k}"))).collect();
        olds.iter().for_each(|x| drop(std::fs::remove_file(x)));
        let old = olds.into_iter().find(|x| !x.exists()).ok_or("too many old copies are still running")?;
        // The whole copy first, then two quick moves: a full disk or a crash leaves no half program.
        let new = home.join(format!("hf-guard.new{}", std::process::id()));
        let had = exe.exists();
        let moved = std::fs::copy(&me, &new).and_then(|_| {
            if had {
                std::fs::rename(&exe, &old)?;
            }
            std::fs::rename(&new, &exe).inspect_err(|_| drop(std::fs::rename(&old, &exe)))
        });
        if let Err(e) = moved {
            let _ = std::fs::remove_file(&new);
            return Err(fail(e));
        }
        let _ = std::fs::remove_file(&old);
    }
    rules::create_lists().map_err(fail)
}

/// Puts back all that is ours, for `doctor --fix`: each part, even if another one fails. Returns what went wrong.
pub fn repair(home: &Path) -> Vec<String> {
    let mut done = vec![put_files(home)];
    if Command::new("git").arg("--version").output().is_ok() {
        done.push(set_git_hook(&home.join(EXE), false));
    }
    // Elsewhere the variables are a line in the shell profile, and that file is the user's.
    if cfg!(windows) {
        done.push(set_variables(home, false));
    }
    done.into_iter().filter_map(|x| x.err()).collect()
}

/// All that is ours goes. A list stays only if the user wrote something into it.
fn remove_files(home: &Path) {
    let (exe, site) = (home.join(EXE), home.join("site"));
    if !exe.exists() && !site.join(FILES[1].0).exists() {
        return; // hf-guard is not in this folder
    }
    // Only our own files: others may have put theirs beside them.
    for (name, _) in FILES {
        let _ = std::fs::remove_file(site.join(name));
        let start = name.replace(".py", ".");
        for x in std::fs::read_dir(site.join("__pycache__")).into_iter().flatten().flatten() {
            if x.file_name().to_string_lossy().starts_with(&start) {
                let _ = std::fs::remove_file(x.path());
            }
        }
    }
    let _ = std::fs::remove_dir(site.join("__pycache__")); // a folder goes only if it is empty
    let _ = std::fs::remove_dir(&site);
    let _ = std::fs::remove_file(home.join("clean"));
    for x in std::fs::read_dir(home).into_iter().flatten().flatten() {
        if rx!(Regex, r"^hf-guard\.(?:old|new)\d+$").is_match(&x.file_name().to_string_lossy()) {
            let _ = std::fs::remove_file(x.path());
        }
    }
    let kept: Vec<&str> = rules::LISTS
        .iter()
        .filter(|(name, _)| {
            let path = home.join(name);
            let empty = |x: String| x.lines().all(|x| x.trim().is_empty() || x.trim().starts_with('#'));
            !(std::fs::read_to_string(&path).is_ok_and(empty) && std::fs::remove_file(&path).is_ok()) && path.exists()
        })
        .map(|x| x.0)
        .collect();
    // Windows does not delete a program that runs: this one goes away as it ends.
    #[cfg(windows)]
    if std::env::current_exe().ok().and_then(|x| x.canonicalize().ok()) == exe.canonicalize().ok() && exe.exists() {
        let _ = self_replace::self_delete_outside_path(home);
    }
    if std::fs::remove_file(&exe).is_err() && exe.exists() {
        println!("Delete {} yourself: something still uses it.", exe.display());
    }
    if !kept.is_empty() {
        println!("You wrote something into {}, so it stays in {}", kept.join(" and "), home.display());
        println!("Delete that folder if you do not need it.");
    }
    let _ = std::fs::remove_dir(home); // only if it is empty
}

/// The program and its two Python files move into ~/.hf-guard, so the download can be deleted.
pub fn install(uninstall: bool) -> Result<()> {
    let home = std::path::absolute(rules::home()).map_err(|e| e.to_string())?;
    let git = Command::new("git").arg("--version").output().ok();
    let git = git.map(|x| String::from_utf8_lossy(&x.stdout).trim().to_string());
    if !uninstall {
        put_files(&home)?;
    }
    if git.is_some() {
        set_git_hook(&home.join(EXE), uninstall)?;
    }
    set_variables(&home, uninstall)?;
    if uninstall {
        println!("hf-guard is off. Restart your terminals and editor.");
        if git.is_none() {
            println!("git was not found. If it is somewhere, run: git config --global --remove-section hook.hf-guard");
        }
        remove_files(&home);
        return Ok(());
    }
    println!("hf-guard {} is on. Restart your terminals and editor.\n", env!("CARGO_PKG_VERSION"));
    match git {
        None => println!(
            "git is not installed: only uploads from Python are checked. After you add git: hf-guard install\n"
        ),
        Some(x) if git_is_old(&x) => println!("{x} does not check `git push`: {UPDATE_GIT}\n"),
        _ => {}
    }
    println!("Something does not work?  hf-guard doctor");
    println!("To remove it:             hf-guard uninstall");
    println!("Your lists:               {}", home.display());
    Ok(())
}
