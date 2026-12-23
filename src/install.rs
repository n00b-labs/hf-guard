//! Turns hf-guard on and off for this user.
use crate::rules;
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

/// PYTHONPATH as programs started from now on will see it; None where only the shell knows.
#[cfg(windows)]
pub fn on_path_of_new_programs() -> Option<String> {
    use winreg::{RegKey, enums::HKEY_CURRENT_USER};
    let key = RegKey::predef(HKEY_CURRENT_USER).open_subkey("Environment").ok()?;
    Some(key.get_value(variable()).unwrap_or_default())
}
#[cfg(not(windows))]
pub fn on_path_of_new_programs() -> Option<String> {
    None
}

#[cfg(windows)]
fn set_variable(site: &str, uninstall: bool) -> Result<()> {
    use winreg::{RegKey, RegValue, enums::*};
    let fail = |e: std::io::Error| format!("the user variable {}: {e}", variable());
    let key =
        RegKey::predef(HKEY_CURRENT_USER).open_subkey_with_flags("Environment", KEY_READ | KEY_WRITE).map_err(fail)?;
    let (old, kind) = match key.get_raw_value(variable()) {
        Ok(v) => (key.get_value::<String, _>(variable()).map_err(fail)?, v.vtype),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => (String::new(), REG_SZ),
        Err(e) => return Err(fail(e)),
    };
    // A value of the user hides that of the whole machine, so a new one repeats it.
    let machine = RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey(r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")
        .and_then(|x| x.get_value::<String, _>(variable()))
        .unwrap_or_default();
    let mut value = new_value(if old.is_empty() { &machine } else { &old }, site, uninstall);
    if uninstall && value == machine {
        value.clear();
    }
    if !value.is_empty() {
        let bytes: Vec<u8> = value.encode_utf16().chain([0]).flat_map(u16::to_le_bytes).collect();
        key.set_raw_value(variable(), &RegValue { bytes: bytes.into(), vtype: kind }).map_err(fail)?;
    } else if !old.is_empty() {
        key.delete_value(variable()).map_err(fail)?;
    }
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
fn set_variable(site: &str, uninstall: bool) -> Result<()> {
    let line = format!("export {}=\"{site}${{PYTHONPATH:+:$PYTHONPATH}}\"", variable());
    let _ = new_value;
    println!("{} your shell profile:\n  {line}", if uninstall { "Remove this line from" } else { "Add this line to" });
    Ok(())
}

fn git(args: &[&str]) -> Result<()> {
    let ok = Command::new("git").args(args).status().map_err(|e| format!("git: {e}"))?.success();
    if ok { Ok(()) } else { Err(format!("git {}: failed", args.join(" "))) }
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
    let exe = exe.to_string_lossy().replace('\\', "/").replace('\'', "'\\''");
    // Git adds the arguments at the end. With the program gone, pushes everywhere must still work.
    let command = format!(
        "test ! -f '{exe}' && echo 'hf-guard: its program is gone, nothing is checked. To remove the hook: \
         git config --global --remove-section hook.hf-guard' >&2 || '{exe}' pre-push"
    );
    // With an event but no command, git refuses to work at all: the command goes first.
    git(&["config", "--global", "hook.hf-guard.command", &command])?;
    git(&["config", "--global", "hook.hf-guard.event", "pre-push"])
}

/// The program and its two Python files move into ~/.hf-guard, so the download can be deleted.
pub fn install(uninstall: bool) -> Result<()> {
    let home = std::path::absolute(rules::home()).map_err(|e| e.to_string())?;
    let (exe, site): (PathBuf, PathBuf) = (home.join(EXE), home.join("site"));
    let fail = |e: std::io::Error| format!("{}: {e}", home.display());
    if !uninstall {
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
            if exe.exists() {
                std::fs::rename(&exe, &old).map_err(fail)?;
            }
            std::fs::copy(&me, &exe).map_err(fail)?;
            let _ = std::fs::remove_file(&old);
        }
        rules::create_lists().map_err(fail)?;
    }
    set_git_hook(&exe, uninstall)?;
    set_variable(&site.to_string_lossy(), uninstall)?;
    if home.is_dir() {
        println!("Your lists{}: {}", if uninstall { " stay in" } else { "" }, home.display());
    }
    if uninstall {
        let _ = std::fs::remove_dir_all(&site);
        let _ = std::fs::remove_file(home.join("clean"));
        (1..100).for_each(|k| drop(std::fs::remove_file(home.join(format!("hf-guard.old{k}")))));
        if std::fs::remove_file(&exe).is_err() && exe.exists() {
            println!("Delete {} yourself: it is running now.", exe.display());
        }
    }
    let out = Command::new("git").arg("--version").output().map_err(|e| format!("git: {e}"))?;
    let out = String::from_utf8_lossy(&out.stdout).into_owned();
    let v: Vec<u32> =
        Regex::new(r"\d+").unwrap().find_iter(&out).take(2).filter_map(|x| x.as_str().parse().ok()).collect();
    if !uninstall && v < vec![2, 54] {
        println!("{} may ignore hooks in its config: `git push` may go unchecked. Update to 2.54.", out.trim());
    }
    println!("hf-guard is {}. Restart your terminals and editor.", if uninstall { "off" } else { "on" });
    if !uninstall {
        println!("Is it working? Ask it in a new terminal: {} doctor", exe.display());
    }
    Ok(())
}
