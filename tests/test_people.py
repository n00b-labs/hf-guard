"""deny.txt: names, e-mail addresses and phone numbers in every spelling. Needs phonenumbers and email-normalize.

Both libraries only judge here: Google's phonenumbers gives a number and its spellings for each country, and
email-normalize says which addresses are one mailbox. The guard itself needs neither.
"""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import asyncio, random, re
import email_normalize, phonenumbers as pn

R = random.Random(1)


def caught(entry, text, binary=False):
    return caught_all(entry, [text], binary)[0]


def caught_all(entry, texts, binary=False):
    """Whether the entry of deny.txt is found in each of the texts."""
    if binary:
        return [any("denied word" in x for x in g.scan(t.encode(), "a.bin", allow=[], deny=[entry])) for t in texts]
    found = g.ask(texts=[("%d" % k, t) for k, t in enumerate(texts)], allow=[], deny=[entry])
    found = {int(x.split(":", 1)[0]) for x in found if ": denied word: " in x}
    return [k in found for k in range(len(texts))]


def group(label, table, want):
    for entry, texts in table.items():
        for text in texts:
            check("%s: %a %s %a" % (label, entry, "is in" if want else "is not in", text), caught(entry, text) == want)


# ---- names
IVAN, FULL = "\u0418\u0432\u0430\u043d", "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432"
group("name", {
    "Ivan Petrov": [
        "Ivan Petrov", "IVAN PETROV", "Ivan_Petrov_CV.pdf", "ivan-petrov", "Ivan&nbsp;Petrov", "Ivan%20Petrov", "Ivan+Petrov",
        "Petrov, Ivan", "Ivan  Petrov", "Ivan\nPetrov", "Ivan\r\n  Petrov", "IvanPetrov", "Ivan\u00a0Petrov", "Ivan\u200bPetrov",
        "Iv\u00adan Petrov", r"\u0049van Petrov", r"x\nIvan Petrov\n", "Signed-off-by: Ivan Petrov <x@y.z>", "FN:Ivan Petrov",
        "N:Petrov;Ivan" .replace(";", ","), "%3Cb%3Eivan%20petrov%3C/b%3E"],
    "Ivan Petrov # me": ["Ivan Petrov"], '"Ivan Petrov",': ["Ivan Petrov"],
    "Jos\u00e9 Petrov": ["Jose\u0301 Petrov", r"Jos\u00e9 Petrov"],
    FULL: [FULL, FULL.upper(), json.dumps(FULL), "\u0418\u0432\u0430\u043d\u0443 \u041f\u0435\u0442\u0440\u043e\u0432\u0443",
           "\u041f\u0435\u0442\u0440\u043e\u0432\u044b\u043c \u0418\u0432\u0430\u043d\u043e\u043c"],
    "\u0424\u0451\u0434\u043e\u0440\u043e\u0432": ["\u0424\u0435\u0434\u043e\u0440\u043e\u0432\u0430"],
    "\u0424\u0435\u0434\u043e\u0440\u043e\u0432": ["\u0424\u0451\u0434\u043e\u0440\u043e\u0432"],
    "project-falcon": ["Project Falcon", "project_falcon/x", "projectfalcon"], "4711": ["order 4711.", "#4711,"],
}, True)
group("name", {
    "Ivan Petrov": ["Ivan met Petrov", "Ivanov Petrov", "Ivan Petrovsky", "ivan", "Petrov"], "ann": ["planning annual ANNA"],
    "4711": ["0.4711", "4711.5", "14711", "47110"], "a-b": ["ab", "cab"],
    "\u041f\u0435\u0442\u0440\u043e\u0432": ["\u043f\u0435\u0442\u0440\u043e\u0432\u0441\u043a\u0438\u0439", "\u041f\u0435\u0442\u0440"],
}, False)
for name in ("Ivan Petrov", FULL):
    check("name in binary: %a" % name, caught(name, "\0\1\ufffd" + name + "\0", True) and caught(name, "\0" + name.upper(), True))

# ---- phones: every country, every way to write the entry, every way to write the text
missed, pairs, countries = {}, 0, set()
for region in sorted(pn.SUPPORTED_REGIONS):
    for kind in (pn.PhoneNumberType.MOBILE, pn.PhoneNumberType.FIXED_LINE):
        number = pn.example_number_for_type(region, kind)
        if number is None:
            continue
        e164, abroad, home, uri = (pn.format_number(number, f) for f in range(4))
        plain, nsn = re.sub(r"\D", "", home), pn.national_significant_number(number)
        spaced = lambda c: re.sub("[ -]", lambda m: c, abroad)
        texts = {
            "e164": e164, "00": "00" + e164[1:], "no plus": e164[1:], "abroad": abroad, "uri": uri, "dots": spaced("."),
            "nbsp": spaced("\u00a0"), "json": spaced("\\u00a0"), "html": spaced("&nbsp;"), "dash": spaced("\u2011"),
            "lines": spaced("\r\n"), "unseen": spaced("\u200b"), "url": e164.replace("+", "%2B"), "wa.me": "https://wa.me/" + e164[1:],
            "digits apart": "+" + " ".join(e164[1:]),
        }
        # Without the country, a number of six digits, or eight in a row, is any number of a table: not looked for.
        if len(nsn) >= 7 and re.search(r"\d\D+\d", home) or len(plain) >= 9:
            texts.update({"home": home, "home, slashes": home.replace(" ", "/")})
        if len(plain) >= 9:
            texts["home, in a row"] = plain
        kinds = {"e164": e164, "abroad": abroad, "00": "00" + e164[1:], "tel:": "tel: " + abroad}
        if len(plain) >= 9:
            kinds["home"] = home
        for label, entry in kinds.items():
            for (what, text), there in zip(texts.items(), caught_all(entry, ["tel: " + t + ", x" for t in texts.values()])):
                pairs += 1
                if not there:
                    missed.setdefault((label, what), []).append("%s %s/%s" % (region, entry, text))
            other = nsn[:-1] + str((int(nsn[-1]) + 1) % 10)
            others = ("+%d%s" % (number.country_code, other), "tel " + other, nsn + "7", "3" + nsn + "3", "0." + nsn, "x%sx" % nsn)
            for text, there in zip(others, caught_all(entry, others)):
                if there:
                    missed.setdefault((label, "ANOTHER NUMBER"), []).append("%s %s/%s" % (region, entry, text))
        countries.add(number.country_code)
for key, rows in sorted(missed.items()):
    print("missed", key, len(rows), rows[:4])
check("phones: %d pairs, %d calling codes" % (pairs, len(countries)), not missed)
group("phone", {
    "+49 (0)151 23456789": ["0151/23456789"], "0151 23456789": ["+49 151 23456789"], "4915123456789": ["0151 23456789"],
    "8 (912) 345-67-89": ["+7 912 345 67 89"], "+7 912 345-67-89": ["89123456789"], "06 20 123 4567": ["+36 20 123 4567"],
    "+49 151 23456789": ["+49 (0) 151 / 234 567 89", "8~10 49 151 23456789", "0011 49 151 23456789", "TEL;TYPE=CELL:+4915123456789"],
}, True)
group("phone", {"192.168.10.11": ["1921681011"], "2024-01-31": ["20240131"], "+354 555 1234": ["id 5551234"]}, False)
check("phone in binary", caught("+49 151 23456789", "\0\1+4915123456789\0", True))
table = "\n".join(
    "%d,%.12f,%d,%s,%.6f" % (R.randrange(10**7), R.random(), R.randrange(10**12), "%016x" % R.getrandbits(64), R.random() * 180)
    for _ in range(200000))
for entry in ("+49 151 23456789", "+354 555 1234", "0151 23456789", "1234567"):
    check("200,000 rows of numbers pass: %s" % entry, not caught(entry, table))

# ---- addresses
group("mail", {
    "Ivan.Petrov@Example.com": [
        "ivan.petrov@example.com", "IVAN.PETROV@EXAMPLE.COM", "<ivan.petrov@example.com>", "mailto:ivan.petrov@example.com",
        "ivan.petrov+hf@example.com", "ivan.petrov [at] example [dot] com", "ivan.petrov(at)example.com",
        "ivan dot petrov at example dot com", "ivan.petrov%40example.com", "ivan.petrov%2Bhf%40example.com",
        "ivan.petrov%2540example.com", "ivan.petrov&#64;example.com", "ivan.petrov&#064;example.com", "ivan.petrov=40example.com",
        r"\u003civan.petrov\u0040example.com\u003e", r"x\nivan.petrov@example.com\ny", "to=%20ivan.petrov@example.com",
        "_ivan.petrov@example.com_", "ivan.petrov@example.com.", "ivan.petrov @ example.com", "ivan.petrov_at_example.com.txt",
        "ivan.petrov\uff20example.com", "ivan.petrov\u200b@example.com", "ivan.petrov@exam\u00adple.com"],
    "<ivan.petrov@example.com>,": ["ivan.petrov@example.com"], "mailto:ivan.petrov@example.com": ["ivan.petrov@example.com"],
    "Ivan <ivan.petrov@example.com>": ["ivan.petrov@example.com", "hello Ivan"],
    "ivan.petrov+work@gmail.com": ["ivanpetrov@gmail.com", "i.v.a.n.petrov@googlemail.com", "IvanPetrov+a.b@gmail.com"],
    "ivan_petrov@proton.me": ["ivanpetrov@protonmail.com", "ivan-petrov@pm.me"], "ivan-petrov@yandex.ru": ["ivan.petrov@ya.ru"],
    "ivan@yahoo.com": ["ivan-shop@yahoo.com"],
    "ivan@\u043f\u0440\u0438\u043c\u0435\u0440.\u0440\u0444": ["ivan@xn--e1afmkfd.xn--p1ai", "IVAN@\u041f\u0440\u0438\u043c\u0435\u0440.\u0440\u0444"],
}, True)
group("mail", {
    "ivan.petrov@example.com": ["ivanpetrov@example.com", "not-ivan.petrov@example.com", "xivan.petrov@example.com", "ivan.petrov",
                                "ivan.petrov@example.community", "ivan.petrov@example.org", "ivan.petrov@gmail.com"],
    "ivan@gmail.com": ["ivan2@gmail.com", "ivan is at gmail", "maivan@gmail.com"], "ivan@outlook.com": ["ivan@hotmail.com"],
}, False)
check("mail in binary", caught("ivan@gmail.com", "\0\1Ivan@Gmail.com\0", True))


async def judged():
    """Two addresses that email-normalize calls one mailbox must find each other."""
    judge = email_normalize.Normalizer(skip_dns=True)
    domains = ("gmail.com", "googlemail.com", "icloud.com", "me.com", "mac.com", "outlook.com", "proton.me", "yandex.ru", "fastmail.com")
    lost, same = [], 0
    names = [".".join(x) + tag for x in (("ivan", "petrov"), ("ivanpetrov",), ("iv", "anpet", "rov"), ("ivan", "petrova"))
             for tag in ("", "+hf", "+a.b")]
    known = {a: (await judge.normalize(a)).normalized_address for a in (n + "@" + d for n in names for d in domains)}
    for a, one in known.items():
        for (b, two), there in zip(known.items(), caught_all(a, ["by <%s>," % b for b in known])):
            same += one == two
            if (one == two) > there:
                lost.append((a, b))
    check("mail: %d pairs that are one mailbox for email-normalize" % same, not lost, lost[:5])


asyncio.run(judged())
atoms, lost = "abz09!#$%&'*+/=?^_`{}|~-", []
for _ in range(20000):  # every address of RFC 5322's plain form
    name = ".".join("".join(R.choice(atoms) for _ in range(R.randint(1, 5))) for _ in range(R.randint(1, 3)))
    address = name + "@" + R.choice(("example.com", "mail.example.co.uk", "gmail.com", "a-b.io", "ya.ru", "proton.me"))
    if re.search("[a-z0-9]", name.split("+")[0]) and not caught(address, "by <%s>," % address):
        lost.append(address)
check("every valid address finds itself", not lost, lost[:5])

# ---- nothing makes a pattern slow
for entry in ("ivan.petrov@gmail.com", "ivan_p@proton.me", "+49 151 23456789", "0151 23456789", "Ivan Petrov", FULL):
    for piece in ("i.", "ivan.petrov ", "ivan.petrov+", "ivan_", "ivan  ", "ivan petro ", "1", "1 5 1 ", "151 2345678 ", "+49 (0) ", " ", FULL[:-1]):
        text = "@gmail.com proton 15123456789x petrov " + piece * (800000 // len(piece))
        start = time.time()
        caught(entry, text)
        start = time.time() - start
        if start > 1.5:
            check("fast: %a on %a..." % (entry, piece), False, "%.1f s" % start)
check("no text makes it slow", True)
finish()
