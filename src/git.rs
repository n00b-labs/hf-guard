//! The global pre-push hook, for remotes on huggingface.co.
use crate::rules::{Rules, rx};
use crate::scan::{Report, scan_bytes, scan_files, scan_name};
use rayon::prelude::*;
use regex::{Regex, bytes::Regex as Bytes};
use std::collections::{BTreeSet, HashSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

type Result<T> = std::result::Result<T, String>;

pub fn git(args: &[&str], input: Option<String>) -> Result<Vec<u8>> {
    let fail = |e: std::io::Error| format!("git {}: {e}", args[0]);
    let stdin = if input.is_some() { Stdio::piped() } else { Stdio::null() };
    let mut p = Command::new("git").args(args).stdin(stdin).stdout(Stdio::piped()).spawn().map_err(fail)?;
    let writer =
        input.zip(p.stdin.take()).map(|(text, mut to)| std::thread::spawn(move || to.write_all(text.as_bytes())));
    let out = p.wait_with_output().map_err(fail)?;
    writer.map(|w| w.join());
    if out.status.success() { Ok(out.stdout) } else { Err(format!("git {}: {}", args[0], out.status)) }
}

pub fn text(b: Vec<u8>) -> String {
    String::from_utf8(b).unwrap_or_else(|e| String::from_utf8_lossy(e.as_bytes()).into_owned())
}

fn is_hub(host: &str) -> bool {
    ["huggingface.co", "hf.co"].iter().any(|h| host == *h || host.strip_suffix(h).is_some_and(|x| x.ends_with('.')))
}

fn host(url: &str) -> String {
    let h = url.split_once("://").map_or(url, |x| x.1);
    let h = h.split('/').next().unwrap_or("");
    let h = h.rsplit('@').next().unwrap_or("");
    h.split(':').next().unwrap_or("").trim_end_matches('.').to_lowercase()
}

/// Whether a push goes to the Hub: by the name of the remote, its address, or an alias from ~/.ssh/config.
pub fn to_hub(name: &str, url: &str) -> bool {
    let h = host(url);
    if is_hub(&host(name)) || is_hub(&h) {
        return true;
    }
    let b = url.as_bytes();
    let local = url.starts_with(['/', '.']) || b.get(1) == Some(&b':') || url.starts_with("file:");
    if local
        || url.starts_with("http://")
        || url.starts_with("https://")
        || !url.contains(':')
        || h.is_empty()
        || h.starts_with('-')
    {
        return false;
    }
    let out =
        Command::new("sh").args(["-c", r#"ssh -G "$1""#, "sh", &h]).stdin(Stdio::null()).stderr(Stdio::null()).output();
    out.is_ok_and(|o| {
        text(o.stdout).lines().any(|x| x.strip_prefix("hostname ").is_some_and(|x| is_hub(&x.trim().to_lowercase())))
    })
}

/// Commits the Hub has, asked from the Hub. Local origin/* may be left from another address of the same remote.
fn published(url: &str) -> BTreeSet<String> {
    let run = || -> Option<String> {
        let mut p = Command::new("git")
            .args(["ls-remote", url])
            .env("GIT_TERMINAL_PROMPT", "0")
            .env("GCM_INTERACTIVE", "never")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let mut out = p.stdout.take()?;
        let reader = std::thread::spawn(move || {
            let mut all = vec![];
            let _ = out.read_to_end(&mut all);
            all
        });
        let start = Instant::now();
        while p.try_wait().ok()?.is_none() {
            if start.elapsed() > Duration::from_secs(30) {
                let _ = p.kill();
                return None;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        Some(text(reader.join().ok()?))
    };
    let rows = run().unwrap_or_default();
    rows.lines()
        .filter_map(|r| r.split_whitespace().next())
        .filter(|x| rx!(Regex, "^[0-9a-f]{40,64}$").is_match(x))
        .map(String::from)
        .collect()
}

pub fn zeros(id: &str) -> bool {
    id.bytes().all(|b| b == b'0')
}

/// (id, kind) for each id git knows.
fn kinds<'a>(ids: impl Iterator<Item = &'a String>) -> Result<Vec<(String, String)>> {
    let input: String = ids.flat_map(|x| [x, "\n"]).collect();
    let rows = text(git(&["cat-file", "--batch-check"], Some(input))?);
    Ok(rows
        .lines()
        .filter_map(|r| r.split_once(' '))
        .map(|(id, x)| (id.into(), x.split(' ').next().unwrap_or("").into()))
        .collect())
}

/// With no answer from the Hub the whole history is checked.
fn range(local: &str, theirs: &str, published: &BTreeSet<String>) -> Result<Vec<String>> {
    let mut ids = published.clone();
    if !zeros(theirs) {
        ids.insert(theirs.into());
    }
    let mut out = vec![local.to_string()];
    if !ids.is_empty() {
        let known = kinds(ids.iter())?;
        out.extend(known.into_iter().filter(|x| x.1 == "commit" || x.1 == "tag").map(|x| format!("^{}", x.0)));
    }
    Ok(out)
}

/// A long list of commits does not fit into a command line.
pub fn over(args: &[&str], revs: &[String]) -> Result<Vec<u8>> {
    git(&[args, &["--stdin"]].concat(), Some(revs.join("\n") + "\n"))
}

/// (blob, name) of every file that these commits add or change. A merge: only what none of its parents has.
pub fn changes(revs: &[String]) -> Result<Vec<(String, String)>> {
    let commits = text(over(&["rev-list"], revs)?);
    let args = ["diff-tree", "--stdin", "-r", "--root", "-c", "--no-commit-id", "--no-renames", "-z"];
    let all = text(git(&args, Some(commits))?);
    let mut parts = all.split('\0');
    let (mut out, mut seen) = (vec![], HashSet::new());
    while let (Some(about), Some(name)) = (parts.next(), parts.next()) {
        // :mode mode id id status, with one more mode and id for each further parent
        let x: Vec<&str> = about.split(' ').collect();
        if x.len() < 5 || !about.starts_with(':') {
            return Err("git diff-tree gave something unknown".into());
        }
        let (mode, id) = (x[(x.len() - 1) / 2 - 1], x[x.len() - 2]);
        if !zeros(id) && mode != "160000" && seen.insert((id, name)) {
            out.push((id.into(), name.into()));
        }
    }
    Ok(out)
}

/// A push publishes the address of every author and committer to anyone who clones.
fn emails(r: &Rules, revs: &[String], tag: Option<&str>) -> Result<Vec<String>> {
    let mut rows: Vec<(String, Vec<String>)> = vec![];
    let mut add = |mail: &str, at: &str| match rows.iter_mut().find(|x| x.0 == mail) {
        Some(x) => x.1.push(at.into()),
        None => rows.push((mail.into(), vec![at.into()])),
    };
    let log = text(over(&["log", "--format=%x00%h%x01%ae%x01%ce%x01%B"], revs)?);
    for record in log.split('\0').skip(1) {
        let mut x = record.splitn(4, '\x01');
        let [commit, author, committer, body] = [(); 4].map(|_| x.next().unwrap_or(""));
        let signed = rx!(Regex, r"(?m)^[A-Za-z-]+-by:.*?<([^<>\s]+@[^<>\s]+)>");
        let mut mails = vec![author, committer];
        mails.extend(signed.captures_iter(body).map(|c| c.get(1).unwrap().as_str()));
        mails.sort();
        mails.dedup();
        mails.iter().for_each(|m| add(m, commit));
    }
    if let Some(c) = tag.and_then(|t| rx!(Regex, r"(?m)^tagger .*<(.*?)>").captures(t)) {
        add(&c[1], "the tag");
    }
    let fine = |m: &String| {
        rx!(Regex, r"(?i)@users\.noreply\.|^(?:no-?reply|system)@|^$").is_match(m)
            || r.allow.iter().any(|a| a.to_lowercase() == m.to_lowercase())
    };
    let more = |n: usize| {
        if n > 3 { format!(" and {} more", n - 3) } else { String::new() }
    };
    let line = |(m, at): (String, Vec<String>)| {
        format!("e-mail in the history: {m} ({}{})", at[..at.len().min(3)].join(", "), more(at.len()))
    };
    Ok(rows.into_iter().filter(|x| !fine(&x.0)).map(line).collect())
}

fn lfs_file(oid: &str) -> Result<PathBuf> {
    let storage = git(&["config", "--path", "lfs.storage"], None).map(text).unwrap_or_default();
    let common = text(git(&["rev-parse", "--git-common-dir"], None)?);
    let storage = if storage.trim().is_empty() { "lfs" } else { storage.trim() };
    Ok([common.trim(), storage, "objects", &oid[..2], &oid[2..4], oid].iter().collect())
}

pub fn pre_push(r: &Rules, url: &str, lines: &str) -> Result<Vec<String>> {
    let mut findings: Vec<String> = vec![];
    let mut seen = HashSet::new();
    let rows: Vec<Vec<&str>> =
        lines.lines().map(|x| x.split_whitespace().collect()).filter(|x: &Vec<_>| !x.is_empty()).collect();
    if rows.iter().any(|x| x.len() != 4) {
        return Err("git gave the hook something unknown".into());
    }
    let known = if rows.iter().any(|x| !zeros(x[1])) { published(url) } else { BTreeSet::new() };
    for row in rows {
        let (name, local, there, theirs) = (row[0], row[1], row[2], row[3]);
        if zeros(local) {
            continue;
        }
        let revs = range(local, theirs, &known)?;
        let mut rep = Report::new(r, "commit");
        rep.text(&text(over(&["log", "--format=%h %an, %cn%n%B"], &revs)?), "");
        let tag = if text(git(&["cat-file", "-t", local], None)?).trim() == "tag" {
            Some(text(git(&["cat-file", "-p", local], None)?))
        } else {
            None
        };
        for x in emails(r, &revs, tag.as_deref())? {
            if !findings.contains(&x) {
                findings.push(x);
            }
        }
        if let Some(t) = &tag {
            rep.text(t, &format!(" (tag {name})"));
        }
        rep.text(there, " (name of the branch or tag)");
        findings.append(&mut rep.items);
        let mut names: Vec<(String, String)> = vec![];
        for row in text(over(&["-c", "core.quotePath=false", "rev-list", "--objects"], &revs)?).lines() {
            if let Some((id, name)) = row.split_once(' ').filter(|x| !x.1.is_empty())
                && seen.insert(id.to_string())
            {
                names.push((id.into(), name.into()));
            }
        }
        let kinds = kinds(names.iter().map(|x| &x.0))?;
        let blobs: Vec<_> = names.into_iter().zip(kinds).filter(|x| x.1.1 == "blob").map(|x| x.0).collect();
        // git names each content once: a copy or a new name of it is judged here.
        let done: HashSet<String> = blobs.iter().map(|x| x.1.clone()).collect();
        findings.append(&mut blobs_of(r, blobs)?);
        let more: BTreeSet<String> = changes(&revs)?.into_iter().map(|x| x.1).filter(|x| !done.contains(x)).collect();
        findings.extend(more.iter().flat_map(|x| scan_name(r, x)));
    }
    Ok(findings)
}

fn blobs_of(r: &Rules, blobs: Vec<(String, String)>) -> Result<Vec<String>> {
    let fail = |e: std::io::Error| format!("git cat-file: {e}");
    let mut p = Command::new("git")
        .args(["cat-file", "--batch"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(fail)?;
    let mut to = p.stdin.take().unwrap();
    let ids: String = blobs.iter().flat_map(|x| [&x.0, "\n"]).collect();
    let writer = std::thread::spawn(move || to.write_all(ids.as_bytes()));
    let mut from = BufReader::with_capacity(1 << 20, p.stdout.take().unwrap());
    let (mut out, mut large, mut batch, mut size) = (vec![], vec![], vec![], 0);
    let judge = |batch: &mut Vec<(Vec<u8>, String)>, out: &mut Vec<String>| {
        let all: Vec<_> = std::mem::take(batch).par_iter().map(|(data, name)| scan_bytes(r, data, name)).collect();
        out.extend(all.into_iter().flatten());
    };
    for (_, name) in blobs {
        let mut line = String::new();
        from.read_line(&mut line).map_err(fail)?;
        let n: usize =
            line.split_whitespace().nth(2).and_then(|x| x.parse().ok()).ok_or("git cat-file: no such object")?;
        let mut data = vec![0; n];
        from.read_exact(&mut data).map_err(fail)?;
        from.read_exact(&mut [0]).map_err(fail)?;
        let pointer =
            rx!(Bytes, r"\Aversion https://git-lfs\.github\.com/spec/v1\n(?:.*\n)*?oid sha256:([0-9a-f]{64})\n");
        if let Some(c) = pointer.captures(&data).filter(|_| n < 1024) {
            let path = lfs_file(&String::from_utf8_lossy(&c[1]))?;
            if path.exists() {
                large.push((path, name));
            } else {
                out.push(format!("{name}: not checked: its LFS object is not on this machine (git lfs fetch)"));
            }
            continue;
        }
        size += n;
        batch.push((data, name));
        if size > 64 << 20 {
            judge(&mut batch, &mut out);
            size = 0;
        }
    }
    judge(&mut batch, &mut out);
    let _ = writer.join();
    let _ = p.wait();
    out.extend(scan_files(r, &large)?);
    Ok(out)
}
