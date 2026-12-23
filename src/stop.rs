//! Ends the `git push` this hook belongs to. A refusal alone is not enough: git goes on to run the other pre-push hooks,
//! and that of git-lfs uploads its files before git gives up.

/// Hooks run as git -> sh -> hf-guard. Anything else above this process is not touched.
fn parent_git(mut id: u32, parent: impl Fn(u32) -> Option<(u32, String)>) -> Option<u32> {
    for _ in 0..4 {
        let (above, _) = parent(id)?;
        let (_, name) = parent(above)?;
        match name.rsplit(['/', '\\']).next()?.to_lowercase().trim_end_matches(".exe") {
            "git" => return Some(above),
            "sh" | "bash" | "dash" | "busybox" | "zsh" => id = above,
            _ => return None,
        }
    }
    None
}

#[cfg(windows)]
pub fn stop_push() {
    use windows_sys::Win32::Foundation::{CloseHandle, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::System::Diagnostics::ToolHelp::*;
    use windows_sys::Win32::System::Threading::*;
    let mut all = std::collections::HashMap::new();
    unsafe {
        let list = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if list == INVALID_HANDLE_VALUE {
            return;
        }
        let mut e: PROCESSENTRY32W = std::mem::zeroed();
        e.dwSize = size_of::<PROCESSENTRY32W>() as u32;
        let mut more = Process32FirstW(list, &mut e);
        while more != 0 {
            let end = e.szExeFile.iter().position(|c| *c == 0).unwrap_or(e.szExeFile.len());
            all.insert(e.th32ProcessID, (e.th32ParentProcessID, String::from_utf16_lossy(&e.szExeFile[..end])));
            more = Process32NextW(list, &mut e);
        }
        CloseHandle(list);
        if let Some(id) = parent_git(std::process::id(), |id| all.get(&id).cloned()) {
            let git = OpenProcess(PROCESS_TERMINATE | PROCESS_SYNCHRONIZE, 0, id);
            if !git.is_null() {
                TerminateProcess(git, 1);
                WaitForSingleObject(git, 2000);
                CloseHandle(git);
            }
        }
    }
}

#[cfg(not(windows))]
pub fn stop_push() {
    use std::process::Command;
    let parent = |id: u32| {
        let out = Command::new("ps").args(["-o", "ppid=", "-o", "comm=", "-p", &id.to_string()]).output().ok()?;
        let line = String::from_utf8_lossy(&out.stdout).trim().to_string();
        let (above, name) = line.split_once(char::is_whitespace)?;
        Some((above.parse().ok()?, name.trim().to_string()))
    };
    if let Some(id) = parent_git(std::process::id(), parent) {
        let _ = Command::new("kill").arg(id.to_string()).status();
    }
}
