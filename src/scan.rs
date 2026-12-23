//! Files: every format is taken apart, every text in it goes to rules::find.
use crate::own::clean;
use crate::rules::{self, How, Rules, rx};
use memmap2::Mmap;
use rayon::prelude::*;
use regex::Regex;
use serde_json::Value;
use std::borrow::Cow;
use std::collections::HashSet;
use std::fs::File;
use std::io::{self, Cursor, Read, Write};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{Duration, SystemTime};

const PIECE: usize = 4 << 20;
/// Longer than anything a pattern can match.
const OVERLAP: usize = 4096;
const IN_MEMORY: u64 = 256 << 20;
const PER_FILE: usize = 5;
/// A tar.gz inside a zip inside a zip is as deep as anyone packs.
const DEEP: usize = 6;
const VOCAB: &[&str] =
    &["tokenizer.json", "vocab.json", "vocab.txt", "merges.txt", "added_tokens.json", "special_tokens_map.json"];

/// Bytes in memory, or in a file that the system reads as they are needed.
pub enum Blob {
    Mem(Vec<u8>),
    Map(Mmap),
}
impl std::ops::Deref for Blob {
    type Target = [u8];
    fn deref(&self) -> &[u8] {
        match self {
            Blob::Mem(x) => x,
            Blob::Map(x) => x,
        }
    }
}
impl Blob {
    pub fn open(path: &Path) -> io::Result<Blob> {
        let mut f = File::open(path)?;
        if f.metadata()?.len() < 1 << 20 {
            let mut data = vec![];
            f.read_to_end(&mut data)?;
            return Ok(Blob::Mem(data));
        }
        // A file cut short by another program meanwhile ends this process: the upload is refused.
        Ok(Blob::Map(unsafe { Mmap::map(&f)? }))
    }

    /// All of it: small in memory, large in a temporary file. An error of the source ends it like its end, for what came
    /// before can be read by anyone. `packed` is the size it is unpacked from.
    pub fn read(from: impl Read, packed: u64) -> io::Result<Blob> {
        struct Soft<R>(R);
        impl<R: Read> Read for Soft<R> {
            fn read(&mut self, to: &mut [u8]) -> io::Result<usize> {
                Ok(self.0.read(to).unwrap_or(0))
            }
        }
        let mut from = Soft(from);
        let mut data = vec![];
        from.by_ref().take(IN_MEMORY).read_to_end(&mut data)?;
        if (data.len() as u64) < IN_MEMORY {
            return Ok(Blob::Mem(data));
        }
        let mut f = tempfile::tempfile()?;
        f.write_all(&data)?;
        drop(data);
        let most = packed.saturating_mul(200).max(1 << 30);
        if io::copy(&mut from.by_ref().take(most), &mut f)? == most {
            return Err(io::Error::other("it unpacks to more than 200 times its size"));
        }
        Ok(Blob::Map(unsafe { Mmap::map(&f)? }))
    }
}

pub struct Report<'a> {
    rules: &'a Rules,
    name: String,
    pub items: Vec<String>,
    seen: HashSet<(&'static str, String)>,
}

impl<'a> Report<'a> {
    pub fn new(rules: &'a Rules, name: &str) -> Report<'a> {
        Report { rules, name: name.into(), items: vec![], seen: HashSet::new() }
    }

    fn full(&self) -> bool {
        self.items.len() >= PER_FILE
    }

    fn add(&mut self, at: &str, what: &'static str, excerpt: String) {
        if !self.full() && !self.seen.contains(&(what, excerpt.clone())) {
            self.items.push(format!("{}{at}: {what}: {excerpt}", self.name));
            self.seen.insert((what, excerpt));
        }
    }

    /// Content nobody could read here is refused too, unless allow.txt has its name.
    fn unread(&mut self, at: &str, why: &str) {
        if !self.rules.is_allowed(&format!("{}{at}", self.name)) {
            self.add(at, "not checked", why.into());
        }
    }

    pub fn text(&mut self, text: &str, at: &str) {
        self.text_as(text, at, How::default());
    }

    fn text_as(&mut self, text: &str, at: &str, how: How) {
        let rules = self.rules;
        rules::find(rules, clean(text).as_bytes(), how, &mut |_, what, excerpt| {
            self.add(at, what, excerpt);
            !self.full()
        });
    }
}

#[derive(Clone, Copy, PartialEq)]
enum As {
    Binary,
    Utf8,
    Latin1,
    Utf16 { big: bool },
}

pub fn utf16(b: &[u8], big: bool) -> String {
    let unit = |c: &[u8; 2]| if big { u16::from_be_bytes(*c) } else { u16::from_le_bytes(*c) };
    String::from_utf16_lossy(&b.as_chunks::<2>().0.iter().map(unit).collect::<Vec<_>>())
}

fn decode(b: &[u8], how: As) -> Cow<'_, str> {
    match how {
        As::Utf8 => String::from_utf8_lossy(b),
        As::Latin1 | As::Binary => Cow::Owned(b.iter().map(|&x| x as char).collect()),
        As::Utf16 { big } => Cow::Owned(utf16(b, big)),
    }
}

/// A place near `at` where text can be cut: after a line, or else not inside a letter.
fn cut(d: &[u8], at: usize, how: As) -> usize {
    if at >= d.len() {
        return d.len();
    }
    match how {
        As::Binary => at,
        As::Utf16 { .. } => at & !1,
        _ => match memchr::memchr(b'\n', &d[at..(at + (1 << 16)).min(d.len())]) {
            Some(n) => at + n + 1,
            None => (0..4).map(|k| at - k).find(|&i| d[i] & 0xc0 != 0x80).unwrap_or(at),
        },
    }
}

type Hit = (usize, &'static str, String);

/// Findings of one piece, each with its line inside the text before it.
fn piece(rules: &Rules, d: &[u8], a: usize, b: usize, how: As, strong: bool) -> Vec<Hit> {
    let align = |i: usize| {
        if matches!(how, As::Utf16 { .. }) { i & !1 } else { i }
    };
    // What stands in front of a match, and a match that reaches over the end, are seen by both pieces.
    let from = align(a.saturating_sub(OVERLAP));
    let to = align((b + OVERLAP).min(d.len()));
    let window = &d[from..to];
    let mut hits: Vec<Hit> = vec![];
    let mut seen = HashSet::new();
    let mut keep = |pos: usize, what, excerpt: String, inside: &dyn Fn(usize) -> bool| {
        if inside(pos) && seen.insert((what, excerpt.clone())) {
            hits.push((pos, what, excerpt));
        }
        hits.len() < PER_FILE
    };
    if how == As::Binary {
        let inside = |pos: usize| (from + pos >= a || a == 0) && from + pos < b;
        let look = How { binary: true, strong, no_keys: false };
        if rules::find(rules, window, look, &mut |pos, what, excerpt| keep(pos, what, excerpt, &inside)) {
            rules::wide(window, &mut |pos, text| {
                rules::find(rules, clean(&text).as_bytes(), How::default(), &mut |_, what, excerpt| {
                    keep(pos, what, excerpt, &inside)
                })
            });
        }
        return hits;
    }
    let raw = decode(window, how);
    let text = clean(&raw);
    // Offsets of this piece in the cleaned text, found only when something was found. Cleaning may move an edge by a
    // letter, so there is a margin: the same finding from two pieces is reported once.
    let edges = OnceLock::new();
    let inside = |pos: usize| {
        let (start, end) = *edges.get_or_init(|| {
            let size = |i: usize| clean(&decode(&window[..i], how)).len();
            (size(a - from).saturating_sub(16), if b == d.len() { usize::MAX } else { size(b - from) + 16 })
        });
        pos >= start && pos < end
    };
    rules::find(rules, text.as_bytes(), How { strong, ..How::default() }, &mut |pos, what, excerpt| {
        keep(pos, what, excerpt, &inside)
    });
    if !hits.is_empty() {
        let mut before = lines(&d[..from], how);
        let mut at = 0;
        hits.sort_by_key(|x| x.0);
        for hit in &mut hits {
            before += memchr::memchr_iter(b'\n', &text.as_bytes()[at..hit.0]).count();
            at = hit.0;
            hit.0 = before + 1;
        }
    }
    hits
}

fn lines(d: &[u8], how: As) -> usize {
    match how {
        As::Utf16 { big } => d.as_chunks::<2>().0.iter().filter(|c| *c == if big { b"\0\n" } else { b"\n\0" }).count(),
        _ => memchr::memchr_iter(b'\n', d).count(),
    }
}

/// Reads d in pieces, by all cores at once when it is long.
fn stream(d: &[u8], rep: &mut Report, at: &str, how: As, strong: bool) {
    let mut start = 0;
    let rules = rep.rules;
    while start < d.len() && !rep.full() {
        let mut pieces = vec![];
        while start < d.len() && pieces.len() < 64 {
            let end = cut(d, start + PIECE, how);
            pieces.push((start, end));
            start = end;
        }
        let run = |&(a, b): &(usize, usize)| piece(rules, d, a, b, how, strong);
        let hits: Vec<Vec<Hit>> =
            if pieces.len() == 1 { pieces.iter().map(run).collect() } else { pieces.par_iter().map(run).collect() };
        for (line, what, excerpt) in hits.into_iter().flatten() {
            let place = if how == As::Binary { at.to_string() } else { format!("{at}:{line}") };
            rep.add(&place, what, excerpt);
        }
    }
}

fn binary(d: &[u8], rep: &mut Report, at: &str) {
    stream(d, rep, at, As::Binary, false);
}

// ---------------------------------------------------------------- formats

/// Reads from a slice; None at its end, which is what a damaged length runs into.
struct Bytes<'a> {
    d: &'a [u8],
    at: usize,
}
impl<'a> Bytes<'a> {
    fn take(&mut self, n: u64) -> Option<&'a [u8]> {
        let end = self.at.checked_add(usize::try_from(n).ok()?)?;
        let x = self.d.get(self.at..end)?;
        self.at = end;
        Some(x)
    }
    fn le(&mut self, n: u64) -> Option<u64> {
        Some(self.take(n)?.iter().rev().fold(0, |v, &b| v << 8 | b as u64))
    }
    fn line(&mut self) -> Option<&'a [u8]> {
        let n = memchr::memchr(b'\n', self.d.get(self.at..)?)?;
        let x = &self.d[self.at..self.at + n];
        self.at += n + 1;
        Some(x)
    }
}

/// All strings of the pickles at the front of d, which are read opcode by opcode and never executed.
/// Returns where it stopped, and whether everything up to the end was a pickle.
fn pickle(d: &[u8], rep: &mut Report, at: &str, old: bool) -> (usize, bool) {
    let mut b = Bytes { d, at: 0 };
    while b.at < d.len() && !rep.full() {
        if d[b.at] != 0x80 && !old {
            return (b.at, false);
        }
        if one_pickle(&mut b, rep, at).is_none() {
            return (b.at, false);
        }
    }
    (b.at, true)
}

fn one_pickle(b: &mut Bytes, rep: &mut Report, at: &str) -> Option<()> {
    let mut recent: Vec<String> = vec![];
    while !rep.full() {
        let op = b.take(1)?[0];
        let (size, is_text) = match op {
            b'.' => return Some(()),
            b'('
            | b'0'
            | b'1'
            | b'2'
            | b'N'
            | b'Q'
            | b'R'
            | b']'
            | b'a'
            | b'b'
            | b'd'
            | b'}'
            | b'e'
            | b'l'
            | b'o'
            | b's'
            | b't'
            | b')'
            | b'u'
            | 0x81
            | 0x85..=0x89
            | 0x8f..=0x94
            | 0x97
            | 0x98 => continue,
            b'K' | b'h' | b'q' | 0x80 | 0x82 => (1, false),
            b'M' | 0x83 => (2, false),
            b'J' | b'j' | b'r' | 0x84 => (4, false),
            b'G' | 0x95 => (8, false),
            0x8a => (b.le(1)?, false),
            0x8b => (b.le(4)?, false),
            b'I' | b'F' | b'L' | b'g' | b'p' => {
                if !b.line()?.iter().all(|c| c.is_ascii_alphanumeric() || b"+-. ".contains(c)) {
                    return None;
                }
                continue;
            }
            b'c' | b'i' => {
                let (module, name) = (b.line()?, b.line()?);
                let s = format!("{} {}", String::from_utf8_lossy(module), String::from_utf8_lossy(name));
                string(s, &mut recent, rep, at);
                continue;
            }
            b'S' | b'V' | b'P' => {
                let line = b.line()?;
                let s: String = if op == b'S' {
                    let q = *line.first().filter(|c| **c == b'"' || **c == b'\'')?;
                    if line.len() < 2 || !line.ends_with(&[q]) {
                        return None;
                    }
                    unquote(&line[1..line.len() - 1])
                } else {
                    let s: String = line.iter().map(|&c| c as char).collect();
                    let letter = |c: &regex::Captures| {
                        char::from_u32(u32::from_str_radix(&c[1], 16).unwrap()).unwrap_or('\u{fffd}').to_string()
                    };
                    rx!(Regex, r"\\u([0-9a-fA-F]{4})").replace_all(&s, letter).into_owned()
                };
                string(s, &mut recent, rep, at);
                continue;
            }
            b'C' => (b.le(1)?, true),
            b'B' => (b.le(4)?, true),
            0x8e | 0x96 => (b.le(8)?, true),
            b'U' | b'T' => {
                let n = b.le(if op == b'U' { 1 } else { 4 })?;
                let s = b.take(n)?;
                // Old protocols keep array data in a string.
                if s.contains(&0) || s.len() > 1 << 16 {
                    binary(s, rep, at);
                } else {
                    string(
                        decode(s, if s.is_ascii() { As::Utf8 } else { As::Latin1 }).into_owned(),
                        &mut recent,
                        rep,
                        at,
                    );
                }
                continue;
            }
            b'X' | 0x8c | 0x8d => {
                let n = b.le(match op {
                    b'X' => 4,
                    0x8c => 1,
                    _ => 8,
                })?;
                string(String::from_utf8_lossy(b.take(n)?).into_owned(), &mut recent, rep, at);
                continue;
            }
            _ => return None,
        };
        let data = b.take(size)?;
        if is_text {
            binary(data, rep, at);
        }
    }
    Some(())
}

fn string(s: String, recent: &mut Vec<String>, rep: &mut Report, at: &str) {
    rep.text(&s, at);
    if s.contains('\0') {
        let raw: Vec<u8> = s.chars().map(|c| u8::try_from(c as u32).unwrap_or(b'?')).collect();
        rules::wide(&raw, &mut |_, x| {
            rep.text(&x, at);
            true
        });
    }
    // pathlib pickles a path as its parts: "C:\\", "Users", "name".
    recent.push(s);
    if recent.len() > 4 {
        recent.remove(0);
    }
    for k in 0..recent.len() - 1 {
        let (root, rest) = (&recent[k], &recent[k + 1..]);
        let drive = root.len() == 3
            && root.as_bytes()[0].is_ascii_alphabetic()
            && root.as_bytes()[1] == b':'
            && root.ends_with(['/', '\\']);
        let part = |p: &String| !p.is_empty() && p.chars().all(|c| rules::is_word(c) || ".- ".contains(c));
        if (drive || root == "/" || root == "\\") && rest.len() >= 2 && rest.iter().all(part) {
            let path = format!("{root}{}", rest.join(if root == "/" { "/" } else { "\\" }));
            rep.text_as(&path, at, How { strong: true, ..How::default() });
        }
    }
}

fn unquote(s: &[u8]) -> String {
    let (mut out, mut i) = (String::new(), 0);
    while i < s.len() {
        let (c, n) = match (s[i], s.get(i + 1)) {
            (b'\\', Some(b'x')) => {
                match s.get(i + 2..i + 4).and_then(|x| u8::from_str_radix(std::str::from_utf8(x).ok()?, 16).ok()) {
                    Some(x) => (x, 4),
                    None => (b'\\', 1),
                }
            }
            (b'\\', Some(b'n')) => (b'\n', 2),
            (b'\\', Some(b'r')) => (b'\r', 2),
            (b'\\', Some(b't')) => (b'\t', 2),
            (b'\\', Some(&x)) if b"\\'\"".contains(&x) => (x, 2),
            (x, _) => (x, 1),
        };
        out.push(c as char);
        i += n;
    }
    out
}

fn varint(b: &mut Bytes) -> Option<u64> {
    let mut value = 0;
    for shift in (0..64).step_by(7) {
        let c = b.take(1)?[0];
        value |= (c as u64 & 127) << shift;
        if c < 128 {
            return Some(value);
        }
    }
    None
}

fn fields(d: &[u8]) -> Option<Vec<&[u8]>> {
    let (mut b, mut out) = (Bytes { d, at: 0 }, vec![]);
    while b.at < d.len() {
        let key = varint(&mut b)?;
        match key & 7 {
            _ if key >> 3 == 0 => return None,
            0 => drop(varint(&mut b)?),
            1 => drop(b.take(8)?),
            5 => drop(b.take(4)?),
            2 => {
                let n = varint(&mut b)?;
                out.push(b.take(n)?);
            }
            _ => return None,
        }
    }
    Some(out)
}

/// ONNX without its schema: a field is a string, a message, or data.
fn protobuf(all: Vec<&[u8]>, rep: &mut Report, at: &str, depth: usize) {
    for v in all {
        if rep.full() {
            return;
        }
        if v.len() <= 1 << 20
            && let Ok(s) = std::str::from_utf8(v)
        {
            let message = v.first() == Some(&b'\n') && v.get(1).is_some_and(|n| v.len() - 2 == *n as usize); // field 1 alone may look like text
            if !message && s.chars().all(|c| !c.is_control() || "\r\n\t".contains(c)) {
                if v.len() > 3 {
                    rep.text(s, at);
                }
                continue;
            }
        }
        match if depth < 40 { fields(v) } else { None } {
            Some(inner) => protobuf(inner, rep, at, depth + 1),
            None if v.len() > 8 => binary(v, rep, at),
            None => {}
        }
    }
}

fn gguf(d: &[u8], rep: &mut Report, at: &str) -> Option<()> {
    let mut b = Bytes { d, at: 4 };
    let count = if b.le(4)? >= 2 { 8 } else { 4 };
    fn string<'a>(b: &mut Bytes<'a>, count: u64) -> Option<Cow<'a, str>> {
        let n = b.le(count)?;
        Some(String::from_utf8_lossy(b.take(n)?))
    }
    fn value(
        b: &mut Bytes,
        count: u64,
        kind: u64,
        strong: bool,
        rep: &mut Report,
        at: &str,
        depth: usize,
    ) -> Option<()> {
        let fixed = |k| {
            Some(match k {
                0 | 1 | 7 => 1,
                2 | 3 => 2,
                4..=6 => 4,
                10..=12 => 8,
                _ => return None,
            })
        };
        match kind {
            8 => rep.text_as(&string(b, count)?, at, How { strong, ..How::default() }),
            9 if depth < 40 => {
                let (inner, n) = (b.le(4)?, b.le(count)?);
                if let Some(size) = fixed(inner) {
                    b.take(n.checked_mul(size)?)?;
                } else {
                    for _ in 0..n {
                        value(b, count, inner, true, rep, at, depth + 1)?;
                    }
                }
            }
            _ => drop(b.take(fixed(kind)?)?),
        }
        Some(())
    }
    let (tensors, pairs) = (b.le(count)?, b.le(count)?);
    for _ in 0..pairs {
        let key = string(&mut b, count)?;
        rep.text(&key, at);
        let kind = b.le(4)?;
        value(&mut b, count, kind, false, rep, at, 0)?;
    }
    for _ in 0..tensors {
        rep.text(&string(&mut b, count)?, at);
        let dims = b.le(4)?;
        b.take(dims.checked_mul(count)?.checked_add(12)?)?;
    }
    binary(&d[b.at..], rep, at); // a damaged count ends the header early
    Some(())
}

/// Text of a NumPy array of strings has a fixed width and is padded with zeros. None: not one of those.
fn npy(d: &[u8], rep: &mut Report, at: &str) -> Option<()> {
    let mut b = Bytes { d, at: 6 };
    let size = if b.take(2)?[0] == 1 { b.le(2)? } else { b.le(4)? };
    let header = String::from_utf8_lossy(b.take(size)?);
    let rest = &d[b.at..];
    if header.contains("|O") {
        pickle(rest, rep, at, false);
        return None;
    }
    let big = rx!(Regex, r"'descr': '([<>])U").captures(&header)?.get(1)?.as_str() == ">";
    let unit = |c: &[u8; 4]| {
        char::from_u32(if big { u32::from_be_bytes(*c) } else { u32::from_le_bytes(*c) }).unwrap_or('\u{fffd}')
    };
    let step = 16 << 20;
    let mut from = 0;
    while from < rest.len() && !rep.full() {
        // A break after each run of zeros keeps neighbours apart.
        let mut text = String::new();
        for c in rest[from..(from + step + OVERLAP * 4).min(rest.len())].as_chunks::<4>().0.iter().map(unit) {
            match c {
                '\0' if text.ends_with('\n') => {}
                '\0' => text.push('\n'),
                c => text.push(c),
            }
        }
        rep.text(&text, at);
        from += step;
    }
    Some(())
}

pub const GPS: &str = "GPS coordinates in the photo";

/// A TIFF block (EXIF) with a position in it. An empty GPS block, which many cameras write, does not count.
fn gps(d: &[u8]) -> Option<bool> {
    let big = match d.get(..4)? {
        b"II*\0" => false,
        b"MM\0*" => true,
        _ => return None,
    };
    let get = |at: usize, n: usize| -> Option<usize> {
        let x = d.get(at..at.checked_add(n)?)?;
        let add = |v: usize, b: &u8| v << 8 | *b as usize;
        Some(if big { x.iter().fold(0, add) } else { x.iter().rev().fold(0, add) })
    };
    let entries = |at: usize| -> Option<Vec<[usize; 4]>> {
        (0..get(at, 2)?)
            .map(|k| {
                let e = at + 2 + 12 * k;
                Some([get(e, 2)?, get(e + 2, 2)?, get(e + 4, 4)?, get(e + 8, 4)?])
            })
            .collect()
    };
    for [tag, _, _, at] in entries(get(4, 4)?)? {
        if tag == 0x8825 {
            for [tag, kind, count, at] in entries(at)? {
                if matches!(tag, 2 | 4) && kind == 5 && count == 3 {
                    for k in 0..3 {
                        if get(at + 8 * k, 4)? != 0 {
                            return Some(true);
                        }
                    }
                }
            }
            break; // a picture has one such block
        }
    }
    Some(false)
}

/// What a plain read of a picture misses: packed text (ComfyUI workflows) and the place a photo was taken.
fn image(d: &[u8], rep: &mut Report, at: &str) {
    let mut exif: Vec<&[u8]> = vec![];
    let mut b = Bytes { d, at: 0 };
    let strip = |x| <[u8]>::strip_prefix(x, b"Exif\0\0").unwrap_or(x);
    if d.starts_with(b"\x89PNG") {
        b.at = 8;
        while let Some(top) = b.take(8) {
            let size = u32::from_be_bytes(top[..4].try_into().unwrap()) as u64;
            let Some(data) = b.take(size) else { break };
            b.take(4);
            let (key, rest) = data.split_at(memchr::memchr(0, data).unwrap_or(data.len()));
            let packed = match &top[4..] {
                b"eXIf" => {
                    exif.push(data);
                    continue;
                }
                b"iTXt" if rest.get(1) == Some(&1) => {
                    let mut parts = rest.get(3..).unwrap_or(b"").splitn(3, |c| *c == 0); // language, translated key
                    parts.nth(2)
                }
                b"zTXt" | b"iCCP" => rest.get(2..),
                _ => continue, // not packed: the plain read sees it
            };
            let mut text = vec![];
            let _ = flate2::read::ZlibDecoder::new(packed.unwrap_or(b"")).take(IN_MEMORY).read_to_end(&mut text);
            stream(&text, rep, &format!("{at} ({})", String::from_utf8_lossy(key)), As::Utf8, false);
        }
    } else if d.starts_with(b"\xff\xd8\xff") {
        b.at = 2;
        while let Some(&[255, kind, x, y]) = b.take(4) {
            if matches!(kind, 0xd9 | 0xda) {
                break;
            }
            let Some(data) = b.take((x as u64 * 256 + y as u64).saturating_sub(2)) else {
                break;
            };
            if kind == 0xe1 && data.starts_with(b"Exif\0\0") {
                exif.push(&data[6..]);
            }
        }
    } else if d.starts_with(b"RIFF") && d.get(8..12) == Some(b"WEBP") {
        b.at = 12;
        while let Some(top) = b.take(8) {
            let size = u32::from_le_bytes(top[4..].try_into().unwrap()) as u64;
            let Some(data) = b.take(size) else { break };
            if &top[..4] == b"EXIF" {
                exif.push(strip(data));
            }
            b.take(size & 1);
        }
    } else {
        exif.push(d);
    }
    if exif.into_iter().any(|x| gps(x) == Some(true)) && !rep.rules.allowed_place(GPS) {
        rep.add(at, "place", GPS.into());
    }
}

/// W&B writes down who ran the training and on which computer.
fn wandb(d: &[u8], rep: &mut Report, at: &str) {
    let Ok(Value::Object(o)) = serde_json::from_slice(d) else {
        return;
    };
    let [email, user, host] =
        ["email", "username", "host"].map(|k| o.get(k).and_then(Value::as_str).unwrap_or("").to_string());
    let r = rep.rules;
    if email.contains('@') && !r.is_allowed(&email) {
        rep.add(at, "e-mail", email);
    }
    if r.user(&user, true) && !r.is_allowed(&user) {
        rep.add(at, "user name", user);
    }
    if !host.is_empty() && host.to_lowercase() == r.host.to_lowercase() && !r.is_allowed(&host) {
        rep.add(at, "computer name", host);
    }
}

fn safetensors(d: &[u8], rep: &mut Report, at: &str) -> bool {
    let mut b = Bytes { d, at: 0 };
    let Some(raw) = b.le(8).filter(|n| *n < 1 << 30).and_then(|n| b.take(n)) else {
        return false;
    };
    if raw.first() != Some(&b'{') {
        return false;
    }
    let end = b.at;
    let Ok(Value::Object(header)) = serde_json::from_slice::<Value>(raw) else {
        rep.text(&String::from_utf8_lossy(raw), at);
        return false;
    };
    let (mut last, before) = (0, rep.items.len());
    // Decoded first: JSON escapes would hide a path's shape.
    for (key, value) in &header {
        if key == "__metadata__" {
            for (key, value) in value.as_object().into_iter().flatten() {
                let value = value.as_str().map_or_else(|| value.to_string(), String::from);
                rep.text(&format!("{key}\n{value}"), &format!("{at} (__metadata__.{key})"));
            }
            continue;
        }
        rep.text(key, &format!("{at} (tensor name)"));
        match value["data_offsets"][1].as_u64() {
            Some(x) => last = last.max(x as usize),
            None => return false,
        }
    }
    if rep.items.len() == before {
        rep.text(&String::from_utf8_lossy(raw), at); // fields no loader knows
    }
    // Bytes after the last tensor belong to nothing a loader reads.
    let Some(rest) = end.checked_add(last).and_then(|x| d.get(x..)) else {
        return false;
    };
    binary(rest, rep, &format!("{at} (after the tensors)"));
    true
}

fn zip(d: &[u8], rep: &mut Report, at: &str, depth: usize) -> Option<()> {
    let mut z = zip::ZipArchive::new(Cursor::new(d)).ok()?;
    rep.text(&String::from_utf8_lossy(z.comment()), &format!("{at} (zip comment)"));
    // (name, comment, packed size, where it begins)
    let mut all = vec![];
    for k in 0..z.len() {
        let f = z.by_index_raw(k).ok()?;
        let name = String::from_utf8_lossy(f.name_raw()).into_owned();
        all.push((name, f.comment().to_string(), f.compressed_size(), f.header_start()));
    }
    let names: HashSet<&str> = all.iter().map(|x| &x.0[..]).collect();
    for (k, (name, comment, packed, _)) in all.iter().enumerate() {
        if rep.full() {
            return Some(());
        }
        let inner = format!("{at}!{name}");
        rep.text(name, &inner);
        rep.text(comment, &format!("{inner} (comment)"));
        // The tensors of a torch archive: numbers beside its data.pkl.
        let tensor = rx!(Regex, r"^(.*/|)data/\d+$").captures(name);
        if name.ends_with('/') || tensor.is_some_and(|c| names.contains(&format!("{}data.pkl", &c[1])[..])) {
            continue;
        }
        match z.by_index(k) {
            Err(_) => rep.unread(&inner, "it is encrypted, damaged or packed in an unknown way"),
            Ok(f) => {
                let size = f.size();
                match Blob::read(f, *packed) {
                    Ok(data) => {
                        scan(&data, name, rep, &inner, depth + 1);
                        if (data.len() as u64) < size {
                            rep.unread(&inner, "it is damaged or packed in an unknown way");
                        }
                    }
                    Err(e) => rep.unread(&inner, &e.to_string()),
                }
            }
        }
    }
    // What stands before the archive and after it.
    let first = all.iter().map(|x| x.3 as usize).min().unwrap_or(0);
    let end = memchr::memmem::rfind(d, b"PK\x05\x06").unwrap_or(d.len());
    let end = end + 22 + d.get(end + 20..end + 22).map_or(0, |n| n[0] as usize + n[1] as usize * 256);
    for (rest, what) in [(d.get(..first), "before"), (d.get(end..), "after")] {
        if let Some(rest) = rest.filter(|x| !x.is_empty()) {
            scan(rest, "", rep, &format!("{at} ({what} the archive)"), depth + 1);
        }
    }
    Some(())
}

fn tar(d: &[u8], rep: &mut Report, at: &str, depth: usize) -> Option<()> {
    let mut t = tar::Archive::new(Cursor::new(d));
    t.set_ignore_zeros(true); // archives one after another
    for f in t.entries().ok()? {
        if rep.full() {
            break;
        }
        let mut f = f.ok()?;
        let name = String::from_utf8_lossy(&f.path_bytes()).into_owned();
        let inner = format!("{at}!{name}");
        rep.text(&name, &inner);
        // tar writes down the account that made it. Only your own counts: tools and others put theirs there too.
        let mut more = vec![];
        for x in [f.header().username_bytes(), f.header().groupname_bytes()].into_iter().flatten() {
            let who = String::from_utf8_lossy(x).into_owned();
            let own = &rep.rules.own_user;
            if !own.is_empty()
                && who.to_lowercase() == *own
                && rep.rules.user(&who, true)
                && !rep.rules.is_allowed(&who)
            {
                rep.add(&format!("{at} (owner of the files)"), "user name", who.clone());
            }
            more.push(who);
        }
        more.extend(f.link_name_bytes().map(|x| String::from_utf8_lossy(&x).into_owned()));
        if let Ok(Some(x)) = f.pax_extensions() {
            more.extend(x.flatten().map(|x| String::from_utf8_lossy(x.value_bytes()).into_owned()));
        }
        rep.text(&more.join("\n"), &format!("{inner} (header)"));
        if f.header().entry_type().is_file() {
            let size = f.size();
            match Blob::read(&mut f, size) {
                Ok(data) => scan(&data, &name, rep, &inner, depth + 1),
                Err(e) => rep.unread(&inner, &e.to_string()),
            }
        }
    }
    Some(())
}

/// Compressed streams of one kind, one after another, as pbzip2 and bgzip write them.
struct Packed<'a> {
    rest: &'a [u8],
    now: Option<Stream<'a>>,
    began: &'a [u8],
    /// Bytes unpacked from the stream that is read now.
    given: usize,
    broken: bool,
}
enum Stream<'a> {
    Gz(flate2::bufread::GzDecoder<&'a [u8]>),
    Zlib(flate2::bufread::ZlibDecoder<&'a [u8]>),
    Bz(bzip2::bufread::BzDecoder<&'a [u8]>),
    Xz(Box<lzma_rust2::XzReader<&'a [u8]>>),
    Lzma(Box<lzma_rust2::LzmaReader<&'a [u8]>>),
}

impl<'a> Stream<'a> {
    fn new(d: &'a [u8]) -> Option<Stream<'a>> {
        Some(match d {
            [0x1f, 0x8b, ..] => Stream::Gz(flate2::bufread::GzDecoder::new(d)),
            [b'x', 1 | 0x5e | 0x9c | 0xda, ..] => Stream::Zlib(flate2::bufread::ZlibDecoder::new(d)),
            [b'B', b'Z', b'h', ..] => Stream::Bz(bzip2::bufread::BzDecoder::new(d)),
            [0xfd, b'7', b'z', b'X', b'Z', ..] => Stream::Xz(Box::new(lzma_rust2::XzReader::new(d, false))),
            [0x5d, 0, 0, ..] => Stream::Lzma(Box::new(lzma_rust2::LzmaReader::new_mem_limit(d, 1 << 20, None).ok()?)),
            _ => return None,
        })
    }
    fn rest(self) -> &'a [u8] {
        match self {
            Stream::Gz(x) => x.into_inner(),
            Stream::Zlib(x) => x.into_inner(),
            Stream::Bz(x) => x.into_inner(),
            Stream::Xz(x) => x.into_inner(),
            Stream::Lzma(x) => x.into_inner(),
        }
    }
}

impl Read for Packed<'_> {
    fn read(&mut self, to: &mut [u8]) -> io::Result<usize> {
        while !self.broken && !to.is_empty() {
            let Some(now) = &mut self.now else {
                self.now = Stream::new(self.rest);
                (self.began, self.given) = (self.rest, 0);
                if self.now.is_none() {
                    break;
                }
                continue;
            };
            let n = match now {
                Stream::Gz(x) => x.read(to),
                Stream::Zlib(x) => x.read(to),
                Stream::Bz(x) => x.read(to),
                Stream::Xz(x) => x.read(to),
                Stream::Lzma(x) => x.read(to),
            };
            match n {
                Ok(0) => self.rest = self.now.take().unwrap().rest(),
                Ok(n) => {
                    self.given += n;
                    return Ok(n);
                }
                // What follows a good stream need not be one.
                Err(_) => {
                    self.broken = self.given > 0 || self.began.len() == self.rest.len();
                    self.rest = self.began;
                    break;
                }
            }
        }
        Ok(0)
    }
}

fn scan(d: &[u8], name: &str, rep: &mut Report, at: &str, depth: usize) {
    let head = &d[..d.len().min(8192)];
    let base = name.rsplit(['/', '\\']).next().unwrap_or("").to_lowercase();
    if base.ends_with(".safetensors") && safetensors(d, rep, at) {
        return;
    }
    if depth < DEEP {
        if head.starts_with(b"PK\x03\x04") {
            if zip(d, rep, at, depth).is_some() {
                return;
            }
            rep.unread(at, "a damaged zip archive");
        }
        if head.get(257..262) == Some(b"ustar") && tar(d, rep, at, depth).is_some() {
            return;
        }
        if Stream::new(d).is_some() {
            let mut p = Packed { rest: d, now: None, began: d, given: 0, broken: false };
            let inner = format!("{at}{}", if d[0] == 0x1f { "!gz" } else { "" });
            match Blob::read(&mut p, d.len() as u64) {
                Ok(data) if !data.is_empty() => {
                    scan(&data, base.strip_suffix(".gz").unwrap_or(&base), rep, &inner, depth + 1)
                }
                Ok(_) => {}
                Err(e) => rep.unread(&inner, &e.to_string()),
            }
            if !p.broken {
                // The name of the file is in front, and anything may follow.
                binary(&d[..d.len().min(1024)], rep, at);
                if !p.rest.is_empty() {
                    scan(p.rest, "", rep, &format!("{at} (after the packed data)"), depth + 1);
                }
                return;
            }
        }
    } else if [&b"PK\x03\x04"[..], b"\x1f\x8b\x08", b"BZh", b"\xfd7zXZ"].iter().any(|x| head.starts_with(x)) {
        rep.unread(at, "it is packed too many times over");
    }
    if head.starts_with(b"\x93NUMPY") && npy(d, rep, at).is_some() {
        return;
    }
    if head.starts_with(b"GGUF") && gguf(d, rep, at).is_some() {
        return;
    }
    if matches!(head, [0x80, 2..=5, ..]) {
        let (end, done) = pickle(d, rep, at, false);
        // A small one is also read as plain bytes: a damaged pickle may end early without an error.
        if !done || end <= 64 << 20 {
            binary(d, rep, at);
        }
        return;
    }
    if base.ends_with(".onnx")
        && let Some(all) = fields(d)
    {
        return protobuf(all, rep, at, 0);
    }
    if [&b"\x89PNG"[..], b"RIFF", b"II*\0", b"MM\0*", b"\xff\xd8\xff"].iter().any(|x| head.starts_with(x)) {
        image(d, rep, at);
        return binary(d, rep, at);
    }
    if base == "wandb-metadata.json" {
        wandb(d, rep, at);
    }
    if head.starts_with(b"\xff\xfe") || head.starts_with(b"\xfe\xff") {
        stream(d, rep, at, As::Utf16 { big: head[0] == 0xfe }, false);
        return binary(d, rep, at); // weights may begin with these two bytes by chance
    }
    if head.contains(&0) {
        return binary(d, rep, at);
    }
    if matches!(head.first(), Some(b'(' | b'c' | b']' | b'}' | b')' | b'V' | b'I')) && d.last() == Some(&b'.') {
        // Pickle protocols 0 and 1 have no signature. Text stops being a pickle within a few bytes.
        pickle(d, rep, at, true);
    }
    // An old one-byte encoding: read as Latin-1, its letters stay letters.
    let how = match std::str::from_utf8(head) {
        Err(e) if e.error_len().is_some() || head.len() == d.len() => As::Latin1,
        _ => As::Utf8,
    };
    stream(d, rep, at, how, VOCAB.contains(&base.as_str()));
}

// ---------------------------------------------------------------- one file, many files

fn judge_name(name: &str, rep: &mut Report) {
    let posix = name.replace('\\', "/");
    let secret = rx!(
        Regex,
        r"(?i)(?:^|/)\.env(?:\.[\w-]+)?$|\.(?:key|pem|p12|pfx)$|(?:^|/)id_(?:rsa|ed25519|ecdsa)$|(?:^|/)\.keys/|(?:^|/)(?:\.netrc|_netrc|\.pypirc|\.git-credentials|kaggle\.json|credentials\.json|kubeconfig)$"
    );
    if secret.is_match(&posix) && !rx!(Regex, r"(?i)\.env\.(?:example|sample|template)$").is_match(&posix) {
        rep.add("", "secret file", "this file name is never published".into());
    }
    rep.text_as(&posix, " (file name)", How { no_keys: true, ..How::default() });
    if let Some(c) = rx!(Regex, r"tfevents\.\d+\.([^/]+?)\.\d+(?:\.\d+)?(?:\.v2)?$").captures(&posix) {
        let r = rep.rules;
        if !r.host.is_empty() && c[1].to_lowercase() == r.host.to_lowercase() && !r.is_allowed(&r.host) {
            rep.add(" (file name)", "computer name", c[1].into());
        }
    }
}

/// For a name whose content was read under another one.
pub fn scan_name(rules: &Rules, name: &str) -> Vec<String> {
    let mut rep = Report::new(rules, name);
    judge_name(name, &mut rep);
    rep.items
}

pub fn scan_bytes(rules: &Rules, data: &[u8], name: &str) -> Vec<String> {
    let mut rep = Report::new(rules, name);
    judge_name(name, &mut rep);
    let run = AssertUnwindSafe(|| scan(data, &name.replace('\\', "/"), &mut rep, "", 0));
    if catch_unwind(run).is_err() {
        let report = "please report it: https://github.com/n00b-labs/hf-guard/issues";
        rep.items.push(format!("{name}: not checked: the check stopped on this file, {report}"));
    }
    rep.items
}

/// Files that were clean before: a hash of each one's path, size and times, and of the rules. ~/.hf-guard/clean
struct Clean {
    rules: String,
    known: HashSet<String>,
}
/// A smaller file is read again faster than it is looked up.
const REMEMBER: u64 = 16 << 20;

pub fn sha(data: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    Sha256::digest(data).iter().take(16).map(|b| format!("{b:02x}")).collect()
}

impl Clean {
    fn load(r: &Rules) -> io::Result<Clean> {
        use sha2::{Digest, Sha256};
        let me = Sha256::digest(&*Blob::open(&std::env::current_exe()?)?);
        let deny: Vec<&str> = r.deny.iter().map(|x| &x.text[..]).collect();
        let rules = format!("{:?}", (me.to_vec(), &r.allow, deny, &r.own_user, &r.host, &r.drives));
        let known = std::fs::read_to_string(rules::home().join("clean")).unwrap_or_default();
        Ok(Clean { rules, known: known.lines().map(String::from).collect() })
    }

    fn mark(&self, path: &Path, name: &str, m: &std::fs::Metadata) -> Option<String> {
        let all = (&self.rules, path, name, m.len(), m.modified().ok()?, m.created().ok());
        Some(sha(format!("{all:?}").as_bytes()))
    }
}

fn remember(marks: &[String]) -> io::Result<()> {
    let path = rules::home().join("clean");
    std::fs::create_dir_all(rules::home())?;
    let full = std::fs::metadata(&path).is_ok_and(|m| m.len() > 1 << 20);
    let mut f = File::options().create(true).append(!full).write(true).truncate(full).open(path)?;
    f.write_all(marks.iter().flat_map(|m| [m, "\n"]).collect::<String>().as_bytes())
}

/// Findings for (path, name) pairs, in their order.
pub fn scan_files(rules: &Rules, files: &[(PathBuf, String)]) -> Result<Vec<String>, String> {
    let clean: OnceLock<Option<Clean>> = OnceLock::new();
    let one = |(path, name): &(PathBuf, String)| -> io::Result<(Vec<String>, Option<String>)> {
        let path = std::path::absolute(path)?;
        let m = std::fs::metadata(&path)?;
        let mut mark = None;
        if m.len() >= REMEMBER
            && let Some(clean) = clean.get_or_init(|| Clean::load(rules).ok())
        {
            mark = clean.mark(&path, name, &m);
            if mark.as_ref().is_some_and(|x| clean.known.contains(x)) {
                return Ok((vec![], None));
            }
        }
        let found = scan_bytes(rules, &Blob::open(&path)?, name);
        // As in git: a file changed this very moment may change again without a new time.
        let now = std::fs::metadata(&path)?;
        let old = |t: SystemTime| SystemTime::now().duration_since(t).is_ok_and(|d| d > Duration::from_secs(2));
        let same = now.len() == m.len() && now.modified().ok() == m.modified().ok() && now.modified().is_ok_and(old);
        Ok((found.clone(), mark.filter(|_| found.is_empty() && same)))
    };
    let all: Vec<_> = files.par_iter().map(|x| one(x).map_err(|e| format!("{}: {e}", x.0.display()))).collect();
    let (mut out, mut marks) = (vec![], vec![]);
    for x in all {
        let (found, mark) = x?;
        out.extend(found);
        marks.extend(mark);
    }
    if !marks.is_empty() {
        let _ = remember(&marks); // only slower next time
    }
    Ok(out)
}

/// Every file under a folder, without .git, with its name inside.
pub fn walk(top: &Path) -> io::Result<Vec<(PathBuf, String)>> {
    if top.is_file() {
        return Ok(vec![(top.into(), top.file_name().unwrap_or_default().to_string_lossy().into())]);
    }
    let (mut out, mut todo) = (vec![], vec![top.to_path_buf()]);
    while let Some(folder) = todo.pop() {
        for x in std::fs::read_dir(folder)? {
            let x = x?;
            let path = x.path();
            if x.file_type()?.is_dir() {
                if x.file_name() != ".git" {
                    todo.push(path);
                }
            } else if path.is_file() {
                let name = path.strip_prefix(top).unwrap_or(&path).to_string_lossy().replace('\\', "/");
                out.push((path, name));
            }
        }
    }
    out.sort();
    Ok(out)
}
