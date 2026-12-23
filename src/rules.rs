//! What is private here: this machine, the user's own lists, and the shapes of paths and keys.
use crate::own::{self, Own};
use aho_corasick::AhoCorasick;
use memchr::{memchr2_iter, memmem};
use regex::{Regex, bytes::Regex as Bytes};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex, OnceLock};

macro_rules! rx {
    ($t:ty, $p:expr) => {{
        static R: std::sync::LazyLock<$t> = std::sync::LazyLock::new(|| <$t>::new($p).unwrap());
        &*R
    }};
}
pub(crate) use rx;

pub const LISTS: [(&str, &str); 2] =
    [("allow.txt", include_str!("../examples/allow.txt")), ("deny.txt", include_str!("../examples/deny.txt"))];

/// Not a person: examples in docs, and the accounts of clouds, containers and notebooks.
const PLACEHOLDERS: &[&str] = &[
    "ubuntu",
    "root",
    "admin",
    "administrator",
    "runner",
    "runneradmin",
    "docker",
    "vscode",
    "jovyan",
    "ec2-user",
    "azureuser",
    "sagemaker-user",
    "studio-lab-user",
    "colab",
    "vagrant",
    "app",
    "guest",
    "me",
    "test",
    "all",
    "all users",
    "user",
    "username",
    "user_name",
    "user-name",
    "you",
    "yourname",
    "your_name",
    "your-name",
    "yourusername",
    "your_username",
    "your-username",
    "your_user",
    "name",
    "xxx",
    "someone",
    "public",
    "default",
    "shared",
];
const SYSTEM_DIRS: &[&str] = &[
    "windows",
    "program files",
    "program files (x86)",
    "progra~1",
    "progra~2",
    "programdata",
    "path",
    "your",
    "foo",
    "example",
];

pub struct Rules {
    pub allow: Vec<String>,
    allowed: Vec<(String, bool)>,
    pub deny: Vec<Own>,
    pub own_user: String,
    pub host: String,
    pub drives: String,
    /// Only marks of this very machine count: for a repository whose tests are full of invented ones.
    pub mine: bool,
    exists: Mutex<HashMap<(u8, String), bool>>,
}

pub fn user_home() -> PathBuf {
    std::env::home_dir().unwrap_or_else(|| ".".into())
}

pub fn home() -> PathBuf {
    match std::env::var_os("HF_GUARD_HOME") {
        Some(x) if !x.is_empty() => x.into(),
        _ => user_home().join(".hf-guard"),
    }
}

/// Puts the commented examples where your own entries go. A file that is there is never touched.
pub fn create_lists() -> std::io::Result<()> {
    std::fs::create_dir_all(home())?;
    for (name, text) in LISTS {
        let path = home().join(name);
        if !path.exists() {
            std::fs::write(path, text)?;
        }
    }
    Ok(())
}

/// Text of an old one-byte encoding: that of this Windows, elsewhere Latin-1.
#[cfg(windows)]
fn old_encoding(data: &[u8]) -> String {
    use windows_sys::Win32::Globalization::{CP_ACP, MultiByteToWideChar};
    let n = data.len() as i32;
    unsafe {
        let need = MultiByteToWideChar(CP_ACP, 0, data.as_ptr(), n, std::ptr::null_mut(), 0);
        let mut wide = vec![0u16; need.max(0) as usize];
        MultiByteToWideChar(CP_ACP, 0, data.as_ptr(), n, wide.as_mut_ptr(), need);
        String::from_utf16_lossy(&wide)
    }
}
#[cfg(not(windows))]
fn old_encoding(data: &[u8]) -> String {
    data.iter().map(|&b| b as char).collect()
}

/// allow.txt: texts that are fine. deny.txt: your own words. One per line.
fn word_list(name: &str) -> std::io::Result<Vec<String>> {
    let data = match std::fs::read(home().join(name)) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(vec![]),
        x => x?,
    };
    let text = if data.starts_with(b"\xff\xfe") || data.starts_with(b"\xfe\xff") {
        crate::scan::utf16(&data, data[0] == 0xfe)
    } else {
        match std::str::from_utf8(&data) {
            Ok(x) => x.to_string(),
            Err(_) => old_encoding(&data),
        }
    };
    // An old PowerShell appends two bytes a letter to any file.
    let text = text.replace(['\0', '\u{feff}'], "");
    Ok(text.lines().map(str::trim).filter(|x| !x.is_empty() && !x.starts_with('#')).map(String::from).collect())
}

fn plain(text: &str) -> String {
    rx!(Regex, r"[\\/]+").replace_all(text, "/").to_lowercase()
}

impl Rules {
    pub fn load() -> std::io::Result<Rules> {
        Ok(Rules::new(word_list("allow.txt")?, word_list("deny.txt")?))
    }

    pub fn new(allow: Vec<String>, deny_lines: Vec<String>) -> Rules {
        let host =
            std::env::var("COMPUTERNAME").unwrap_or_else(|_| gethostname::gethostname().to_string_lossy().into());
        let mut deny: Vec<Own> = vec![];
        for entry in own::entries(&deny_lines) {
            if !allow.contains(&entry) && !deny.iter().any(|d| d.text == entry) {
                deny.push(Own::new(&entry, "denied word"));
            }
        }
        // A plain word would match everywhere.
        if host.chars().count() >= 6 && rx!(Regex, r"[\d.-]").is_match(&host) && !allow.contains(&host) {
            deny.push(Own::word(&host, "computer name"));
        }
        let own_user = user_home().file_name().map(|x| x.to_string_lossy().to_lowercase()).unwrap_or_default();
        static DRIVES: LazyLock<String> =
            LazyLock::new(|| ('a'..='z').filter(|c| cfg!(windows) && Path::new(&format!("{c}:\\")).exists()).collect());
        let allowed = allow.iter().map(|a| (plain(a), a.ends_with(['/', '\\']))).collect();
        Rules { allow, allowed, deny, own_user, host, drives: DRIVES.clone(), mine: false, exists: Mutex::default() }
    }

    pub fn is_allowed(&self, text: &str) -> bool {
        self.allow.iter().any(|a| a == text)
    }

    /// An entry covers what starts with it: a folder and all inside it.
    fn allowed(&self, found: &str) -> bool {
        if self.allowed.is_empty() {
            return false;
        }
        let found = plain(found);
        self.allowed.iter().any(|(a, folder)| {
            found.strip_prefix(a.as_str()).is_some_and(|rest| *folder || !rest.chars().next().is_some_and(is_word))
        })
    }

    pub fn allowed_place(&self, text: &str) -> bool {
        self.allowed(text)
    }

    /// The folder is on this machine: the strongest sign that a path is ours.
    fn exists(&self, letter: u8, comp: &str) -> bool {
        if !self.drives.contains(letter.to_ascii_lowercase() as char) {
            return false;
        }
        let key = (letter.to_ascii_lowercase(), comp.to_string());
        if let Some(&x) = self.exists.lock().unwrap().get(&key) {
            return x;
        }
        let found = Path::new(&format!("{}:\\{}", letter as char, comp)).exists();
        self.exists.lock().unwrap().insert(key, found);
        found
    }

    pub fn user(&self, name: &str, strong: bool) -> bool {
        let low = name.to_lowercase();
        if !low.is_empty() && low == self.own_user && low != "root" && low != "user" {
            return true;
        }
        !self.mine
            && !name.trim_matches(['.', '_', '-']).is_empty()
            && !PLACEHOLDERS.contains(&low.as_str())
            && name.chars().count() >= if strong { 3 } else { 1 }
    }
}

pub fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// The character in front of i. None where a new piece of text starts, also after "\n" written out in JSON or source
/// code, or after a colour code of a terminal.
pub fn before(h: &[u8], i: usize, binary: bool) -> Option<char> {
    let c = last_char(&h[..i], binary)?;
    if matches!(c, 'n' | 'r' | 't' | 'N' | 'R' | 'T') && i >= 2 && h[i - 2] == b'\\' {
        return None;
    }
    if matches!(c, 'm' | 'M')
        && rx!(Bytes, r"(?i-u)(?:\x1b|\\u001b|\\x1b|\\033)\[[0-9;]*m$").is_match(&h[i.saturating_sub(24)..i])
    {
        return None;
    }
    Some(c)
}

fn last_char(h: &[u8], binary: bool) -> Option<char> {
    let &b = h.last()?;
    if binary || b < 128 {
        return Some(b as char);
    }
    let from = (1..=4.min(h.len())).find(|k| h[h.len() - k] & 0xc0 != 0x80)?;
    std::str::from_utf8(&h[h.len() - from..]).ok()?.chars().next()
}

/// The text there, at most n characters. Binary data is shown as Latin-1.
fn shown(h: &[u8], n: usize, binary: bool) -> String {
    if binary {
        return h.iter().take(n).map(|&b| b as char).collect();
    }
    let mut end = h.len().min(n * 4);
    while end < h.len() && h[end] & 0xc0 == 0x80 {
        end -= 1;
    }
    String::from_utf8_lossy(&h[..end]).chars().take(n).collect()
}

fn excerpt(text: &str) -> String {
    let stop = |c: char| "\r\n\0\"'<>|".contains(c);
    let text = text.trim_start_matches(|c| stop(c) || c == ' ');
    let text = text.split(stop).next().unwrap_or("");
    text.chars().map(|c| if c.is_control() || c == '\u{ad}' { '?' } else { c }).collect::<String>().trim().to_string()
}

/// Length of the run of letters, digits and `more` at the start of h.
fn run(h: &[u8], more: &[u8], high: bool, binary: bool) -> usize {
    let mut i = 0;
    while i < h.len() {
        let b = h[i];
        if b < 128 {
            if !(b.is_ascii_alphanumeric() || b == b'_' || more.contains(&b)) {
                break;
            }
            i += 1;
        } else if binary {
            if !high {
                break;
            }
            i += 1;
        } else {
            let n = if b >= 0xf0 {
                4
            } else if b >= 0xe0 {
                3
            } else {
                2
            };
            let c = h.get(i..i + n).and_then(|x| std::str::from_utf8(x).ok()).and_then(|x| x.chars().next());
            if !c.is_some_and(|c| c.is_alphanumeric() || unicode_normalization::char::is_combining_mark(c)) {
                break;
            }
            i += n;
        }
    }
    i
}

fn slash(b: Option<&u8>) -> bool {
    matches!(b, Some(b'/' | b'\\'))
}

/// Length of one name in a path. It may have spaces only when a slash ends it.
fn component(h: &[u8], binary: bool) -> usize {
    let first = run(h, b".-+@~#", false, binary);
    if first == 0 {
        return 0;
    }
    let mut at = first;
    for _ in 0..4 {
        if h.get(at) != Some(&b' ') {
            break;
        }
        let n = run(&h[at + 1..], b".-+()", false, binary);
        if n == 0 {
            break;
        }
        at += 1 + n;
        if slash(h.get(at)) {
            return at;
        }
    }
    first
}

#[derive(Clone, Copy, Default)]
pub struct How {
    /// Vocabularies and the like are full of short pieces: ask for more.
    pub strong: bool,
    pub binary: bool,
    pub no_keys: bool,
}

/// Takes (offset, what, excerpt) and says whether to go on. An excerpt never shows a key.
pub type Out<'a> = dyn FnMut(usize, &'static str, String) -> bool + 'a;

struct Key {
    hints: &'static [&'static str],
    pattern: &'static str,
    /// For text and for binary data, compiled when first needed.
    rx: OnceLock<Regex>,
    raw: OnceLock<Bytes>,
    end: End,
}
#[derive(Clone, Copy, PartialEq)]
enum End {
    Any,
    Word,     // no letter, digit or _ may follow
    WordDash, // nor a dash
    Password, // not the word "password" itself
}

/// (literals of which one must be present, pattern, what may follow). The literals are looked up first, all at once.
/// Every repetition has an end: text made to match again and again would take hours.
static KEYS: LazyLock<Vec<Key>> = LazyLock::new(|| {
    use End::*;
    let table: &[(&'static [&'static str], &'static str, End)] = &[
        (&["hf_"], r"hf_[A-Za-z0-9]{34,40}", Word),
        (&["api_org_"], r"api_org_[A-Za-z0-9]{34}", Word),
        (&["sk-"], r"sk-[A-Za-z0-9_-]{32,256}", Any),
        (&["AIza"], r"AIza[0-9A-Za-z_-]{35}", Any),
        (&["GOCSPX-"], r"GOCSPX-[A-Za-z0-9_-]{28}", Any),
        (&["xai-"], r"xai-[A-Za-z0-9]{32,256}", Any),
        (&["gsk_"], r"gsk_[A-Za-z0-9]{40,256}", Any),
        (&["r8_"], r"r8_[A-Za-z0-9]{37}", Word),
        (&["ghp_", "gho_", "ghs_", "ghu_", "ghr_"], r"gh[pousr]_[A-Za-z0-9]{36}", Any),
        (&["github_pat_"], r"github_pat_[A-Za-z0-9_]{22,256}", Any),
        (&["glpat-"], r"glpat-[A-Za-z0-9_-]{20,256}", Any),
        (&["npm_"], r"npm_[A-Za-z0-9]{36}", Word),
        (&["pypi-AgE"], r"pypi-AgE[A-Za-z0-9_-]{50,256}", Any),
        (&["xox"], r"xox[abprs]-[A-Za-z0-9-]{10,256}", Any),
        (&["hooks.slack.com"], r"hooks\.slack\.com/services/T[A-Z0-9]{8,64}/B[A-Z0-9]{8,64}/[A-Za-z0-9]{20,64}", Any),
        (&["AKIA", "ASIA"], r"A[KS]IA[0-9A-Z]{16}", Word),
        (&["k_live_"], r"[sr]k_live_[A-Za-z0-9]{24,256}", Any),
        (&["SG."], r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}", Any),
        (&[":AA"], r"[0-9]{8,10}:AA[A-Za-z0-9_-]{33}", WordDash),
        // The next ones have no shape of their own: the name beside them decides.
        (
            &["ANDB_API", "andb_api", "andb.login"],
            r#"(?:WANDB_API_KEY|wandb_api_key|wandb\.login\(key)["'\\\]\s:=,]{1,12}[0-9a-f]{40}"#,
            Word,
        ),
        (
            &["KAGGLE_K", "\"key"],
            r#"(?:KAGGLE_KEY["'\\\]\s:=,]{1,12}|"username[^{}]{1,120}"key\\?"\s*:\s*\\?")[0-9a-f]{32}"#,
            Word,
        ),
        (
            &["PRIVATE KEY-----"],
            r#"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:[\s"',]|\\[nr]|[\w-]+: [^\n\\]*(?:\n|\\[nr]))*[A-Za-z0-9+/=]{40}"#,
            Any,
        ),
        (&["://"], r#"://([^\s:/@"'<>{}$]{1,64}:([^\s@/"'<>{}$]{3,128})@[\w.-][A-Za-z0-9._-]{0,252})"#, Password),
    ];
    table
        .iter()
        .map(|&(hints, pattern, end)| Key { hints, pattern, rx: OnceLock::new(), raw: OnceLock::new(), end })
        .collect()
});
/// Names that Windows and macOS give a computer. TensorBoard puts them in file names, W&B in its metadata.
const HOSTS: [(&str, &str); 3] = [
    ("DESKTOP-", r"(DESKTOP-[A-Z0-9]{7})(?:\W|$)"),
    ("LAPTOP-", r"(LAPTOP-[A-Z0-9]{8})(?:\W|$)"),
    ("-MacBook", r"(?:^|[^\w-])([\w-]{2,40}-MacBook(?:-Pro|-Air)?(?:-\d+)?)(?:[^\w-]|$)"),
];

struct Hints {
    ac: AhoCorasick,
    /// Bit of the key or host each literal belongs to.
    bits: Vec<u32>,
}
static TEXT_HINTS: LazyLock<Hints> = LazyLock::new(|| Hints::new(|_| true));
/// In binary data only keys with a shape of their own.
static RAW_HINTS: LazyLock<Hints> = LazyLock::new(|| {
    Hints::new(|key| {
        key.end != End::Password && !key.hints[0].starts_with("KAGGLE") && !key.hints[0].starts_with("ANDB")
    })
});

impl Hints {
    fn new(some: impl Fn(&Key) -> bool) -> Hints {
        let mut all = vec![];
        for (k, key) in KEYS.iter().enumerate().filter(|x| some(x.1)) {
            all.extend(key.hints.iter().map(|h| (*h, 1 << k)));
        }
        all.extend(HOSTS.iter().enumerate().map(|(k, h)| (h.0, 1 << (29 + k))));
        Hints { ac: AhoCorasick::new(all.iter().map(|x| x.0)).unwrap(), bits: all.iter().map(|x| x.1).collect() }
    }

    fn seen(&self, h: &[u8]) -> u32 {
        self.ac.find_iter(h).fold(0, |m, x| m | self.bits[x.pattern().as_usize()])
    }
}

/// Text must be UTF-8; binary data may be anything.
pub fn find(r: &Rules, h: &[u8], how: How, out: &mut Out) -> bool {
    for i in memchr2_iter(b':', b'/', h) {
        let found = if h[i] == b':' { drive(r, h, i, how) } else { posix(r, h, i, how) };
        if let Some(start) = found {
            let text = shown(&h[start..], 120, how.binary);
            if !r.allowed(&text) && !out(start, "path", excerpt(&text)) {
                return false;
            }
        }
    }
    let seen = if how.binary { &RAW_HINTS } else { &TEXT_HINTS }.seen(h);
    if seen >> 29 != 0 {
        for (k, (_, p)) in HOSTS.iter().enumerate() {
            if seen >> (29 + k) & 1 == 0 {
                continue;
            }
            let rx = Bytes::new(&if how.binary { format!("(?-u){p}") } else { p.to_string() }).unwrap();
            let mut at = 0;
            while let Some(m) = rx.captures_at(h, at).and_then(|c| c.get(1)) {
                at = m.end();
                let name = String::from_utf8_lossy(m.as_bytes()).into_owned();
                if !(r.mine && name != r.host) && !r.allowed(&name) && !out(m.start(), "computer name", name) {
                    return false;
                }
            }
        }
    }
    if !r.deny.is_empty() {
        let more = match std::str::from_utf8(h) {
            Ok(text) if !how.binary => {
                let mut place = own::Unlower::new(text);
                own::find(&own::lower(text), &r.deny, &mut |i, what, excerpt| out(place.of(i), what, excerpt))
            }
            _ => own::find_binary(h, &r.deny, out),
        };
        if !more {
            return false;
        }
    }
    if how.no_keys {
        return true;
    }
    for (k, key) in KEYS.iter().enumerate() {
        let invented = r.mine && key.end == End::Password;
        if seen >> k & 1 == 1 && !invented && !find_key(r, h, key, how.binary, out) {
            return false;
        }
    }
    true
}

fn find_key(r: &Rules, h: &[u8], key: &Key, binary: bool, out: &mut Out) -> bool {
    let text = if binary { None } else { std::str::from_utf8(h).ok() };
    let rx = || key.rx.get_or_init(|| Regex::new(key.pattern).unwrap());
    let raw = || key.raw.get_or_init(|| Bytes::new(&format!("(?-u){}", key.pattern)).unwrap());
    let mut at = 0;
    loop {
        // (start, end, start and end of a password)
        let found = if key.end == End::Password {
            let c = text.and_then(|t| rx().captures_at(t, at));
            c.map(|c| (c.get(1).unwrap().range(), c.get(2).unwrap().range()))
        } else if let Some(t) = text {
            rx().find_at(t, at).map(|m| (m.range(), 0..0))
        } else {
            raw().find_at(h, at).map(|m| (m.range(), 0..0))
        };
        let Some((m, password)) = found else {
            return true;
        };
        let next = shown(&h[m.end..], 1, binary).chars().next();
        let good = match key.end {
            End::Any => true,
            End::Word => !next.is_some_and(is_word),
            End::WordDash => !next.is_some_and(|c| is_word(c) || c == '-'),
            End::Password => !rx!(Bytes, r"^(?:password|pass|passwd|pwd|secret|token|x+|\*+)$").is_match(&h[password]),
        };
        // In weights a length byte may stand in front of a token of the Hub, the one key that is always looked for.
        let front = (binary && key.hints[0] == "hf_")
            || !before(h, m.start, binary).is_some_and(|c| c.is_ascii() && is_word(c));
        let mark = || format!("key:{}", &crate::scan::sha(&h[m.clone()])[..16]);
        if good && front && !r.is_allowed(&String::from_utf8_lossy(&h[m.clone()])) && !r.is_allowed(&mark()) {
            let what = format!("shaped like a live key or password, not shown; its mark for allow.txt is {}", mark());
            if !out(m.start, "key", what) {
                return false;
            }
            at = m.end;
        } else {
            at = m.start + 1; // all patterns begin with an ASCII character
            while at < h.len() && !binary && h[at] & 0xc0 == 0x80 {
                at += 1;
            }
        }
        if at > h.len() {
            return true;
        }
    }
}

fn text(h: &[u8]) -> String {
    String::from_utf8_lossy(h).into_owned()
}

/// i is at the colon after a drive letter. Returns where the path begins.
fn drive(r: &Rules, h: &[u8], i: usize, how: How) -> Option<usize> {
    let binary = how.binary;
    if !slash(h.get(i + 1)) || i == 0 || !h[i - 1].is_ascii_alphabetic() || h[i + 1..].starts_with(b"//") {
        return None;
    }
    let (letter, start) = (h[i - 1], i - 1);
    let seps = h[i + 1..].iter().take_while(|b| slash(Some(b))).count();
    let sep = &h[i + 1..i + 1 + seps];
    let rest = &h[i + 1 + seps..];
    let n = component(rest, binary);
    // C:\Users\name
    for folder in [&b"users"[..], b"documents and settings"] {
        if rest.len() > folder.len()
            && rest[..folder.len()].eq_ignore_ascii_case(folder)
            && slash(rest.get(folder.len()))
        {
            let name = &rest[folder.len()..];
            let name = &name[name.iter().take_while(|b| slash(Some(b))).count()..];
            let name = &name[..run(name, b".-", true, binary)];
            return r.user(&text(name), how.strong || binary).then_some(start);
        }
    }
    if n == 0 {
        return None;
    }
    let comp = text(&rest[..n]);
    let seps2 = rest[n..].iter().take_while(|b| slash(Some(b))).count();
    let comp2 = if seps2 > 0 { component(&rest[n + seps2..], binary) } else { 0 };
    let comp2 = rest[n + seps2..][..comp2].iter().filter(|b| **b & 0xc0 != 0x80).count();
    let len = comp.chars().count();
    let file = h[..start].ends_with(b"file:///");
    if sep.iter().filter(|b| **b == b'/').count() > 1 && !file {
        return None;
    }
    if before(h, start, binary).is_some() {
        if binary {
            // A length byte may look like a letter here, so only a whole word in front rules it out.
            if start >= 2 && h[start - 2..start].iter().all(u8::is_ascii_alphabetic) {
                return None;
            }
        } else {
            let b = h[start - 1];
            if b.is_ascii_alphanumeric() || matches!(b, b'_' | b'%' | b'?' | b'-') || (b == b'/' && !file) {
                return None;
            }
        }
    }
    let low = comp.to_lowercase();
    if matches!(low.as_str(), "users" | "documents and settings") || SYSTEM_DIRS.contains(&low.as_str()) {
        return None;
    }
    if (how.strong || binary) && (len < 3 || comp2 < 3) {
        return None;
    }
    if len >= 2 && r.exists(letter, &comp) {
        return Some(start);
    }
    if r.mine || (binary && (len < 4 || comp2 < 4)) {
        return None;
    }
    if len < 2 || !(seps2 > 0 || rx!(Regex, r"\w\.\w+$").is_match(&comp)) {
        return None;
    }
    if sep.contains(&b'\\') {
        let lower = !comp.chars().any(char::is_uppercase) && comp.chars().any(char::is_lowercase);
        if matches!(comp.as_bytes()[0], b'n' | b'r' | b't') && !(seps > 1 && len >= 4 && lower) {
            return None; // "A:\nYes\nNo"
        }
        if seps == 1 && rx!(Regex, r"^(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|[0-7]{3})").is_match(&comp) {
            return None; // "\x00" in source code
        }
        if seps == 1 && letter.is_ascii_lowercase() && lower && comp.chars().all(char::is_alphabetic) {
            return None; // LaTeX: f:\alpha\beta
        }
    }
    Some(start)
}

/// i is at the first slash of /home/..., /Users/..., /mnt/..., /c/Users/... or a folder of a hosted notebook.
fn posix(r: &Rules, h: &[u8], i: usize, how: How) -> Option<usize> {
    let rest = &h[i + 1..];
    let binary = how.binary;
    let strong = how.strong || binary;
    let front = || before(h, i, binary);
    match rest.first()? {
        b'h' | b'U' | b'V' | b'm' if rest.len() > 4 => {
            let kind = ["home/", "Users/", "Volumes/", "mnt/"].into_iter().find(|k| rest.starts_with(k.as_bytes()));
            if let Some(kind) = kind {
                let name = &rest[kind.len()..];
                let name = text(&name[..run(name, b".-", true, binary)]);
                let word = |c: char| (c.is_ascii() && is_word(c)) || c == '/' || c == '.';
                if name.is_empty()
                    || (!binary && front().is_some_and(word) && !h[..i].ends_with(b"file://"))
                    || rx!(Bytes, r"(?-u)(?:^|[^A-Za-z0-9])[A-Za-z]:$").is_match(&h[i.saturating_sub(3)..i])
                    || (kind == "mnt/" && name.chars().count() == 1)
                {
                    return None; // C:/Users/... and /mnt/c/... are judged as drives
                }
                // Mount points that say nothing about whose machine it is.
                let mounts = rx!(
                    Regex,
                    r"(?i)^(?:data|datasets?|images?|models?|storage|nfs|efs|disks?|ssd|hdd|nvme|share|shared|scratch|cache|output|checkpoints|workspace|volume|local|tmp)[-_]?\d*$"
                );
                if matches!(kind, "mnt/" | "Volumes/") && mounts.is_match(&name) {
                    return None;
                }
                let web = rx!(Regex, r"(?i)\.(?:html?|jsx?|tsx?|css|php|png|jpe?g|svg)$").is_match(&name);
                return (r.user(&name, strong) && !web).then_some(i);
            }
        }
        b'k' | b'c' if rest.starts_with(b"kaggle/input/") || rest.starts_with(b"content/drive/") => {
            let m = rx!(Bytes, r"^/(?:kaggle/input|content/drive/(?:My ?Drive|Shareddrives))/[\w.\-]+")
                .find(&h[i..(i + 400).min(h.len())]);
            if m.is_some() {
                let word = |c: char| (c.is_ascii() && is_word(c)) || c == '/' || c == '.';
                return (!r.mine && !front().is_some_and(word)).then_some(i);
            }
        }
        _ => {}
    }
    // /d/folder/...
    let letter = rest[0];
    if binary || rest.get(1) != Some(&b'/') || !letter.is_ascii_alphabetic() {
        return None;
    }
    let low = letter.to_ascii_lowercase();
    if low != b'c' && !r.drives.contains(low as char) {
        return None;
    }
    let n = run(&rest[2..], b".-", true, binary);
    if n < 2 || rest.get(2 + n) != Some(&b'/') {
        return None;
    }
    let word = |c: char| (c.is_ascii() && is_word(c)) || "/.+>".contains(c);
    if front().is_some_and(word) && !h[..i].ends_with(b"/cygdrive") && !h[..i].ends_with(b"/mnt") {
        return None;
    }
    let comp = text(&rest[2..2 + n]);
    let ours = if comp.eq_ignore_ascii_case("users") {
        let name = &rest[3 + n..];
        r.user(&text(&name[..run(name, b".-", true, binary)]), how.strong)
    } else {
        !SYSTEM_DIRS.contains(&comp.to_lowercase().as_str()) && comp.chars().count() >= 3 && r.exists(letter, &comp)
    };
    ours.then_some(i)
}

/// Text of two or four bytes a letter inside binary data: NumPy strings, Windows resources.
pub fn wide(h: &[u8], each: &mut dyn FnMut(usize, String) -> bool) {
    let mut look = |i: usize| -> bool {
        if h.get(i + 1) != Some(&0) {
            return true;
        }
        let n = if h.get(i + 2) == Some(&0) && h.get(i + 3) == Some(&0) { 4 } else { 2 };
        let next = |k: usize| h.get(i + k * n).copied().unwrap_or(0);
        let shape = match h[i] {
            b':' => slash(Some(&next(1))),
            b'/' => matches!((next(1), next(2)), (b'h', b'o') | (b'U', b's')),
            _ => next(1) == b'f' && next(2) == b'_',
        };
        if !shape {
            return true;
        }
        let mut start = i;
        while start >= n && i - start < 8 * n && h[start - n] != 0 && h[start - n + 1..start].iter().all(|b| *b == 0) {
            start -= n;
        }
        let units = h[start..(start + 200 * n).min(h.len())].chunks_exact(n);
        let found: String = if n == 4 {
            let code = |c: &[u8]| u32::from_le_bytes(c.try_into().unwrap());
            units.map(code).take_while(|c| *c != 0).map(|c| char::from_u32(c).unwrap_or('\u{fffd}')).collect()
        } else {
            let all: Vec<u16> = units.map(|c| u16::from_le_bytes([c[0], c[1]])).take_while(|c| *c != 0).collect();
            String::from_utf16_lossy(&all)
        };
        each(start, found)
    };
    for i in memchr2_iter(b':', b'/', h) {
        if !look(i) {
            return;
        }
    }
    for i in memmem::find_iter(h, b"h\0f\0_\0").chain(memmem::find_iter(h, b"h\0\0\0f\0\0\0_\0")) {
        if !look(i) {
            return;
        }
    }
}
