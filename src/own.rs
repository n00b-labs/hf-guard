//! deny.txt: one entry, every way to write it.
//!
//! As in gitleaks and ripgrep, a cheap search goes first: each entry has anchors, short literals of which one must be in
//! the text (or, for phones, among its digits) before the entry's own pattern runs.
use crate::rules::{Out, before, rx};
use memchr::memmem;
use regex::{Regex, RegexBuilder, escape};
use std::borrow::Cow;
use std::sync::OnceLock;
use unicode_normalization::UnicodeNormalization;

/// A pattern that is compiled when first needed: most uploads have no anchor in them.
struct Lazy(String, OnceLock<Regex>);
impl Lazy {
    fn new(p: String) -> Lazy {
        Lazy(p, OnceLock::new())
    }
    fn get(&self) -> &Regex {
        self.1.get_or_init(|| RegexBuilder::new(&self.0).size_limit(64 << 20).build().unwrap())
    }
}

enum Kind {
    Word { rx: Lazy, letter_first: bool, digit_first: bool, digit_last: bool },
    Mail(Lazy),
    Phone { written: String, parts: Vec<(String, Lazy, Lazy)> },
}

pub struct Own {
    pub text: String,
    pub what: &'static str,
    kind: Kind,
    anchors: Vec<String>,
}

const UNSEEN: [char; 6] = ['\u{ad}', '\u{200b}', '\u{200c}', '\u{200d}', '\u{2060}', '\u{feff}'];

/// JSON escapes read, invisible characters dropped, letters with accents joined as file names of macOS need.
pub fn clean(text: &str) -> Cow<'_, str> {
    let mut text = Cow::Borrowed(text);
    if memmem::find(text.as_bytes(), b"\\u").is_some() {
        let new = rx!(Regex, r"\\u([0-9a-fA-F]{4})").replace_all(&text, |c: &regex::Captures| {
            match char::from_u32(u32::from_str_radix(&c[1], 16).unwrap()) {
                Some(x) if x >= ' ' => x.to_string(),
                _ => c[0].to_string(),
            }
        });
        text = Cow::Owned(new.into_owned());
    }
    if text.is_ascii() {
        return text;
    }
    let b = text.as_bytes();
    let has = |c: &char| memmem::find(b, c.encode_utf8(&mut [0; 4]).as_bytes()).is_some();
    let unseen = UNSEEN.iter().any(has);
    let accents = memchr::memchr2_iter(0xcc, 0xcd, b).any(|i| b[i] == 0xcc || b.get(i + 1).is_some_and(|x| *x < 0xb0));
    if unseen {
        text = Cow::Owned(text.replace(UNSEEN, ""));
    }
    if accents {
        text = Cow::Owned(text.nfc().collect());
    }
    text
}

pub fn lower(text: &str) -> String {
    if text.is_ascii() { text.to_ascii_lowercase() } else { text.to_lowercase() }
}

/// Leads from places in lower(text) back to the text: some letters get longer or shorter, as the Turkish İ.
pub struct Unlower<'a> {
    text: &'a str,
    lower: usize,
    at: usize,
}
impl<'a> Unlower<'a> {
    pub fn new(text: &'a str) -> Unlower<'a> {
        Unlower { text, lower: 0, at: 0 }
    }

    /// Goes on from the last place, for hits come in order.
    pub fn of(&mut self, place: usize) -> usize {
        if place < self.lower {
            (self.lower, self.at) = (0, 0);
        }
        for c in self.text[self.at..].chars() {
            let n: usize = c.to_lowercase().map(char::len_utf8).sum();
            if self.lower + n > place {
                break;
            }
            self.lower += n;
            self.at += c.len_utf8();
        }
        self.at
    }
}

fn hex(b: &[u8]) -> bool {
    b.iter().all(u8::is_ascii_hexdigit)
}

/// No letter or digit in front, unless it ends an escape: %20ivan, =3Civan.
fn starts(t: &str, i: usize) -> bool {
    let b = t.as_bytes();
    !before(b, i, false).is_some_and(char::is_alphanumeric)
        || (i >= 3 && matches!(b[i - 3], b'%' | b'=') && hex(&b[i - 2..i]))
        || (i >= 4 && &b[i - 4..i - 2] == b"\\x" && hex(&b[i - 2..i]))
        || (i >= 6 && &b[i - 6..i - 4] == b"\\u" && hex(&b[i - 4..i]))
}

// Case endings of Russian and Ukrainian names, and the last letters they replace.
const ENDINGS: &str = "(?:ами|ями|ыми|ими|ого|его|ому|ему|ові|еві|єві|ої|ій|ая|яя|ое|ый|ий|ой|ей|ею|ою|ую|юю|ом|ем|єм|ым|им|їм|\
                       ых|их|ах|ях|ам|ям|а|я|у|ю|ы|и|і|ї|е|є|о|ь|й)?";
const JOIN: &str = r"(?:[\s_\-+.,/\x{2010}-\x{2015}]|&nbsp;|%20|\\[nrt])";
// Instead of a look ahead: the character after is part of the match, and not of its first group.
const NO_WORD_AFTER: &str = r"(?:[\W_]|\z)";

fn word_entry(entry: &str) -> (Kind, Vec<String>) {
    let low = entry.to_lowercase();
    let mut parts: Vec<String> =
        rx!(Regex, r"[\s_\-]+").split(&low.replace('ё', "е")).filter(|x| !x.is_empty()).map(String::from).collect();
    if parts.is_empty() || !entry.chars().any(char::is_alphabetic) {
        parts = vec![low]; // a date, an address of a network: as it is written
    }
    let (mut shapes, mut anchor) = (vec![], String::new());
    for part in &parts {
        let name = part.chars().count() > 3 && rx!(Regex, "^[а-яіїєґ']+$").is_match(part);
        let stem = if name {
            rx!(Regex, "(?:ый|ий|ой|ая|яя|[аяеєоіїиыьй])$").replace(part, "")
        } else {
            Cow::from(part)
        };
        shapes.push(escape(&stem).replace('е', "[её]") + if name { ENDINGS } else { "" });
        for x in stem.split('е') {
            if x.chars().count() > anchor.chars().count() {
                anchor = x.to_string();
            }
        }
    }
    // "ab" for "a-b" would be found everywhere, so short entries keep something between their parts.
    let long = parts.iter().map(|x| x.chars().count()).sum::<usize>() >= 8;
    let join = format!("{JOIN}{}", if long { "{0,4}" } else { "{1,4}" });
    let mut orders = vec![shapes.clone()];
    if matches!(shapes.len(), 2 | 3) && entry.contains(char::is_whitespace) && !entry.contains(char::is_numeric) {
        for k in [shapes.len() - 1, 1] {
            shapes.rotate_left(k); // Petrov, Ivan
            if !orders.contains(&shapes) {
                orders.push(shapes.clone());
            }
            shapes = orders[0].clone();
        }
    }
    let (first, last) = (entry.chars().next().unwrap(), entry.chars().last().unwrap());
    let all: Vec<String> = orders.iter().map(|x| x.join(&join)).collect();
    let rx = Lazy::new(format!("({}){}", all.join("|"), if last.is_alphanumeric() { NO_WORD_AFTER } else { "" }));
    let kind = Kind::Word {
        rx,
        letter_first: first.is_alphanumeric(),
        digit_first: first.is_numeric(),
        digit_last: last.is_numeric(),
    };
    (kind, vec![anchor])
}

// Domains of one mailbox, and what does not count in its names: the rules of email-normalize (BSD-3-Clause, Gavin M. Roy)
// and validator.js (MIT, Chris O'Hara).
const MAILBOXES: [(&[&str], &str); 4] = [
    (&["gmail.com", "googlemail.com"], "."),
    (&["icloud.com", "me.com", "mac.com"], ""),
    (&["yandex.ru", "yandex.ua", "yandex.kz", "yandex.com", "yandex.by", "ya.ru"], ""),
    (&["proton.me", "protonmail.com", "protonmail.ch", "pm.me"], ".-_"), // as users report, not in Proton's own help
];
const AT: &str = r"(?:\s{0,3}[@\x{ff20}]\s{0,3}|%(?:25)?40|=40|&#0{0,3}64;|&#x0{0,3}40;|&commat;|\\x40|[_-]at[_-]|\s{0,3}[\[({<]\s{0,3}(?:at|@)\s{0,3}[\])}>]\s{0,3}|\s{1,3}at\s{1,3})";
const DOT: &str = r"(?:\.|%2e|\s{0,3}[\[({<]\s{0,3}(?:dot|\.)\s{0,3}[\])}>]\s{0,3}|\s{1,3}dot\s{1,3})";

fn mail_entry(address: &str) -> (Kind, Vec<String>) {
    let low = address.to_lowercase();
    let (name, domain) = low.rsplit_once('@').unwrap();
    let own = [domain];
    let (domains, ignored) = MAILBOXES.iter().find(|x| x.0.contains(&domain)).copied().unwrap_or((&own, ""));
    let name = name.split('+').next().filter(|x| !x.is_empty()).unwrap_or(name);
    let letter = |c: char| escape(&c.to_string());
    let name: String = if !ignored.is_empty() {
        let set = escape(ignored);
        let letters: Vec<String> = name.chars().filter(|c| !ignored.contains(*c)).map(letter).collect();
        letters.join(&format!("(?:{DOT}|[{set}]){{0,4}}")) + &format!("[{set}]{{0,4}}")
    } else if domains.contains(&"ya.ru") {
        name.chars().map(|c| if ".-".contains(c) { format!("(?:{DOT}|-)") } else { letter(c) }).collect()
    } else {
        name.chars().map(|c| if c == '.' { DOT.into() } else { letter(c) }).collect()
    };
    let mut spellings: Vec<String> = domains.iter().map(|x| x.to_string()).collect();
    if let Ok(x) = idna::domain_to_ascii(domain) {
        spellings.push(x);
    }
    spellings.sort();
    spellings.dedup();
    // At Yahoo a tag follows a dash.
    let dash = if rx!(Regex, r"^(?:yahoo\.[a-z.]+|ymail\.com|rocketmail\.com)$").is_match(domain) { "|-" } else { "" };
    let ends: Vec<String> = spellings.iter().map(|d| d.split('.').map(escape).collect::<Vec<_>>().join(DOT)).collect();
    let p = format!(r#"({name}(?:(?:\+|%2b|=2b{dash})[^\s@"<>]{{0,64}})?{AT}(?:{}))(?:[^a-z0-9]|\z)"#, ends.join("|"));
    let anchors = spellings.iter().map(|d| d.split('.').max_by_key(|x| x.len()).unwrap().to_string()).collect();
    (Kind::Mail(Lazy::new(p)), anchors)
}

// Calling codes of all countries and the digits dialled before a number at home, where that is not 0: as in Google's
// libphonenumber, which tests/test_people.py compares with. No code is the beginning of another.
const CALLING: &str = "1 7 20 27 30 31 32 33 34 36 39 40 41 43 44 45 46 47 48 49 51 52 53 54 55 56 57 58 60 61 62 63 64 65 66 \
81 82 84 86 90 91 92 93 94 95 98 211 212 213 216 218 220 221 222 223 224 225 226 227 228 229 230 231 232 233 234 235 236 \
237 238 239 240 241 242 243 244 245 246 247 248 249 250 251 252 253 254 255 256 257 258 260 261 262 263 264 265 266 267 \
268 269 290 291 297 298 299 350 351 352 353 354 355 356 357 358 359 370 371 372 373 374 375 376 377 378 379 380 381 382 \
383 385 386 387 389 420 421 423 500 501 502 503 504 505 506 507 508 509 590 591 592 593 594 595 596 597 598 599 670 672 \
673 674 675 676 677 678 679 680 681 682 683 685 686 687 688 689 690 691 692 850 852 853 855 856 880 886 960 961 962 963 \
964 965 966 967 968 970 971 972 973 974 975 976 977 992 993 994 995 996 998";
const GAP: &str = r"(?:[\s().\-/\x{2010}-\x{2015}]|&nbsp;|&#160;|%20|=\r?\n){0,4}";
const ABROAD: &str = r"(?:\+|%2b|=2b|00|0011|011|010|8[ ~-]?10)";

fn digits(x: &str) -> String {
    x.chars().filter(char::is_ascii_digit).collect()
}

fn country(number: &str) -> Option<&'static str> {
    CALLING.split(' ').find(|c| number.starts_with(c))
}

/// (number inside the country, calling code): +49 (0)151..., 0049151..., 0151... and 49151... are one.
fn phone_readings(entry: &str) -> Vec<(String, Option<&'static str>)> {
    let digits = digits(entry);
    let mut out: Vec<(String, Option<&str>)> = vec![];
    let abroad = if entry.starts_with('+') {
        Some(&digits[..])
    } else {
        let prefixes = [("0011", 13), ("00", 9), ("011", 13), ("810", 13)];
        prefixes
            .iter()
            .find(|(p, least)| digits.starts_with(p) && digits.len() >= *least)
            .map(|(p, _)| &digits[p.len()..])
    };
    if let Some(x) = abroad.filter(|x| !x.is_empty()) {
        let code = country(x);
        let mut number = &x[code.unwrap_or("").len()..];
        if rx!(Regex, r"\(\s*0\s*\)").is_match(entry) {
            number = number.strip_prefix('0').unwrap_or(number);
        }
        out.push((number.into(), code));
    }
    if !entry.starts_with('+') && !digits.starts_with("00") {
        out.push((digits.strip_prefix('0').unwrap_or(&digits).into(), None));
        for (prefix, lengths, code) in
            [("06", &[10, 11][..], "36"), ("8", &[11], "7"), ("80", &[11], "375"), ("8", &[9], "993")]
        {
            if digits.starts_with(prefix) && lengths.contains(&digits.len()) && digits.as_bytes()[prefix.len()] != b'0'
            {
                out.push((digits[prefix.len()..].into(), Some(code)));
            }
        }
        if let Some(code) = country(&digits).filter(|_| digits.len() >= 11 && !digits.starts_with('0')) {
            out.push((digits[code.len()..].into(), Some(code)));
        }
    }
    // Argentine mobiles: +54 9 <area> <number> abroad, 0 <area> 15 <number> at home.
    for (number, code) in out.clone() {
        for k in 2..5 {
            if code == Some("54") && number.starts_with('9') && number.len() == 11 {
                out.push((format!("{}15{}", &number[1..1 + k], &number[1 + k..]), code));
            } else if code.is_none() && number.len() == 12 && &number[k..k + 2] == "15" {
                out.push((format!("9{}{}", &number[..k], &number[k + 2..]), Some("54")));
            }
        }
    }
    out
}

fn spaced(number: &str) -> String {
    number.chars().map(String::from).collect::<Vec<_>>().join(GAP)
}

fn phone_entry(entry: &str) -> (Kind, Vec<String>) {
    let mut parts = vec![];
    for (number, code) in phone_readings(entry) {
        if number.len() < if code.is_some() { 4 } else { 6 } {
            continue;
        }
        let trunk = match code {
            None => "(?:0|06|8|80|1)".to_string(),
            Some("1" | "692") => "1".into(),
            Some("7" | "993") => "8".into(),
            Some("36") => "06".into(),
            Some("370") => "[08]".into(),
            Some("375") => format!("8{GAP}0?"),
            Some(_) => "0".into(),
        };
        let codes = code.map_or_else(|| CALLING.replace(' ', "|"), spaced);
        let near = GAP.replacen('.', "", 1);
        // In front of all that: no digit, nor a digit and a point.
        let front = format!(
            r"(?:\A|[^\d.,]|(?:\A|[^\d])[.,])(?:{ABROAD}?{GAP}(?:{codes}){GAP}(?:\(?{trunk}\)?)?{GAP}|\(?{trunk}\)?{near})\z"
        );
        parts.push((number.clone(), Lazy::new(format!("({}){NO_WORD_AFTER}", spaced(&number))), Lazy::new(front)));
    }
    let mut anchors: Vec<String> = parts.iter().map(|x| x.0.clone()).collect();
    anchors.sort();
    anchors.dedup();
    (Kind::Phone { written: digits(entry), parts }, anchors)
}

/// What people put around an entry is not part of it: a comment, brackets, a comma, "tel:".
pub fn entries(lines: &[String]) -> Vec<String> {
    let around = |c: char| " \t,;\"'".contains(c);
    let mut out = vec![];
    for line in lines {
        let line = rx!(Regex, r"\s#.*$").replace(line, "");
        let line = clean(&line);
        let line = line.trim_matches(around);
        let both = rx!(Regex, r"^(.*?)<([^<>\s]+@[^<>\s]+)>$").captures(line);
        let some = both.map_or(vec![line], |c| vec![c.get(1).unwrap().as_str(), c.get(2).unwrap().as_str()]);
        for x in some {
            let x = rx!(Regex, r"(?i)^(?:mailto|e-?mail|tel|phone)\s*:\s*").replace(x, "");
            let x = x.trim_matches(around);
            if !x.is_empty() {
                out.push(x.to_string());
            }
        }
    }
    out
}

fn digit_mark_before(b: &[u8], i: usize) -> bool {
    i >= 2 && matches!(b[i - 1], b'.' | b',') && b[i - 2].is_ascii_digit()
}

impl Own {
    pub fn new(entry: &str, what: &'static str) -> Own {
        let (kind, anchors) = if rx!(Regex, r"^[^\s@]+@[^\s@]+\.[^\s@.]+$").is_match(entry) && entry.len() <= 320 {
            mail_entry(entry)
        } else if rx!(Regex, r"^\+?[0-9\s()./-]+$").is_match(entry)
            && (7..=18).contains(&digits(entry).len())
            // An address of a network, a date.
            && !rx!(Regex, r"^(?:\d{1,3}(?:\.\d{1,3}){3}|\d{4}-\d\d-\d\d)$").is_match(entry)
        {
            phone_entry(entry)
        } else {
            return Own::word(entry, what);
        };
        Own { text: entry.into(), what, kind, anchors }
    }

    pub fn word(entry: &str, what: &'static str) -> Own {
        let (kind, anchors) = word_entry(entry);
        Own { text: entry.into(), what, kind, anchors }
    }

    /// Where the entry is in lower-cased text; `each` says whether to go on.
    fn places(&self, t: &str, each: &mut dyn FnMut(usize) -> bool) -> bool {
        let b = t.as_bytes();
        let one: [(&Lazy, usize); 1];
        let many: Vec<(&Lazy, usize)>;
        let list: &[(&Lazy, usize)] = match &self.kind {
            Kind::Word { rx, .. } | Kind::Mail(rx) => {
                one = [(rx, 0)];
                &one
            }
            Kind::Phone { parts, .. } => {
                many = parts.iter().enumerate().map(|(k, x)| (&x.1, k)).collect();
                &many
            }
        };
        for (rx, k) in list {
            let mut at = 0;
            while at <= t.len() {
                let Some(m) = rx.get().captures_at(t, at).and_then(|c| c.get(1)) else {
                    break;
                };
                let (i, j) = (m.start(), m.end());
                let good = match &self.kind {
                    Kind::Word { letter_first, digit_first, digit_last, .. } => {
                        let after =
                            matches!(b.get(j), Some(b'.' | b',')) && b.get(j + 1).is_some_and(u8::is_ascii_digit);
                        // 4711 in 0.4711
                        (!letter_first || starts(t, i))
                            && !(*digit_first && digit_mark_before(b, i))
                            && !(*digit_last && after)
                    }
                    // "not-ivan@..." is someone else, "_ivan@..._" is Markdown
                    Kind::Mail(_) => {
                        let other = i >= 2
                            && matches!(b[i - 1], b'.' | b'_' | b'+' | b'-')
                            && (b[i - 2].is_ascii_lowercase() || b[i - 2].is_ascii_digit());
                        starts(t, i) && !other
                    }
                    Kind::Phone { written, parts } => {
                        let (number, _, front) = &parts[*k];
                        let alone = starts(t, i) && !digit_mark_before(b, i);
                        // Seven digits in a row are found in any table; with a gap inside they are a phone number.
                        let known =
                            number.len() >= 9 || number == written || (j - i > number.len() && number.len() >= 7);
                        (alone && known) || {
                            let from = t[..i].char_indices().rev().nth(31).map_or(0, |x| x.0);
                            front.get().is_match(&t[from..i])
                        }
                    }
                };
                if good && !each(i) {
                    return false;
                }
                at = if good { j.max(i + 1) } else { i + 1 };
                while !t.is_char_boundary(at) && at < t.len() {
                    at += 1;
                }
            }
        }
        true
    }
}

/// t is lower-cased.
pub fn find(t: &str, own: &[Own], out: &mut Out) -> bool {
    let b = t.as_bytes();
    let mut row: Option<(Vec<u8>, bool)> = None; // all digits of the text in a row: one quick look for every phone
    let has = |h: &[u8], anchors: &[String]| anchors.iter().any(|a| memmem::find(h, a.as_bytes()).is_some());
    for x in own {
        let there = if let Kind::Phone { .. } = x.kind {
            let (digits, odd) = row.get_or_insert_with(|| {
                let odd = memmem::find(b, b"%20").is_some() || memmem::find(b, b"&#160;").is_some();
                (b.iter().copied().filter(u8::is_ascii_digit).collect(), odd)
            });
            *odd || has(digits, &x.anchors)
        } else {
            has(b, &x.anchors)
        };
        if there && !x.places(t, &mut |i| out(i, x.what, x.text.clone())) {
            return false;
        }
    }
    true
}

fn digit_row(h: &[u8]) -> impl Iterator<Item = (usize, u8)> {
    let gap = |b: &u8| matches!(b, b' ' | b'(' | b')' | b'.' | b'-' | b'/' | b'\t' | b'\r' | b'\n' | 0x80..);
    h.iter().enumerate().filter(move |(_, b)| !gap(b)).map(|(i, b)| (i, if b.is_ascii_digit() { *b } else { 0 }))
}

/// The entry is within 200 bytes of i.
fn is_around(h: &[u8], i: usize, x: &Own) -> bool {
    let near = String::from_utf8_lossy(&h[i.saturating_sub(200)..(i + 200).min(h.len())]).to_lowercase();
    !find(&near, std::slice::from_ref(x), &mut |_, _, _| false)
}

/// Around an anchor the bytes are read as UTF-8, and that text is searched.
pub fn find_binary(h: &[u8], own: &[Own], out: &mut Out) -> bool {
    let lower = h.to_ascii_lowercase();
    let mut row: Option<Vec<u8>> = None;
    for x in own {
        if let Kind::Phone { .. } = x.kind {
            // Digits with gaps between them stand in a row here; any other byte parts them.
            let row = row.get_or_insert_with(|| digit_row(h).map(|x| x.1).collect());
            for a in &x.anchors {
                let places: Vec<usize> = memmem::find_iter(row, a.as_bytes()).collect();
                if places.is_empty() {
                    continue;
                }
                let at: Vec<usize> = digit_row(h).map(|x| x.0).collect();
                if let Some(k) = places.into_iter().find(|&k| is_around(h, at[k], x))
                    && !out(at[k], x.what, x.text.clone())
                {
                    return false;
                }
            }
            continue;
        }
        let mut needles = vec![];
        for a in &x.anchors {
            needles.push(a.clone());
            if !a.is_ascii() {
                let mut c = a.chars();
                let first: String = c.next().into_iter().flat_map(char::to_uppercase).collect();
                needles.extend([a.to_uppercase(), first + c.as_str()]);
            }
        }
        'needle: for n in needles.iter().filter(|n| !n.is_empty()) {
            // The upper-case form of a mixed anchor has had its Latin letters lowered with the text.
            let n = n.to_ascii_lowercase();
            for i in memmem::find_iter(&lower, n.as_bytes()) {
                if is_around(h, i, x) {
                    if !out(i, x.what, x.text.clone()) {
                        return false;
                    }
                    break 'needle;
                }
            }
        }
    }
    true
}
