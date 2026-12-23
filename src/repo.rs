//! The hooks of this program's own repository (.githooks): no local path, no key, one form of commit message.
use crate::git::{git, over, text, zeros};
use crate::rules::{Rules, rx};
use crate::scan::scan_bytes;
use regex::Regex;
use std::collections::HashSet;

type Result<T> = std::result::Result<T, String>;
const TYPES: &str = "build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test";

struct Both {
    all: Rules,
    /// Tests and examples are full of invented paths and keys: there only the marks of this very machine count.
    mine: Rules,
}

impl Both {
    fn file(&self, data: &[u8], name: &str) -> Vec<String> {
        if !name.starts_with("tests/") && !name.starts_with("examples/") {
            return scan_bytes(&self.all, data, name);
        }
        let mut out = scan_bytes(&self.mine, data, name);
        let user = Regex::new(&format!(r"(?i)\b{}\b", regex::escape(&self.mine.own_user))).unwrap();
        if !self.mine.own_user.is_empty() && user.is_match(&String::from_utf8_lossy(data)) {
            out.push(format!("{name}: your user name"));
        }
        out
    }

    fn staged(&self) -> Result<Vec<String>> {
        let names = text(git(&["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], None)?);
        let mut out = vec![];
        for name in names.split('\0').filter(|x| !x.is_empty()) {
            out.append(&mut self.file(&git(&["show", &format!(":{name}")], None)?, name));
        }
        Ok(out)
    }

    fn message(&self, path: &str) -> Result<Vec<String>> {
        let all = text(std::fs::read(path).map_err(|e| format!("{path}: {e}"))?);
        let all = rx!(Regex, r"(?ms)^#[^\n]*>8.*").replace(&all, "");
        let subject = all.trim_start_matches(['\r', '\n']).lines().next().unwrap_or("");
        let mut out = scan_bytes(&self.all, all.as_bytes(), "commit message");
        if !rx!(Regex, r"^(?:Merge |Revert |fixup! |squash! |amend! )").is_match(subject) {
            if !Regex::new(&format!(r"^(?:{TYPES})(?:\([^)]*\))?!?: .")).unwrap().is_match(subject) {
                let types = TYPES.replace('|', " ");
                out.push(format!("commit message: write it as <type>: <description>, with a type of {types}"));
            }
            let count = |x: &Regex| x.find_iter(subject).count();
            if count(rx!(Regex, r"\p{Cyrillic}")) > count(rx!(Regex, "[A-Za-z]")) {
                out.push("commit message: the first line must be in English".into());
            }
        }
        Ok(out)
    }

    /// Rebase and cherry-pick run no other hook: every file and message on its way out is read again.
    fn push(&self, lines: &str) -> Result<Vec<String>> {
        let (mut out, mut seen) = (vec![], HashSet::new());
        for line in lines.lines() {
            let [name, local, _, theirs] = line.split_whitespace().collect::<Vec<_>>()[..] else {
                return Err("git gave the hook something unknown".into());
            };
            if zeros(local) {
                continue;
            }
            let mut revs = vec![local.to_string()];
            if !zeros(theirs) && git(&["cat-file", "-e", theirs], None).is_ok() {
                revs.push(format!("^{theirs}"));
            }
            out.append(&mut scan_bytes(&self.all, &over(&["log", "--format=%h %B"], &revs)?, "commit message"));
            if text(git(&["cat-file", "-t", local], None)?).trim() == "tag" {
                let tag = text(git(&["cat-file", "-p", local], None)?);
                let tag = rx!(Regex, r"(?m)^tagger .*").replace(&tag, "");
                out.append(&mut scan_bytes(&self.all, tag.as_bytes(), &format!("tag {name}")));
            }
            for row in text(over(&["-c", "core.quotePath=false", "rev-list", "--objects"], &revs)?).lines() {
                let Some((id, name)) = row.split_once(' ').filter(|x| !x.1.is_empty()) else { continue };
                if seen.insert(row.to_string()) && text(git(&["cat-file", "-t", id], None)?).trim() == "blob" {
                    out.append(&mut self.file(&git(&["cat-file", "blob", id], None)?, name));
                }
            }
        }
        Ok(out)
    }
}

pub fn hook(what: &[&str]) -> Result<Vec<String>> {
    let load = || Rules::load().map_err(|e| e.to_string());
    let mut both = Both { all: load()?, mine: load()? };
    both.mine.mine = true;
    let mut out = match what {
        ["staged"] => both.staged()?,
        ["message", path] => both.message(path)?,
        ["push"] => both.push(&std::io::read_to_string(std::io::stdin()).map_err(|e| e.to_string())?)?,
        _ => return Err("own-hook staged | message FILE | push".into()),
    };
    let mut seen = HashSet::new();
    out.retain(|x| seen.insert(x.clone()));
    Ok(out)
}
