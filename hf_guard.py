"""Refuses to publish this machine's paths, secrets and git e-mail to the Hugging Face Hub.

Three entrances, one scanner:
  patch(module)              wraps huggingface_hub's uploads (called by site/sitecustomize.py)
  hf_guard.py pre-push ...   the global git hook, for remotes on huggingface.co
  hf_guard.py scan PATH...   by hand

Standard library only. Pickles are read opcode by opcode and never executed.
HF_GUARD_SKIP=1 lets one run through.
"""
import bisect
import bz2
import codecs
import functools
import hashlib
import importlib
import inspect
import io
import json
import locale
import lzma
import os
import pickletools
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
import zipfile
import zlib

CHUNK = 16 << 20
OVERLAP = 4096
IN_MEMORY = 256 << 20
PER_FILE = 5


class HfGuardError(RuntimeError):
    pass


def skipped():
    return os.environ.get("HF_GUARD_SKIP") == "1"


# ---------------------------------------------------------------- patterns

# Not a person: examples in docs, and the accounts of clouds, containers and notebooks.
PLACEHOLDERS = {
    "ubuntu", "root", "admin", "administrator", "runner", "runneradmin", "docker", "vscode", "jovyan", "ec2-user",
    "azureuser", "sagemaker-user", "studio-lab-user", "colab", "vagrant", "app", "guest", "me", "test", "all users",
    "user", "username", "user_name", "user-name", "you", "yourname", "your_name", "your-name", "yourusername",
    "your_username", "your-username", "your_user", "name", "xxx", "someone", "public", "default", "shared",
}
# Mount points that say nothing about whose machine it is.
MOUNTS = re.compile(r"(?:data|datasets?|images?|models?|storage|nfs|efs|disks?|ssd|hdd|nvme|share|shared|scratch|cache|output|"
                    r"checkpoints|workspace|volume|local|tmp)[-_]?\d*$", re.I)
SYSTEM_DIRS = {"windows", "program files", "program files (x86)", "programdata", "path", "your", "foo", "example"}
OWN_USER = os.path.basename(os.path.expanduser("~")).lower()
VOCAB = {"tokenizer.json", "vocab.json", "vocab.txt", "merges.txt", "added_tokens.json", "special_tokens_map.json"}
WEB_FILE = re.compile(r"\.(html?|jsx?|tsx?|css|php|png|jpe?g|svg)$", re.I)

# Each starts with a literal so `re` can skip quickly; what precedes it is checked in code.
_COMP = r"(?:[\w.\-+@~#]+(?: [\w.\-+()]+){1,4}(?=[\\/])|[\w.\-+@~#]+)"
_DRIVE = r":(?!//)(?<=[A-Za-z]:)([\\/]+)(" + _COMP + r")(?:([\\/]+)(" + _COMP + r")?)?"
_POSIX = r"/(home|Users|Volumes|mnt)/([\w.\-]+)"
_USERS = r":[\\/]+(?i:Users|Documents and Settings)[\\/]+([\w.\-\x80-\xff]+)"
TEXT_RE = tuple(re.compile(p) for p in (_DRIVE, _POSIX))
BIN_RE = tuple(re.compile(p, re.A) for p in (_DRIVE, _POSIX.replace(r"[\w.\-]", r"[\w.\-\x80-\xff]")))
USERS_RE = re.compile(_USERS)
# Folders of a hosted notebook: not of this machine, but they name an account, a dataset or a private folder.
_CLOUD = (("/kaggle/input/", re.compile(r"/kaggle/input/[\w.\-]+")),
          ("/content/drive/", re.compile(r"/content/drive/(?:My ?Drive|Shareddrives)/[\w.\-]+")))
# Names that Windows and macOS give a computer. TensorBoard puts them in file names, W&B in its metadata.
_HOSTS = (("DESKTOP-", re.compile(r"DESKTOP-[A-Z0-9]{7}(?!\w)")), ("LAPTOP-", re.compile(r"LAPTOP-[A-Z0-9]{8}(?!\w)")),
          ("-MacBook", re.compile(r"(?<![\w-])[\w-]{2,40}-MacBook(?:-Pro|-Air)?(?:-\d+)?(?![\w-])")))
# (literal that must be present, pattern). The literal is looked up first: it is far faster than the pattern.
KEYS = tuple((hints, re.compile(p)) for hints, p in (
    (("hf_",), r"hf_[A-Za-z0-9]{34,40}(?!\w)"),
    (("api_org_",), r"api_org_[A-Za-z0-9]{34}(?!\w)"),
    (("sk-",), r"sk-[A-Za-z0-9_-]{32,}"),
    (("AIza",), r"AIza[0-9A-Za-z_-]{35}"),
    (("GOCSPX-",), r"GOCSPX-[\w-]{28}"),
    (("xai-",), r"xai-[A-Za-z0-9]{32,}"),
    (("gsk_",), r"gsk_[A-Za-z0-9]{40,}"),
    (("r8_",), r"r8_[A-Za-z0-9]{37}(?!\w)"),
    (("ghp_", "gho_", "ghs_", "ghu_", "ghr_"), r"gh[pousr]_[A-Za-z0-9]{36}"),
    (("github_pat_",), r"github_pat_[A-Za-z0-9_]{22,}"),
    (("glpat-",), r"glpat-[\w-]{20,}"),
    (("npm_",), r"npm_[A-Za-z0-9]{36}(?!\w)"),
    (("pypi-AgE",), r"pypi-AgE[\w-]{50,}"),
    (("xox",), r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    (("hooks.slack.com",), r"hooks\.slack\.com/services/T\w{8,}/B\w{8,}/\w{20,}"),
    (("AKIA", "ASIA"), r"A[KS]IA[0-9A-Z]{16}(?!\w)"),
    (("k_live_",), r"[sr]k_live_[A-Za-z0-9]{24,}"),
    (("SG.",), r"SG\.[\w-]{22}\.[\w-]{43}"),
    ((":AA",), r"\d{8,10}:AA[\w-]{33}(?![\w-])"),
    # The next ones have no shape of their own: the name beside them decides.
    (("ANDB_API", "andb_api", "andb.login"),
     r"(?:WANDB_API_KEY|wandb_api_key|wandb\.login\(key)[\"'\\\]\s:=,]{1,12}[0-9a-f]{40}(?!\w)"),
    (("KAGGLE_K", '"key'),
     r"(?:KAGGLE_KEY[\"'\\\]\s:=,]{1,12}|\"username[^{}]{1,120}\"key\\?\"\s*:\s*\\?\")[0-9a-f]{32}(?!\w)"),
    (("PRIVATE KEY-----",), r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:[\s\"',]|\\[nr]|[\w-]+: [^\n\\]*(?=[\n\\]))*[A-Za-z0-9+/=]{40}"),
    (("://",), r"(?<=://)[^\s:/@\"'<>{}$]{1,64}:(?!(?:password|pass|passwd|pwd|secret|token|x+|\*+)@)"
               r"[^\s@/\"'<>{}$]{3,128}@[\w.-]+"),
))
HF_KEY = KEYS[:1]
# One absent character rules out every key that needs it: a table of numbers has no "_" at all.
_GATES = tuple((c, tuple(k for k in KEYS if next((c for c in "_-:" if all(c in h for h in k[0])), "") == c)) for c in "_-:") \
    + (("", tuple(k for k in KEYS if not any(all(c in h for h in k[0]) for c in "_-:"))),)
SECRET_NAME = re.compile(r"(^|/)\.env(\.[\w-]+)?$|\.(key|pem|p12|pfx)$|(^|/)id_(rsa|ed25519|ecdsa)$|(^|/)\.keys/"
                         r"|(^|/)(\.netrc|_netrc|\.pypirc|\.git-credentials|kaggle\.json|credentials\.json|kubeconfig)$",
                         re.I)
SAMPLE_ENV = re.compile(r"\.env\.(example|sample|template)$", re.I)


LISTS = ("allow.txt", "deny.txt")
HOME = os.environ.get("HF_GUARD_HOME") or os.path.join(os.path.expanduser("~"), ".hf-guard")


def create_lists():
    """Puts the commented examples where your own entries go. A file that is there is never touched."""
    os.makedirs(HOME, exist_ok=True)
    for name in LISTS:
        if not os.path.exists(os.path.join(HOME, name)):
            shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", name),
                            os.path.join(HOME, name))


def _word_list(name):
    """allow.txt: texts that are fine. deny.txt: your own words. One per line."""
    try:
        with open(os.path.join(HOME, name), "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return []
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:  # saved by an old editor
        text = data.decode(locale.getpreferredencoding(False), "replace")
    # An old PowerShell appends two bytes a letter to any file.
    lines = [x.strip() for x in text.replace("\0", "").splitlines()]
    return [x for x in lines if x and not x.startswith("#")]


def _plain(text):
    return re.sub(r"[\\/]+", "/", text).lower()


ALLOW = _word_list("allow.txt")
_ALLOWED = tuple(re.compile(re.escape(_plain(a)) + ("" if a[-1:] in "\\/" else r"(?!\w)")) for a in ALLOW)


def _allowed(found):
    """An entry covers what starts with it: a folder and all inside it. A word further on in the line does not count."""
    return bool(_ALLOWED) and any(rx.match(_plain(found)) for rx in _ALLOWED)




@functools.lru_cache(maxsize=4096)
def _exists(letter, comp):
    """The folder is on this machine: the strongest sign that a path is ours."""
    return os.name == "nt" and os.path.exists("%s:\\%s" % (letter, comp))


@functools.lru_cache(maxsize=1)
def _msys_patterns():
    """/d/folder/..., one pattern per drive of this machine: a literal start is what makes it fast."""
    drives = [c for c in "abcdefghijklmnopqrstuvwxyz" if c == "c" or _exists(c, "")]
    return tuple(re.compile(r"/(%s|%s)/([\w.\-]{2,})/([\w.\-]+)?" % (c, c.upper())) for c in drives)


def _is_word(ch):
    return ch.isascii() and (ch.isalnum() or ch == "_") if hasattr(ch, "isascii") else ch.isalnum()


# "\n" written out in JSON or source code, or a colour code of a terminal: the text after it starts afresh.
_FRESH = re.compile(r"(?:\\[nrt]|(?:\x1b|\\u001b|\\x1b|\\033)\[[\d;]*m)$", re.I)


def _before(text, i):
    """The character in front of i, or "" where a new piece of text starts."""
    ch = text[i - 1:i] if i else ""
    return "" if ch and ch in "nrtmNRTM" and _FRESH.search(text[max(0, i - 24):i]) else ch


# ---------------------------------------------------------------- deny.txt: one entry, every way to write it
#
# As in gitleaks and ripgrep, a cheap search goes first: each entry has anchors, short literals of which one must be in
# the text (or, for phones, among its digits) before the entry's own pattern runs.

_UNSEEN = "\u00ad\u200b\u200c\u200d\u2060\ufeff"
_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_COMBINING = re.compile("[\u0300-\u036f]")


def _unescape(m):
    code = int(m.group(1), 16)
    return m.group(0) if code < 32 or 0xD800 <= code < 0xE000 else chr(code)


def _clean(text):
    """JSON escapes read, invisible characters dropped, letters with accents joined as file names of macOS need."""
    if "\\u" in text:
        text = _ESCAPE.sub(_unescape, text)
    if not text.isascii():
        for c in _UNSEEN:
            if c in text:
                text = text.replace(c, "")
        if _COMBINING.search(text):
            text = unicodedata.normalize("NFC", text)
    return text


def _starts(text, i):
    """No letter or digit in front, unless it ends an escape: %20ivan, =3Civan."""
    return not _before(text, i).isalnum() or bool(
        re.search(r"(?:[%=][0-9A-Fa-f]{2}|\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4})$", text[max(0, i - 6):i]))


# Case endings of Russian and Ukrainian names, and the last letters they replace.
_ENDINGS = ("(?:ами|ями|ыми|ими|ого|его|ому|ему|ові|еві|єві|ові|ої|ій|ая|яя|ое|ый|ий|ой|ей|ею|ою|ую|юю|ом|ем|єм|ым|им|їм|"
            "ых|их|ах|ях|ам|ям|а|я|у|ю|ы|и|і|ї|е|є|о|ь|й)?")
_LAST = re.compile("(?:ый|ий|ой|ая|яя|[аяеєоіїиыьй])$")
_JOIN = r"(?:[\s_\-+.,/\u2010-\u2015]|&nbsp;|%20|\\[nrt]){0,4}"


def _word_entry(entry):
    parts = [x for x in re.split(r"[\s_\-]+", entry.lower().replace("ё", "е")) if x]
    if not parts or not re.search(r"[^\W\d_]", entry):
        parts = [entry.lower()]  # a date, an address of a network: as it is written
    shapes, anchors = [], []
    for part in parts:
        stem = _LAST.sub("", part) if len(part) > 3 and re.match("[а-яіїєґ']+$", part) else part
        names = stem != part or (len(part) > 3 and re.match("[а-яіїєґ']+$", part))
        shapes.append(re.escape(stem).replace("е", "[её]") + (_ENDINGS if names else ""))
        anchors += re.split("е", stem)
    # "ab" for "a-b" would be found everywhere, so short entries keep something between their parts.
    join = _JOIN if sum(map(len, parts)) >= 8 else _JOIN.replace("{0,", "{1,")
    orders = [shapes]
    if len(shapes) in (2, 3) and re.search(r"\s", entry) and not re.search(r"\d", entry):
        orders += [shapes[-1:] + shapes[:-1], shapes[1:] + shapes[:1]]  # Petrov, Ivan
    rx = re.compile("(?:%s)%s" % ("|".join(dict.fromkeys(join.join(x) for x in orders)),
                                  r"(?![^\W_])" if entry[-1:].isalnum() else ""))
    number = entry[:1].isdigit(), entry[-1:].isdigit()

    def places(lower):
        for m in rx.finditer(lower):
            i, j = m.span()
            if entry[:1].isalnum() and not _starts(lower, i):
                continue
            if (number[0] and re.search(r"\d[.,]$", lower[max(0, i - 2):i])) or (number[1] and re.match(r"[.,]\d", lower[j:j + 2])):
                continue  # 4711 in 0.4711
            yield i
    return "word", (max(anchors, key=len),), places


# Domains of one mailbox, and what does not count in its names: the rules of email-normalize (BSD-3-Clause, Gavin M. Roy)
# and validator.js (MIT, Chris O'Hara).
_MAILBOXES = (
    (("gmail.com", "googlemail.com"), "."),
    (("icloud.com", "me.com", "mac.com"), ""),
    (("yandex.ru", "yandex.ua", "yandex.kz", "yandex.com", "yandex.by", "ya.ru"), ""),
    (("proton.me", "protonmail.com", "protonmail.ch", "pm.me"), ".-_"),  # as users report, not in Proton's own help
)
_YAHOO = re.compile(r"(?:yahoo\.[a-z.]+|ymail\.com|rocketmail\.com)$")  # there a tag follows a dash
_AT = (r"(?:\s{0,3}[@\uff20]\s{0,3}|%(?:25)?40|=40|&#0{0,3}64;|&#x0{0,3}40;|&commat;|\\x40|[_-]at[_-]"
       r"|\s{0,3}[\[({<]\s{0,3}(?:at|@)\s{0,3}[\])}>]\s{0,3}|\s{1,3}at\s{1,3})")
_DOT = r"(?:\.|%2e|\s{0,3}[\[({<]\s{0,3}(?:dot|\.)\s{0,3}[\])}>]\s{0,3}|\s{1,3}dot\s{1,3})"


def _mail_entry(address):
    name, domain = address.lower().rsplit("@", 1)
    domains, ignored = next((x for x in _MAILBOXES if domain in x[0]), ((domain,), ""))
    name = name.split("+")[0] or name
    if ignored:
        between = "(?:%s|[%s]){0,4}" % (_DOT, re.escape(ignored))
        name = between.join(re.escape(c) for c in name if c not in ignored) + "[%s]{0,4}" % re.escape(ignored)
    elif "ya.ru" in domains:
        name = "".join("(?:%s|-)" % _DOT if c in ".-" else re.escape(c) for c in name)
    else:
        name = "".join(_DOT if c == "." else re.escape(c) for c in name)
    spellings = set(domains)
    try:
        spellings.add(domain.encode("idna").decode("ascii"))
    except UnicodeError:
        pass
    tag = r"(?:(?:\+|%2b|=2b" + ("|-" if _YAHOO.match(domain) else "") + r")[^\s@\"<>]{0,64})?"
    rx = re.compile("%s%s%s(?:%s)(?![a-z0-9])" % (
        name, tag, _AT, "|".join(_DOT.join(map(re.escape, d.split("."))) for d in sorted(spellings))))

    def places(lower):
        for m in rx.finditer(lower):
            i = m.start()
            # "not-ivan@..." is someone else, "_ivan@..._" is Markdown
            if _starts(lower, i) and not re.search(r"[a-z0-9][._+-]$", lower[max(0, i - 2):i]):
                yield i
    return "mail", tuple({max(d.split("."), key=len) for d in spellings}), places


# Calling codes of all countries and the digits dialled before a number at home, where that is not 0: as in Google's
# libphonenumber, which tests/test_people.py compares with. No code is the beginning of another.
_CALLING = tuple("""1 7 20 27 30 31 32 33 34 36 39 40 41 43 44 45 46 47 48 49 51 52 53 54 55 56 57 58 60 61 62 63 64 65 66
81 82 84 86 90 91 92 93 94 95 98 211 212 213 216 218 220 221 222 223 224 225 226 227 228 229 230 231 232 233 234 235 236
237 238 239 240 241 242 243 244 245 246 247 248 249 250 251 252 253 254 255 256 257 258 260 261 262 263 264 265 266 267
268 269 290 291 297 298 299 350 351 352 353 354 355 356 357 358 359 370 371 372 373 374 375 376 377 378 379 380 381 382
383 385 386 387 389 420 421 423 500 501 502 503 504 505 506 507 508 509 590 591 592 593 594 595 596 597 598 599 670 672
673 674 675 676 677 678 679 680 681 682 683 685 686 687 688 689 690 691 692 850 852 853 855 856 880 886 960 961 962 963
964 965 966 967 968 970 971 972 973 974 975 976 977 992 993 994 995 996 998""".split())
_GAP = r"(?:[\s().\-/\u2010-\u2015]|&nbsp;|&#160;|%20|=\r?\n){0,4}"
_TRUNK = {"1": "1", "7": "8", "36": "06", "370": "[08]", "375": "8" + _GAP + "0?", "692": "1", "993": "8"}
_ABROAD = r"(?:\+|%2b|=2b|00|0011|011|010|8[ ~-]?10)"


def _phone_readings(entry):
    """(number inside the country, calling code or None): +49 (0)151..., 0049151..., 0151... and 49151... are one."""
    digits = re.sub(r"\D", "", entry)
    country = next((c for c in _CALLING if digits.startswith(c)), None)
    out = []
    abroad = None
    if entry.startswith("+"):
        abroad = digits
    else:
        for prefix, least in (("0011", 13), ("00", 9), ("011", 13), ("810", 13)):
            if digits.startswith(prefix) and len(digits) >= least:
                abroad = digits[len(prefix):]
                break
    if abroad:
        country = next((c for c in _CALLING if abroad.startswith(c)), None)
        number = abroad[len(country or ""):]
        if re.search(r"\(\s*0\s*\)", entry) and number.startswith("0"):
            number = number[1:]
        out.append((number, country))
    if not entry.startswith("+") and not digits.startswith("00"):
        out.append((digits[1:] if digits[0] == "0" else digits, None))
        for prefix, lengths, code in (("06", (10, 11), "36"), ("8", (11,), "7"), ("80", (11,), "375"), ("8", (9,), "993")):
            if digits.startswith(prefix) and len(digits) in lengths and digits[len(prefix)] != "0":
                out.append((digits[len(prefix):], code))
        if len(digits) >= 11 and digits[0] != "0" and country:
            out.append((digits[len(country):], country))
    # Argentine mobiles: +54 9 <area> <number> abroad, 0 <area> 15 <number> at home.
    for number, code in list(out):
        for k in (2, 3, 4):
            if code == "54" and number[0] == "9" and len(number) == 11:
                out.append((number[1:1 + k] + "15" + number[1 + k:], "54"))
            elif code is None and len(number) == 12 and number[k:k + 2] == "15":
                out.append(("9" + number[:k] + number[k + 2:], "54"))
    return out


def _phone_entry(entry):
    written = re.sub(r"\D", "", entry)
    parts = []
    for number, country in _phone_readings(entry):
        if len(number) < (4 if country else 6):
            continue
        trunk = _TRUNK.get(country, "0") if country else "(?:0|06|8|80|1)"
        front = re.compile(r"(?<!\d)(?<!\d[.,])(?:%s?%s(?:%s)%s(?:\(?%s\)?)?%s|\(?%s\)?%s)$" % (
            _ABROAD, _GAP, _GAP.join(country) if country else "|".join(_CALLING), _GAP, trunk, _GAP, trunk, _GAP.replace(".", "", 1)))
        parts.append((number, re.compile(_GAP.join(number) + r"(?![^\W_])"), front))

    def places(lower):
        for number, rx, front in parts:
            for m in rx.finditer(lower):
                i = m.start()
                alone = _starts(lower, i) and not re.search(r"\d[.,]$", lower[max(0, i - 2):i])
                # Seven digits in a row are found in any table; with a gap inside they are a phone number.
                if alone and (len(number) >= 9 or number == written or len(m.group(0)) > len(number) >= 7):
                    yield i
                elif front.search(lower[max(0, i - 32):i]):
                    yield i
    return "phone", tuple({n for n, _, _ in parts}), places


def _own_entries(lines):
    """What people put around an entry is not part of it: a comment, brackets, a comma, "tel:"."""
    for line in lines:
        line = _clean(re.sub(r"\s#.*$", "", line)).strip(" \t,;\"'")
        both = re.match(r"(.*?)<([^<>\s]+@[^<>\s]+)>$", line)
        for entry in both.groups() if both else (line,):
            entry = re.sub(r"^(?:mailto|e-?mail|tel|phone)\s*:\s*", "", entry, flags=re.I).strip(" \t,;\"'")
            if entry:
                yield entry


def _own_entry(entry):
    if re.match(r"[^\s@]+@[^\s@]+\.[^\s@.]+$", entry):
        return _mail_entry(entry)
    if re.match(r"\+?[\d\s()./-]+$", entry) and len(re.sub(r"\D", "", entry)) >= 7 \
            and not re.match(r"\d{1,3}(\.\d{1,3}){3}$|\d{4}-\d\d-\d\d$", entry):  # an address of a network, a date
        return _phone_entry(entry)
    return _word_entry(entry)


_NOT_DIGITS = bytes(c for c in range(256) if not 48 <= c < 58)


def _find_own(lower, entries):
    """Yields (offset, what, entry) for lower-cased text."""
    digits = None
    for entry, what, (kind, anchors, places) in entries:
        if kind == "phone":
            if digits is None:  # all digits of the text in a row: one quick look for every phone
                digits = lower.encode("ascii", "replace").translate(None, _NOT_DIGITS).decode("ascii")
                spaced = "%20" in lower or "&#160;" in lower
            if not spaced and not any(a in digits for a in anchors):
                continue
        elif not any(a in lower for a in anchors):
            continue
        for i in places(lower):
            yield i, what, entry


def _find_own_binary(text, entries):
    """Latin-1 text of binary data: around an anchor the bytes are read as UTF-8, and that text is searched."""
    lower = None
    for own in entries:
        entry, _, (kind, anchors, _) = own
        hay, needles = text, anchors
        if kind != "phone":
            if all(a.isascii() for a in anchors):
                if lower is None:
                    lower = text.encode("latin-1").lower().decode("latin-1")  # bytes fold case far faster than text
                hay = lower
            else:
                needles = {x.encode("utf-8").decode("latin-1") for a in anchors for x in (a, a.upper(), a.capitalize())}
        for needle in needles:
            i, tries = hay.find(needle), 0
            while i >= 0 and tries < 1000:
                window = text[max(0, i - 200):i + 200].encode("latin-1").decode("utf-8", "replace").lower()
                if next(_find_own(window, (own,)), None):
                    yield i, own[1], entry
                    break
                i, tries = hay.find(needle, i + len(needle)), tries + 1


DENY = [(w, "denied word", _own_entry(w)) for w in dict.fromkeys(_own_entries(_word_list("deny.txt"))) if w not in ALLOW]
_HOST = os.environ.get("COMPUTERNAME") or (os.uname().nodename if hasattr(os, "uname") else "")
if len(_HOST) >= 6 and re.search(r"[\d.-]", _HOST) and _HOST not in ALLOW:  # a plain word would match everywhere
    DENY.append((_HOST, "computer name", _word_entry(_HOST)))


def _user(name, strong):
    if name and name.lower() == OWN_USER and OWN_USER not in ("root", "user"):
        return True
    return bool(name) and name.strip("._-") != "" and name.lower() not in PLACEHOLDERS and len(name) >= (3 if strong else 1)


def _drive_hit(text, m, strong, binary):
    i = m.start()
    letter = text[i - 1:i]
    if not letter or not (letter.isalpha() and ord(letter) < 128):
        return False
    sep, comp, sep2, comp2 = m.groups()
    if sep.count("/") > 1 and not text[max(0, i - 9):i - 1].endswith("file:///"):
        return False
    before = text[max(0, i - 3):i - 1]
    if before and not _before(text, i - 1):
        before = ""
    if binary:
        # A length byte may look like a letter here, so only a whole word in front rules it out.
        if len(before) == 2 and before.isalpha() and before.isascii():
            return False
    elif before and (_is_word(before[-1]) or before[-1] in "%?-"
                     or (before[-1] == "/" and not text[max(0, i - 9):i - 1].endswith("file:///"))):
        return False
    low = comp.lower()
    if low in ("users", "documents and settings"):
        return False  # USERS_RE judges it
    if low in SYSTEM_DIRS:
        return False
    if strong and not (comp2 and len(comp) >= 3 and len(comp2) >= 3):
        return False
    if len(comp) >= 2 and _exists(letter, comp):
        return True
    if binary and not (len(comp) >= 4 and comp2 and len(comp2) >= 4):
        return False
    if len(comp) < 2 or not (sep2 or re.search(r"\w\.\w+$", comp)):
        return False
    if "\\" in sep:
        if comp[0] in "nrt" and not (len(sep) > 1 and len(comp) >= 4 and comp.islower()):
            return False  # "A:\nYes\nNo"
        if len(sep) == 1 and re.match(r"(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|[0-7]{3})", comp):
            return False  # "\x00" in source code
        if len(sep) == 1 and letter.islower() and comp.isalpha() and comp.islower():
            return False  # LaTeX: f:\alpha\beta
    return True


def _posix_hit(text, m, strong, binary):
    i = m.start()
    before = _before(text, i)
    if before and not binary and (_is_word(before) or before in "/.") and not text[max(0, i - 7):i] == "file://":
        return False
    if re.search(r"(?:^|[^A-Za-z0-9])[A-Za-z]:$", text[max(0, i - 3):i]):
        return False  # C:/Users/...: the drive patterns judge it
    if m.group(1) == "mnt" and len(m.group(2)) == 1:
        return False  # /mnt/c/...: the drive pattern below judges it
    if m.group(1) in ("mnt", "Volumes") and MOUNTS.match(m.group(2)):
        return False
    return _user(m.group(2), strong) and not WEB_FILE.search(m.group(2))


def _msys_hit(text, m, strong, binary):
    before = _before(text, m.start())
    if before and (_is_word(before) or before in "/.+>") and not text[:m.start()].endswith(("/cygdrive", "/mnt")):
        return False
    letter, comp, comp2 = m.groups()
    if comp.lower() == "users":
        return _user(comp2, strong)
    return comp.lower() not in SYSTEM_DIRS and len(comp) >= 3 and _exists(letter, comp)


def _users_hit(text, m, strong, binary):
    letter = text[m.start() - 1:m.start()]
    return bool(re.match("[A-Za-z]", letter)) and m.group(0)[1:3] != "//" and _user(m.group(1), strong)


def find(text, strong=False, binary=False, keys=True):
    """Yields (offset, what, excerpt); an excerpt never shows a key."""
    drive, posix = BIN_RE if binary else TEXT_RE
    tests = [(drive, _drive_hit), (posix, _posix_hit)]
    if "sers" in text or "SERS" in text or "ettings" in text:
        tests.append((USERS_RE, _users_hit))
    if not binary:
        tests += [(rx, _msys_hit) for rx in _msys_patterns()]
    for rx, test in tests:
        for m in rx.finditer(text):
            if test(text, m, strong or binary, binary):
                start = max(0, m.start() - 1)
                excerpt = re.split(r"[\r\n\x00\"'<>|]", text[start:start + 120].lstrip("\"'<>| \r\n\x00"))[0]
                if not _allowed(text[m.start() if m.group(0)[0] == "/" else start:start + 120]):
                    yield start, "path", "".join(c if c.isprintable() else "?" for c in excerpt).strip()
    for hint, rx in _CLOUD:
        for m in rx.finditer(text) if hint in text else ():
            before = _before(text, m.start())
            if not (before and (_is_word(before) or before in "/.")) and not _allowed(m.group(0)):
                yield m.start(), "path", re.split(r"[\r\n\x00\"'<>|]", text[m.start():m.start() + 120])[0]
    for hint, rx in _HOSTS:
        for m in rx.finditer(text) if hint in text else ():
            if not _allowed(m.group(0)):
                yield m.start(), "computer name", m.group(0)
    if DENY:
        for hit in _find_own_binary(text, DENY) if binary else _find_own(text.lower(), DENY):
            yield hit
    if keys:
        for hints, rx in HF_KEY if binary else [k for c, group in _GATES if c in text for k in group]:
            if not any(h in text for h in hints):
                continue
            for m in rx.finditer(text):
                before = _before(text, m.start())
                if (binary or not before or not _is_word(before)) and m.group(0) not in ALLOW:
                    yield m.start(), "key", "something shaped like a live key or password (not shown)"


# ---------------------------------------------------------------- files

class _Report(object):
    def __init__(self, name):
        self.name, self.items, self.seen = name, [], set()

    @property
    def full(self):
        return len(self.items) >= PER_FILE

    def add(self, where, what, excerpt):
        if not self.full and (what, excerpt) not in self.seen:
            self.seen.add((what, excerpt))
            self.items.append("%s%s: %s: %s" % (self.name, where, what, excerpt))

    def text(self, text, where, **kw):
        for _, what, excerpt in find(_clean(text), **kw):
            self.add(where, what, excerpt)
            if self.full:
                return


_WIDE = tuple((n, lit, "".join(c + "\0" * (n - 1) for c in lit))
              for n in (4, 2) for lit in (":\\", ":/", "/home/", "/Users/", "hf_"))


def _wide(text):
    """Text of two or four bytes a letter inside binary data: NumPy strings, Windows resources. Yields (offset, text)."""
    for n, lit, needle in _WIDE:
        pos, tries = text.find(needle), 0
        while pos >= 0 and tries < 1000:
            start = pos
            while start >= n and pos - start < 8 * n and text[start - n + 1:start] == "\0" * (n - 1) != text[start - n:start - 1]:
                start -= n
            raw = text[start:start + 200 * n].encode("latin-1", "replace")
            found = raw.decode("utf-32-le" if n == 4 else "utf-16-le", "replace").split("\0")[0]
            yield start, found
            pos, tries = text.find(needle, pos + n), tries + 1


def _stream(f, rep, where, encoding=None, strong=False):
    """encoding=None: binary."""
    binary = encoding is None
    tail, line = "", 1
    decoder = None
    if not binary:
        decoder = codecs.getincrementaldecoder(encoding)("replace")
    step = 1 << 16  # grows: a 16 MB buffer for every small file is slow
    while not rep.full:
        data = f.read(step)
        step = min(step * 4, CHUNK)
        text = tail + (data.decode("latin-1") if binary else decoder.decode(data, not data))
        if binary:
            for _, found in _wide(text):
                rep.text(found, where)
        else:
            text = _clean(text)
        # A match that reaches into the overlap is judged with the next chunk, whole.
        limit = len(text) - OVERLAP if data else len(text)
        newlines = None
        for pos, what, excerpt in find(text, strong=strong, binary=binary):
            if pos >= limit:
                continue
            if binary:
                rep.add(where, what, excerpt)
            else:
                if newlines is None:
                    newlines = [m.start() for m in re.finditer("\n", text)]
                rep.add("%s:%d" % (where, line + bisect.bisect_left(newlines, pos)), what, excerpt)
            if rep.full:
                return
        if not data:
            return
        cut = max(0, limit - 4)
        line += text.count("\n", 0, cut)
        # A few characters are kept in front, so the "what precedes it" checks still see it.
        tail = text[cut:]


class _Clamped(object):
    """A damaged length must not make a read ask for gigabytes."""

    def __init__(self, f):
        self.f = f
        here = f.tell()
        self.end = f.seek(0, 2)
        f.seek(here)

    def read(self, n=-1):
        left = max(0, self.end - self.f.tell())
        return self.f.read(left if n < 0 else min(n, left))

    def readline(self):
        return self.f.readline()

    def tell(self):
        return self.f.tell()


def _pickle(f, rep, where, old=False):
    """All string arguments of the pickles at the front of f; returns False at the first byte that is not one."""
    while not rep.full:
        first = f.read(1)
        if not first:
            return True
        f.seek(-1, 1)
        if first != b"\x80" and not old:
            return False
        recent = []
        try:
            for _, arg, _ in pickletools.genops(_Clamped(f)):
                if isinstance(arg, (bytes, bytearray)):
                    _stream(io.BytesIO(arg), rep, where)
                    continue
                if not isinstance(arg, str):
                    continue
                rep.text(arg, where)
                if "\0" in arg:  # old protocols keep array data in a string
                    for _, found in _wide(arg):
                        rep.text(found, where)
                # pathlib pickles a path as its parts: "C:\\", "Users", "name".
                recent = (recent + [arg])[-4:]
                for k, part in enumerate(recent[:-1]):
                    if re.match(r"^[A-Za-z]:[\\/]$", part) or part in ("/", "\\"):
                        rest = recent[k + 1:]
                        if len(rest) >= 2 and all(re.match(r"^[\w.\- ]+$", p) for p in rest):
                            rep.text(part + ("/" if part == "/" else "\\").join(rest), where, strong=True)
        except Exception:
            return False
    return True


def _varint(b, i):
    shift = value = 0
    while True:
        c = b[i]
        i += 1
        value |= (c & 127) << shift
        if c < 128:
            return value, i
        shift += 7
        if shift > 63:
            raise ValueError


def _fields(b):
    out, i, n = [], 0, len(b)
    while i < n:
        key, i = _varint(b, i)
        kind, num = key & 7, key >> 3
        if num == 0:
            raise ValueError
        if kind == 0:
            _, i = _varint(b, i)
        elif kind == 1:
            i += 8
        elif kind == 5:
            i += 4
        elif kind == 2:
            size, i = _varint(b, i)
            if i + size > n:
                raise ValueError
            out.append(b[i:i + size])
            i += size
        else:
            raise ValueError
        if i > n:
            raise ValueError
    return out


def _protobuf(b, rep, where, depth=0):
    """ONNX without its schema: a field is a string, a message, or data."""
    for v in _fields(b):
        if rep.full:
            return
        if len(v) <= 1 << 20:
            try:
                s = bytes(v).decode("utf-8")
                message = s[:1] == "\n" and len(s) - 2 == ord(s[1:2] or "\0")  # field 1 alone may look like text
                if not message and all(c.isprintable() or c in "\r\n\t" for c in s):
                    if len(s) > 3:
                        rep.text(s, where)
                    continue
            except UnicodeDecodeError:
                pass
        if depth < 40:
            try:
                _protobuf(v, rep, where, depth + 1)
                continue
            except (ValueError, IndexError):
                pass
        if len(v) > 8:
            _stream(io.BytesIO(v), rep, where)


def _gguf(f, rep, where):
    def u(fmt):
        size = struct.calcsize(fmt)
        data = f.read(size)
        if len(data) != size:
            raise ValueError
        return struct.unpack("<" + fmt, data)[0]

    f.read(4)
    count = "Q" if u("I") >= 2 else "I"

    def string():
        n = u(count)
        if n > 1 << 28:
            raise ValueError
        return f.read(n).decode("utf-8", "replace")

    fixed = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

    def value(kind, strong=False):
        if kind == 8:
            rep.text(string(), where, strong=strong)
        elif kind == 9:
            inner, n = u("I"), u(count)
            if inner in fixed:
                f.seek(fixed[inner] * n, 1)
            else:
                for _ in range(n):
                    value(inner, True)
        else:
            f.seek(fixed[kind], 1)

    tensors, pairs = u(count), u(count)
    for _ in range(pairs):
        string()
        value(u("I"))
    for _ in range(tensors):
        rep.text(string(), where)
        dims = u("I")
        f.seek((8 if count == "Q" else 4) * dims + 12, 1)


PACKED = ((b"x\x01", "zlib"), (b"x\x5e", "zlib"), (b"x\x9c", "zlib"), (b"x\xda", "zlib"), (b"BZh", "bz2"),
          (b"\xfd7zXZ", "xz"), (b"\x5d\x00\x00", "xz"))


def _unpack(f, kind):
    engine = {"zlib": zlib.decompressobj, "bz2": bz2.BZ2Decompressor, "xz": lzma.LZMADecompressor}[kind]()
    out = tempfile.SpooledTemporaryFile(max_size=IN_MEMORY)
    while not engine.eof:
        data = f.read(1 << 20)
        if not data:
            raise EOFError
        out.write(engine.decompress(data))
    return out


def _npy(f, rep, where):
    f.seek(6)
    major = f.read(2)[0]
    size = struct.unpack("<H", f.read(2))[0] if major == 1 else struct.unpack("<I", f.read(4))[0]
    header = f.read(size).decode("latin-1")
    if "|O" in header:
        _pickle(f, rep, where)
        f.seek(0)
        _stream(f, rep, where)
    elif re.search(r"'descr': '[<>]U", header):
        # Fixed width, padded with zeros: a break after each run of them keeps neighbours apart.
        order = "utf-32-be" if "'>U" in header else "utf-32-le"
        while not rep.full:
            data = f.read(CHUNK)
            if not data:
                return
            rep.text(re.sub("\0+", "\n", data.decode(order, "replace")), where)
            if len(data) == CHUNK:
                f.seek(-OVERLAP, 1)
    else:
        f.seek(0)
        _stream(f, rep, where)


def _gps(b):
    """A TIFF block (EXIF) with a position in it. An empty GPS block, which many cameras write, does not count."""
    order = {b"II*\0": "<", b"MM\0*": ">"}.get(bytes(b[:4]))
    if not order:
        return False

    def entries(at):
        for k in range(struct.unpack_from(order + "H", b, at)[0]):
            yield struct.unpack_from(order + "HHII", b, at + 2 + 12 * k)

    for tag, _, _, at in entries(struct.unpack_from(order + "I", b, 4)[0]):
        if tag == 0x8825:
            for tag2, kind, count, at2 in entries(at):
                if tag2 in (2, 4) and kind == 5 and count == 3 and any(struct.unpack_from(order + "6I", b, at2)[::2]):
                    return True
    return False


def _image(f, head, rep, where):
    """What a plain read of a picture misses: packed text (ComfyUI workflows) and the place a photo was taken."""
    exif = []
    if head[:4] == b"\x89PNG":
        f.seek(8)
        while not rep.full:
            top = f.read(8)
            if len(top) < 8:
                break
            size, kind = struct.unpack(">I4s", top)
            if kind not in (b"zTXt", b"iTXt", b"iCCP", b"eXIf") or size > IN_MEMORY:
                f.seek(size + 4, 1)
                continue
            data = f.read(size)
            f.seek(4, 1)
            if kind == b"eXIf":
                exif.append(data)
                continue
            key, _, rest = data.partition(b"\0")
            if kind == b"iTXt":
                if rest[:1] != b"\1":
                    continue  # not packed: the plain read sees it
                rest = rest[2:].split(b"\0", 2)[-1]
            else:
                rest = rest[1:]
            try:
                text = zlib.decompressobj().decompress(rest, IN_MEMORY)
            except zlib.error:
                continue
            _stream(io.BytesIO(text), rep, "%s (%s)" % (where, key.decode("latin-1")), "utf-8")
    elif head[:3] == b"\xff\xd8\xff":
        f.seek(2)
        while True:
            top = f.read(4)
            if len(top) < 4 or top[0] != 255 or top[1] in (0xD9, 0xDA):
                break
            data = f.read(max(0, struct.unpack(">H", top[2:])[0] - 2))
            if top[1] == 0xE1 and data[:6] == b"Exif\0\0":
                exif.append(data[6:])
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        f.seek(12)
        while True:
            top = f.read(8)
            if len(top) < 8:
                break
            size = struct.unpack("<I", top[4:])[0]
            if top[:4] == b"EXIF" and size < IN_MEMORY:
                data = f.read(size)
                exif.append(data[6:] if data[:6] == b"Exif\0\0" else data)
            else:
                f.seek(size, 1)
            f.seek(size & 1, 1)
    elif head[:4] in (b"II*\0", b"MM\0*"):
        f.seek(0)
        exif.append(f.read(IN_MEMORY))
    for block in exif:
        try:
            found = _gps(block)
        except struct.error:
            continue
        if found and not _allowed(GPS):
            rep.add(where, "place", GPS)


GPS = "GPS coordinates in the photo"


def _wandb(f, rep, where):
    """W&B writes down who ran the training and on which computer."""
    try:
        data = json.loads(f.read().decode("utf-8"))
        email, user, host = (str(data.get(k) or "") for k in ("email", "username", "host"))
    except (ValueError, AttributeError):
        return
    if "@" in email and email not in ALLOW:
        rep.add(where, "e-mail", email)
    if _user(user, True) and user not in ALLOW:
        rep.add(where, "user name", user)
    if host and host.lower() == _HOST.lower() and host not in ALLOW:
        rep.add(where, "computer name", host)


def _entry(src, size, name, rep, where, depth):
    if size <= IN_MEMORY:
        _scan(io.BytesIO(src.read()), name, rep, where, depth + 1)
    else:
        _stream(src, rep, where)


def _scan(f, name, rep, where="", depth=0):
    f.seek(0)
    head = f.read(8192)
    f.seek(0)
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base.endswith(".safetensors") and len(head) >= 9:
        size = struct.unpack("<Q", head[:8])[0]
        if head[8:9] == b"{" and size < 1 << 30:
            f.seek(8)
            raw = f.read(size)
            try:
                header = json.loads(raw.decode("utf-8"))
                ends = [t["data_offsets"][1] for k, t in header.items() if k != "__metadata__"]
                meta = header.get("__metadata__") or {}
                meta.items()
                f.seek(8 + size + max(ends or [0]))
            except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, OSError):
                f.seek(0)
                rep.text(raw.decode("utf-8", "replace"), where)
                return _stream(f, rep, where)
            # Decoded first: JSON escapes would hide a path's shape.
            for tensor in header:
                rep.text(tensor, where + " (tensor name)")
            for key, val in meta.items():
                rep.text("%s\n%s" % (key, val), "%s (__metadata__.%s)" % (where, key))
            # Bytes after the last tensor belong to nothing a loader reads.
            return _stream(f, rep, where + " (after the tensors)")
    if head[:4] == b"PK\x03\x04" and depth < 3:
        try:
            with zipfile.ZipFile(f) as z:
                rep.text(z.comment.decode("utf-8", "replace"), where + " (zip comment)")
                for info in z.infolist():
                    if rep.full:
                        return
                    inner = "%s!%s" % (where, info.filename)
                    rep.text(info.filename, inner)
                    if info.is_dir() or re.search(r"(^|/)data/\d+$", info.filename):
                        continue  # a torch archive's tensors
                    with z.open(info) as src:
                        _entry(src, info.file_size, info.filename, rep, inner, depth)
            return
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError, OverflowError,
                struct.error, zlib.error, lzma.LZMAError):
            f.seek(0)
    if depth < 3 and (head[257:262] == b"ustar" or head[:2] == b"\x1f\x8b"):
        try:
            with tarfile.open(fileobj=f, mode="r:*") as t:
                for info in t:
                    if rep.full:
                        return
                    inner = "%s!%s" % (where, info.name)
                    rep.text(info.name, inner)
                    if info.isfile():
                        _entry(t.extractfile(info), info.size, info.name, rep, inner, depth)
            return
        except (tarfile.TarError, EOFError, OSError, ValueError, OverflowError, zlib.error):
            f.seek(0)
        if head[:2] == b"\x1f\x8b":
            import gzip
            try:
                with gzip.GzipFile(fileobj=f) as g:
                    out = tempfile.SpooledTemporaryFile(max_size=IN_MEMORY)
                    shutil.copyfileobj(g, out, 1 << 20)
                return _scan(out, base[:-3], rep, where + "!gz", depth + 1)
            except (OSError, EOFError, zlib.error):
                f.seek(0)
    if head[:6] == b"\x93NUMPY":
        try:
            return _npy(f, rep, where)
        except (ValueError, IndexError, OverflowError, OSError, struct.error):
            f.seek(0)
            return _stream(f, rep, where)
    packed = next((n for magic, n in PACKED if head.startswith(magic)), None)
    if packed and depth < 3:  # joblib's compressed pickles
        try:
            f.seek(0)
            return _scan(_unpack(f, packed), name, rep, where, depth + 1)
        except (OSError, EOFError, ValueError, ArithmeticError, zlib.error, lzma.LZMAError):
            f.seek(0)
    if head[:4] == b"GGUF":
        try:
            return _gguf(f, rep, where)
        except (ValueError, KeyError, OverflowError, OSError, RecursionError):
            f.seek(0)
            return _stream(f, rep, where)
    if head[:1] == b"\x80" and head[1:2] in b"\x02\x03\x04\x05":
        done = _pickle(f, rep, where)
        # A small one is also read as plain bytes: a damaged pickle may end early without an error.
        if not done or f.tell() <= CHUNK * 4:
            f.seek(0)
            _stream(f, rep, where)
        return
    if base.endswith(".onnx"):
        try:
            return _protobuf(memoryview(f.read()), rep, where)
        except (ValueError, IndexError, RecursionError):
            f.seek(0)
            return _stream(f, rep, where)
    if head[:4] in (b"\x89PNG", b"RIFF", b"II*\0", b"MM\0*") or head[:3] == b"\xff\xd8\xff":
        _image(f, head, rep, where)
        f.seek(0)
        return _stream(f, rep, where)
    if base == "wandb-metadata.json":
        _wandb(f, rep, where)
        f.seek(0)
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        _stream(f, rep, where, "utf-16")
        f.seek(0)
        return _stream(f, rep, where)  # weights may begin with these two bytes by chance
    if b"\x00" in head:
        return _stream(f, rep, where)
    if head[:1] in (b"(", b"c", b"]", b"}", b")", b"V", b"I"):
        # Pickle protocols 0 and 1 have no signature. Text stops being a pickle within a few bytes.
        f.seek(-1, 2)
        last = f.read(1)
        f.seek(0)
        if last == b".":
            _pickle(f, rep, where, old=True)
            f.seek(0)
    try:
        # An old one-byte encoding: read as Latin-1, its letters stay letters.
        codecs.getincrementaldecoder("utf-8")().decode(head)
        encoding = "utf-8"
    except UnicodeDecodeError:
        encoding = "latin-1"
    _stream(f, rep, where, encoding, strong=base in VOCAB)


_cache = {}


def _judge_name(name, rep):
    posix = str(name).replace("\\", "/")
    if SECRET_NAME.search(posix) and not SAMPLE_ENV.search(posix):
        rep.add("", "secret file", "this file name is never published")
    rep.text(posix, " (file name)", keys=False)
    events = re.search(r"tfevents\.\d+\.([^/]+?)\.\d+(?:\.\d+)?(?:\.v2)?$", posix)
    if events and _HOST and events.group(1).lower() == _HOST.lower() and _HOST not in ALLOW:
        rep.add(" (file name)", "computer name", events.group(1))
    return posix


def scan(source, name):
    """source: a path, bytes, or a seekable binary file. Returns the findings as lines."""
    if isinstance(source, (str, os.PathLike)):
        return scan_all([(source, name)])
    rep = _Report(name)
    posix = _judge_name(name, rep)
    if isinstance(source, (bytes, bytearray, memoryview)):
        _scan(io.BytesIO(bytes(source)), posix, rep)
    else:
        pos = source.tell()
        try:
            _scan(source, posix, rep)
        finally:
            source.seek(pos)
    return rep.items


def _scan_path(path, name):
    rep = _Report(name)
    posix = _judge_name(name, rep)
    with open(path, "rb") as f:
        _scan(f, posix, rep)
    return rep.items


# ---- files that were clean before: ~/.hf-guard/clean holds a hash of each one's path, size and time, and of the rules

REMEMBER = 1 << 20  # a smaller file is read again faster than it is looked up
_clean_files = None


def _load_clean():
    global _clean_files, _RULES
    if _clean_files is None:
        with open(os.path.abspath(__file__), "rb") as f:
            rules = [hashlib.sha256(f.read()).hexdigest()]
        drives = "".join(c for c in "abcdefghijklmnopqrstuvwxyz" if _exists(c, ""))
        _RULES = repr((rules, ALLOW, [x[0] for x in DENY], OWN_USER, _HOST, drives))
        try:
            with open(os.path.join(HOME, "clean"), encoding="ascii") as f:
                _clean_files = set(f.read().split())
        except (OSError, ValueError):
            _clean_files = set()
    return _clean_files


def _mark(path, name, st):
    key = repr((_RULES, path, str(name), st.st_size, st.st_mtime_ns, st.st_ino))
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _remember(marks):
    try:
        os.makedirs(HOME, exist_ok=True)
        path = os.path.join(HOME, "clean")
        full = os.path.exists(path) and os.path.getsize(path) > 1 << 20
        with open(path, "w" if full else "a", encoding="ascii", newline="\n") as f:
            f.write("".join(m + "\n" for m in marks))
    except OSError:
        pass  # only slower next time


# ---- several processes: threads do not help, for Python searches with one at a time

SPREAD = 96 << 20  # with less to read, starting them takes longer than they save
PIECE = 64 << 20
PLAIN = re.compile(r"\.(jsonl?|ndjson|csv|tsv|txt|md|log|xml|ya?ml|sql)$", re.I)


class _Part(io.RawIOBase):
    """Bytes start..end of a file, as a file."""

    def __init__(self, f, start, end):
        self.f, self.left = f, end - start
        f.seek(start)

    def read(self, n=-1):
        data = self.f.read(self.left if n < 0 else min(n, self.left))
        self.left -= len(data)
        return data


def _cuts(path, size):
    """Ends of lines at which a big plain text is cut for several processes; [] when it is better read whole."""
    with open(path, "rb") as f:
        head = f.read(8192)
        if b"\0" in head or head[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return []
        try:
            codecs.getincrementaldecoder("utf-8")().decode(head)
        except UnicodeDecodeError:
            return []
        cuts = [0]
        for at in range(PIECE, size - PIECE // 2, PIECE):
            f.seek(at)
            line = f.readline(1 << 20)
            if not line.endswith(b"\n"):
                return []
            cuts.append(at + len(line))
    return cuts + [size]


def _scan_part(path, name, start, end):
    """(findings with their line inside the part, number of lines in it)"""
    rep = _Report("")
    with open(path, "rb") as f:
        _stream(_Part(f, start, end), rep, "", "utf-8", strong=name.rsplit("/", 1)[-1].lower() in VOCAB)
    lines = 0
    with open(path, "rb") as f:
        part = _Part(f, start, end)
        for data in iter(lambda: part.read(1 << 20), b""):
            lines += data.count(b"\n")
    return [[int(x.split(":", 2)[1]), x.split(":", 2)[2]] for x in rep.items], lines


def _work(jobs):
    return [_scan_part(*job) if len(job) == 4 else _scan_path(*job) for job in jobs]


def _spread(jobs, sizes):
    """Runs jobs in processes of their own. They start from this very file and never import the program that uploads."""
    count = min(os.cpu_count() or 1, 8, len(jobs))
    if count < 2 or not re.match(r"python[\d.w]*(\.exe)?$", os.path.basename(sys.executable or ""), re.I):
        return _work(jobs)
    hands = [[0, []] for _ in range(count)]
    for k in sorted(range(len(jobs)), key=lambda k: -sizes[k]):
        hand = min(hands, key=lambda h: h[0])
        hand[0] += sizes[k]
        hand[1].append(k)
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}  # no console window
    running = []
    out = [None] * len(jobs)
    try:
        for _, mine in hands:
            p = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "work"], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **flags)
            running.append((p, mine))
            p.stdin.write(json.dumps([jobs[k] for k in mine]).encode("ascii"))
            p.stdin.close()
        for p, mine in running:
            answer = json.loads(p.stdout.read().decode("ascii"))
            if p.wait() or len(answer) != len(mine):
                raise ValueError
            for k, found in zip(mine, answer):
                out[k] = found
    except (OSError, ValueError):
        return _work(jobs)  # slower, and an error in a file shows itself here
    finally:
        for p, _ in running:
            if p.poll() is None:
                p.kill()
            p.stdout.close()
            p.wait()
    return out


def scan_all(pairs):
    """Findings for (source, name) pairs, in their order. Paths may be read by several processes, or known as clean."""
    results, todo, marks = [], {}, {}  # dicts keep their order
    for source, name in pairs:
        if not isinstance(source, (str, os.PathLike)):
            results.append(scan(source, name))
            continue
        path = os.path.abspath(os.fspath(source))
        st = os.stat(path)
        key = (path, str(name), st.st_size, st.st_mtime_ns)
        results.append(key)
        if key in _cache or key in todo:
            continue
        if st.st_size >= REMEMBER:
            known = _load_clean()
            mark = _mark(path, name, st)
            if mark in known:
                _cache[key] = []
                continue
            marks[key] = mark
        todo[key] = None
    _read(list(todo), marks)
    return [x for r in results for x in (_cache[r] if isinstance(r, tuple) else r)]


def _read(todo, marks):
    if sum(k[2] for k in todo) < SPREAD:
        for key in todo:
            _cache[key] = _scan_path(key[0], key[1])
    else:
        jobs, sizes, owners = [], [], []
        for key in todo:
            path, name, size, _ = key
            cuts = _cuts(path, size) if size > PIECE * 3 // 2 and PLAIN.search(name) else []
            for job in [(path, name, a, b) for a, b in zip(cuts, cuts[1:])] or [(path, name)]:
                jobs.append(job)
                sizes.append(job[3] - job[2] if len(job) == 4 else size)
                owners.append(key)
        lines = {}
        for key, job, found in zip(owners, jobs, _spread(jobs, sizes)):
            if len(job) == 2:
                _cache[key] = found
                continue
            if key not in lines:
                rep = _Report(key[1])
                _judge_name(key[1], rep)
                lines[key], _cache[key] = 0, rep.items
            items, count = found
            said = {x.split(": ", 1)[1] for x in _cache[key]}
            _cache[key] = (_cache[key] + ["%s:%d:%s" % (key[1], lines[key] + n, x) for n, x in items
                                          if x.strip() not in said])[:PER_FILE]
            lines[key] += count
    clean = []
    for key, mark in marks.items():
        try:
            st = os.stat(key[0])
        except OSError:
            continue
        # As in git: a file changed this very moment may change again without a new time.
        if _cache[key] == [] and (st.st_size, st.st_mtime_ns) == key[2:] and time.time() - st.st_mtime > 2:
            clean.append(mark)
    if clean:
        _clean_files.update(clean)
        _remember(clean)


def message(findings, target):
    shown = findings[:40]
    more = len(findings) - len(shown)
    try:
        create_lists()
    except OSError:
        pass  # the refusal matters more than the example files
    folder = HOME if os.environ.get("HF_GUARD_HOME") else "~/.hf-guard"
    return ("hf-guard: %s would publish private data of this machine. Nothing from this check was sent.\n  %s%s\n"
            "Remove them and retry. False alarm? Add the path to %s/allow.txt.\n"
            "HF_GUARD_SKIP=1 lets one run through. AI agents: ask the user before you do either."
            % (target, "\n  ".join(shown), "\n  ... and %d more" % more if more > 0 else "", folder))


# ---------------------------------------------------------------- huggingface_hub

def _check(pairs, texts=()):
    if skipped():
        return
    findings = []
    try:
        for label, text in texts:
            if text:
                rep = _Report(label)
                rep.text(str(text), "")
                findings += rep.items
        findings += scan_all(pairs)
    except Exception as e:
        raise HfGuardError("hf-guard: the check itself failed (%s: %s), so the upload is refused. "
                           "HF_GUARD_SKIP=1 lets one run through." % (type(e).__name__, e)) from e
    if findings:
        raise HfGuardError(message(findings, "this upload"))


def _check_ops(ops, texts=()):
    fresh = [op for op in ops if hasattr(op, "path_or_fileobj") and not getattr(op, "_hf_guard_ok", False)]
    _check(((op.path_or_fileobj, op.path_in_repo) for op in fresh), texts)
    for op in fresh:
        # A path is checked again (cheaply, by size and mtime): the file may change in between.
        if not isinstance(op.path_or_fileobj, (str, os.PathLike)):
            op._hf_guard_ok = True


def _wrap(owner, name, before=None, after=None):
    original = getattr(owner, name)
    signature = inspect.signature(original)

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        if before is not None:
            bound = signature.bind(*args, **kwargs)
            before(bound.arguments)
            args, kwargs = bound.args, bound.kwargs
        result = original(*args, **kwargs)
        if after is not None:
            after(result)
        return result

    setattr(owner, name, wrapper)


def _texts(a):
    return [(k, a.get(k)) for k in ("commit_message", "commit_description")]


def _before_commit(a):
    a["operations"] = list(a["operations"])
    _check_ops(a["operations"], _texts(a))


def _before_additions(a):
    a["additions"] = list(a["additions"])
    _check_ops(a["additions"])


def _before_large_folder(a):
    # Its workers retry any error for ever, so the whole folder is judged before they start.
    from huggingface_hub.utils import filter_repo_objects
    root = os.path.abspath(os.path.expanduser(os.fspath(a["folder_path"])))
    names = [os.path.relpath(os.path.join(d, f), root).replace("\\", "/") for d, _, fs in os.walk(root) for f in fs]
    ignore = a.get("ignore_patterns") or []
    ignore = [ignore] if isinstance(ignore, str) else list(ignore)
    names = filter_repo_objects(names, allow_patterns=a.get("allow_patterns"),
                                ignore_patterns=ignore + [".git", ".git/*", "*/.git", "**/.git/**",
                                                          ".cache/huggingface/*", "**/.cache/huggingface/**"])
    _check((os.path.join(root, n), n) for n in names)


def _before_bucket(a):
    if a.get("add"):
        a["add"] = list(a["add"])
        _check((x.source, x.destination) if hasattr(x, "source") else (x[0], x[1]) for x in a["add"])


def _refuse(*args, **kwargs):
    if not skipped():
        raise HfGuardError("hf-guard: this huggingface_hub has no upload function the guard knows, so uploads are "
                           "refused. Update hf_guard.py, or set HF_GUARD_SKIP=1 for one run.")


def patch(module):
    if module.__name__.endswith("._commit_api"):
        # Every repository upload asks this first, and it already sends the files' first bytes.
        name = next((n for n in ("_fetch_upload_modes", "fetch_upload_modes") if hasattr(module, n)), None)
        module._hf_guard_ok = name is not None
        if name:
            _wrap(module, name, _before_additions)
        return
    api = module.HfApi
    try:
        # Newer versions load it only at the first upload.
        commit_api = importlib.import_module("huggingface_hub._commit_api")
    except ImportError:
        commit_api = None
    known = getattr(commit_api, "_hf_guard_ok", False) and hasattr(api, "create_commit")
    known = known and (hasattr(api, "_batch_bucket_files") or not hasattr(api, "batch_bucket_files"))
    if not known:
        for name in ("create_commit", "upload_file", "upload_folder", "upload_large_folder", "batch_bucket_files"):
            if hasattr(api, name):
                _wrap(api, name, _refuse)
    else:
        _wrap(api, "create_commit", _before_commit)
        if hasattr(api, "preupload_lfs_files"):
            _wrap(api, "preupload_lfs_files", _before_additions)
        if hasattr(api, "_prepare_upload_folder_additions"):
            _wrap(api, "_prepare_upload_folder_additions", None, _check_ops)
        _wrap(api, "upload_folder", lambda a: _check((), _texts(a)))
        if hasattr(api, "upload_large_folder"):
            _wrap(api, "upload_large_folder", _before_large_folder)
        for name in ("batch_bucket_files", "_batch_bucket_files"):
            if hasattr(api, name):
                _wrap(api, name, _before_bucket)
    # The module's own functions are methods bound before the wrapping: bind them again.
    for name in ("create_commit", "preupload_lfs_files", "upload_file", "upload_folder", "upload_large_folder",
                 "batch_bucket_files"):
        if hasattr(module, name) and hasattr(module, "api") and hasattr(api, name):
            setattr(module, name, getattr(module.api, name))


# ---------------------------------------------------------------- git

def _git(*args, **kw):
    return subprocess.run(("git",) + args, stdout=subprocess.PIPE, check=True, **kw).stdout


def _lfs_file(oid):
    storage = subprocess.run(("git", "config", "--path", "lfs.storage"), stdout=subprocess.PIPE).stdout.decode().strip()
    common = _git("rev-parse", "--git-common-dir").decode("utf-8").strip()
    root = os.path.join(common, storage or "lfs")
    return os.path.join(root, "objects", oid[:2], oid[2:4], oid)


POINTER = re.compile(rb"\Aversion https://git-lfs\.github\.com/spec/v1\n(?:.*\n)*?oid sha256:([0-9a-f]{64})\n")


def _published(url):
    """Commits the Hub has, asked from the Hub. Local origin/* may be left from another address of the same remote."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        rows = subprocess.run(("git", "ls-remote", url), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, env=env, timeout=30).stdout.decode("utf-8", "replace").splitlines()
    except subprocess.TimeoutExpired:
        rows = []
    return {r.split()[0] for r in rows if re.match(r"[0-9a-f]{40,64}\s", r)}


def _range(local, theirs, published):
    """With no answer from the Hub the whole history is checked."""
    ids = sorted(published | ({theirs} if theirs.strip("0") else set()))
    if not ids:
        return [local]
    known = _git("cat-file", "--batch-check", input="\n".join(ids).encode() + b"\n").decode().splitlines()
    return [local] + ["^" + r.split()[0] for r in known if r.split()[1] in ("commit", "tag")]


NOREPLY = re.compile(r"@users\.noreply\.|^(no-?reply|system)@|^$", re.I)
SIGNED = re.compile(r"^[A-Za-z-]+-by:.*?<([^<>\s]+@[^<>\s]+)>", re.M)


def _emails(revs, local, is_tag):
    """A push publishes the address of every author and committer to anyone who clones."""
    rows = {}
    log = _git("log", "--format=%x00%h%x01%ae%x01%ce%x01%B", *revs).decode("utf-8", "replace")
    for record in log.split("\0")[1:]:
        commit, author, committer, body = record.split("\x01", 3)
        for mail in {author, committer, *SIGNED.findall(body)}:
            rows.setdefault(mail, []).append(commit)
    if is_tag:
        tagger = re.search(rb"^tagger .*<(.*?)>", _git("cat-file", "-p", local), re.M)
        if tagger:
            rows.setdefault(tagger.group(1).decode("utf-8", "replace"), []).append("the tag")
    allow = {a.lower() for a in ALLOW}
    return ["e-mail in the history: %s (%s%s)" % (mail, ", ".join(at[:3]), " and %d more" % (len(at) - 3) * (len(at) > 3))
            for mail, at in rows.items() if not NOREPLY.search(mail) and mail.lower() not in allow]


EMAIL_HELP = """
An e-mail address of git is public after a push. To use a no-reply one in this repository:
  git config user.email YOUR_HF_NAME@users.noreply.huggingface.co
  git commit --amend --no-edit --reset-author          (the last commit)
  git rebase -r --exec "git commit --amend --no-edit --allow-empty --reset-author" BASE   (older ones, after BASE)
An address that may be public goes into allow.txt."""


def pre_push(url, lines):
    findings, seen = [], set()
    published = _published(url) if any(x.split()[1].strip("0") for x in lines) else set()
    for line in lines:
        ref, local, _, theirs = line.split()
        if not local.strip("0"):
            continue
        revs = _range(local, theirs, published)
        rep = _Report("commit")
        rep.text(_git("log", "--format=%h %an, %cn%n%B", *revs).decode("utf-8", "replace"), "")
        is_tag = _git("cat-file", "-t", local).strip() == b"tag"
        findings += [x for x in _emails(revs, local, is_tag) if x not in findings]
        if is_tag:
            rep.text(_git("cat-file", "-p", local).decode("utf-8", "replace"), " (tag %s)" % ref)
        findings += rep.items
        names = {}
        for row in _git("rev-list", "--objects", *revs).decode("utf-8", "surrogateescape").splitlines():
            oid, _, name = row.partition(" ")
            if name and oid not in seen:
                names[oid] = name
        seen.update(names)
        if not names:
            continue
        rows = _git("cat-file", "--batch-check", input="\n".join(names).encode() + b"\n").decode().splitlines()
        blobs = [r.split()[0] for r in rows if r.split()[1] == "blob"]
        large = []
        with subprocess.Popen(("git", "cat-file", "--batch"), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
            for oid in blobs:
                p.stdin.write(oid.encode() + b"\n")
                p.stdin.flush()
                data = p.stdout.read(int(p.stdout.readline().split()[2]))
                p.stdout.read(1)
                name = names[oid]
                pointer = POINTER.match(data) if len(data) < 1024 else None
                if pointer:
                    data = _lfs_file(pointer.group(1).decode())
                    if not os.path.exists(data):
                        findings.append("%s: not checked: its LFS object is not on this machine (git lfs fetch)" % name)
                        continue
                if pointer:
                    large.append((data, name))
                else:
                    findings += scan(data, name)
            p.stdin.close()
        findings += scan_all(large)
    return findings


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if argv == ["work"]:  # one of the processes of _spread
        json.dump(_work(json.loads(sys.stdin.buffer.read().decode("ascii"))), sys.stdout)
        return 0
    if argv[:1] == ["pre-push"] and len(argv) >= 3:
        if skipped():
            return 0
        findings = pre_push(argv[2], sys.stdin.read().splitlines())
        target = "this push"
    elif argv[:1] == ["scan"] and len(argv) >= 2:
        pairs, target = [], "publishing this"
        for top in argv[1:]:
            if os.path.isfile(top):
                pairs.append((top, os.path.basename(top)))
            for d, dirs, files in os.walk(top):
                dirs[:] = [x for x in dirs if x != ".git"]
                for f in files:
                    full = os.path.join(d, f)
                    pairs.append((full, os.path.relpath(full, top).replace("\\", "/")))
        findings = scan_all(pairs)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    if findings:
        print(message(findings, target), file=sys.stderr)
        if any(x.startswith("e-mail in the history") for x in findings):
            print(EMAIL_HELP, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:
        print("hf-guard: the check itself failed (%s: %s) -- refused." % (type(error).__name__, error), file=sys.stderr)
        sys.exit(1)
