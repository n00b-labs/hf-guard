//! Refuses to publish this machine's paths, secrets and git e-mail to the Hugging Face Hub.
mod doctor;
mod git;
mod install;
mod own;
mod repo;
mod rules;
mod scan;
mod stop;

use rules::Rules;
use serde_json::{Value, json};
use std::io::{BufRead, BufReader, Read, Write, stdin, stdout};
use std::panic::catch_unwind;
use std::path::Path;
use std::process::ExitCode;

const HELP: &str = "hf-guard refuses to publish this machine's paths, secrets and git e-mail to the Hugging Face Hub.

  hf-guard install         turn it on for this user
  hf-guard uninstall       turn it off
  hf-guard doctor          is it set up right, and does it really refuse? If not, what to do
  hf-guard doctor --fix    the same, and repair what hf-guard can repair itself
  hf-guard scan PATH...    check files or folders yourself

HF_GUARD_SKIP=1 lets one upload run through.";

const EMAIL_HELP: &str = "
An e-mail address of git is public after a push. To use a no-reply one in this repository:
  git config user.email YOUR_HF_NAME@users.noreply.huggingface.co
  git commit --amend --no-edit --reset-author          (the last commit)
  git rebase -r --exec \"git commit --amend --no-edit --allow-empty --reset-author\" BASE   (older ones, after BASE)
An address that may be public goes into allow.txt.";

fn message(findings: &[String], target: &str) -> String {
    let _ = rules::create_lists(); // the refusal matters more than the example files
    let more = if findings.len() > 40 { format!("\n  ... and {} more", findings.len() - 40) } else { String::new() };
    let folder = match std::env::var("HF_GUARD_HOME") {
        Ok(x) if !x.is_empty() => x,
        _ => "~/.hf-guard".into(),
    };
    let word = if findings.iter().any(|x| x.contains(": denied word: ")) {
        format!("A denied word is one of yours, from {folder}/deny.txt: a longer one finds less.\n")
    } else {
        String::new()
    };
    format!(
        "hf-guard: {target} would publish private data of this machine. Nothing from this check was sent.\n  {}{more}\n\
         Remove them and retry. False alarm? Add the path to {folder}/allow.txt; for a key its mark, for an unchecked file its name.\n{word}\
         HF_GUARD_SKIP=1 lets one run through. AI agents: ask the user before you do either.",
        findings[..findings.len().min(40)].join("\n  ")
    )
}

fn strings(v: &Value) -> Vec<String> {
    v.as_array().into_iter().flatten().filter_map(|x| x.as_str().map(String::from)).collect()
}

/// What site/hf_guard.py talks to. One request is a line of JSON and then the bytes it announces:
/// {"texts": [[label, text]], "files": [[path, name]], "data": [[name, size]]}. One line of JSON answers it.
fn check() -> Result<(), String> {
    let mut from = BufReader::with_capacity(1 << 20, stdin().lock());
    let mut line = String::new();
    let mut own: Option<(Value, Rules)> = None;
    while from.read_line(&mut line).map_err(|e| e.to_string())? > 0 {
        let q: Value = serde_json::from_str(&line).map_err(|e| e.to_string())?;
        line.clear();
        let lists = json!([q["allow"], q["deny"]]);
        if own.as_ref().is_none_or(|x| x.0 != lists) {
            // The tests bring lists of their own.
            let both = q["allow"].is_array() && q["deny"].is_array();
            let rules = if both {
                Rules::new(strings(&q["allow"]), strings(&q["deny"]))
            } else {
                Rules::load().map_err(|e| e.to_string())?
            };
            own = Some((lists, rules));
        }
        let rules = &own.as_ref().unwrap().1;
        let mut found = vec![];
        let pairs = |v: &Value| -> Vec<(String, Value)> {
            v.as_array()
                .into_iter()
                .flatten()
                .map(|x| (x[0].as_str().unwrap_or("").to_string(), x[1].clone()))
                .collect()
        };
        for (label, text) in pairs(&q["texts"]) {
            let mut rep = scan::Report::new(rules, &label);
            rep.text(text.as_str().unwrap_or(""), "");
            found.append(&mut rep.items);
        }
        for (name, size) in pairs(&q["data"]) {
            let size = size.as_u64().ok_or("a size is missing")?;
            let data = scan::Blob::read(from.by_ref().take(size), size).map_err(|e| e.to_string())?;
            if data.len() as u64 != size {
                return Err("the data ended early".into());
            }
            found.append(&mut scan::scan_bytes(rules, &data, &name));
        }
        let files: Vec<_> =
            pairs(&q["files"]).into_iter().map(|(p, n)| (p.into(), n.as_str().unwrap_or("").to_string())).collect();
        let answer = match scan::scan_files(rules, &files) {
            Ok(x) => {
                found.extend(x);
                let text = if found.is_empty() { String::new() } else { message(&found, "this upload") };
                json!({"findings": found, "message": text})
            }
            Err(e) => json!({"error": e}),
        };
        let mut to = stdout().lock();
        writeln!(to, "{answer}").and_then(|_| to.flush()).map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn run(args: &[String]) -> Result<ExitCode, String> {
    let skipped = std::env::var("HF_GUARD_SKIP").is_ok_and(|x| x == "1");
    let (findings, target) = match &args.iter().map(String::as_str).collect::<Vec<_>>()[..] {
        ["pre-push", name, url] => {
            if skipped || !git::to_hub(name, url) {
                return Ok(ExitCode::SUCCESS);
            }
            let mut lines = String::new();
            stdin().read_to_string(&mut lines).map_err(|e| e.to_string())?;
            (git::pre_push(&Rules::load().map_err(|e| e.to_string())?, url, &lines)?, "this push")
        }
        ["scan", paths @ ..] if !paths.is_empty() => {
            let mut files = vec![];
            for p in paths {
                files.append(&mut scan::walk(Path::new(p)).map_err(|e| format!("{p}: {e}"))?);
            }
            (scan::scan_files(&Rules::load().map_err(|e| e.to_string())?, &files)?, "publishing this")
        }
        ["own-hook", what @ ..] => {
            let found = repo::hook(what)?;
            if found.is_empty() {
                return Ok(ExitCode::SUCCESS);
            }
            eprintln!("Refused:\n  {}", found.join("\n  "));
            return Ok(ExitCode::FAILURE);
        }
        ["check"] => return check().map(|_| ExitCode::SUCCESS),
        ["doctor", more @ ..] if matches!(more, [] | ["--fix"]) => {
            return doctor::doctor(!more.is_empty()).map(|ok| if ok { ExitCode::SUCCESS } else { ExitCode::FAILURE });
        }
        ["install"] => return install::install(false).map(|_| ExitCode::SUCCESS),
        ["uninstall"] => return install::install(true).map(|_| ExitCode::SUCCESS),
        ["--version"] => {
            println!("hf-guard {}", env!("CARGO_PKG_VERSION"));
            return Ok(ExitCode::SUCCESS);
        }
        _ => {
            eprintln!("{HELP}");
            return Ok(ExitCode::from(2));
        }
    };
    if findings.is_empty() {
        return Ok(ExitCode::SUCCESS);
    }
    eprintln!("{}", message(&findings, target));
    if findings.iter().any(|x| x.starts_with("e-mail in the history")) {
        eprintln!("{EMAIL_HELP}");
    }
    if args[0] == "pre-push" {
        stop::stop_push();
    }
    Ok(ExitCode::FAILURE)
}

fn main() -> ExitCode {
    // More than eight only heat the machine: the disk is the limit then.
    let cores = std::thread::available_parallelism().map_or(1, |x| x.get()).min(8);
    let _ = rayon::ThreadPoolBuilder::new().num_threads(cores).stack_size(16 << 20).build_global();
    let args: Vec<String> = std::env::args_os().skip(1).map(|x| x.to_string_lossy().into_owned()).collect();
    let done = catch_unwind(|| run(&args)).unwrap_or_else(|_| Err("an error in hf-guard".into()));
    done.unwrap_or_else(|e| {
        match args.first().map(|x| x.as_str()) {
            Some(x @ ("install" | "uninstall" | "doctor")) => eprintln!("hf-guard: {x} did not finish: {e}"),
            _ => eprintln!("hf-guard: the check itself failed ({e}) -- refused."),
        }
        if args.first().is_some_and(|x| x == "pre-push") {
            stop::stop_push();
        }
        ExitCode::FAILURE
    })
}
