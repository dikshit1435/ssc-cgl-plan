"""Find how an official Hindi text writes a name that the English text gives (no AI, no dictionary).

Both scripts are reduced to a "consonant skeleton" (vowels dropped, similar sounds merged), e.g.
  'Anurag Kumar' -> ['NRG', 'KMR']      'अनुराग कुमार' -> ['NRG', 'KMR']
A name is found only when ALL its words match consecutive Hindi words, in order, and the match is unique.
The Hindi spelling shown to students is then copied from the official Hindi text, never generated.
"""
import functools
import re

DEV = {
    "क": "K", "ख": "K", "ग": "G", "घ": "G", "ङ": "N", "च": "C", "छ": "C", "ज": "J", "झ": "J", "ञ": "N",
    "ट": "T", "ठ": "T", "ड": "D", "ढ": "D", "ण": "N", "त": "T", "थ": "T", "द": "D", "ध": "D", "न": "N",
    "प": "P", "फ": "P", "ब": "B", "भ": "B", "म": "M", "य": "Y", "र": "R", "ल": "L", "ळ": "L", "व": "V",
    "श": "S", "ष": "S", "स": "S", "ह": "H", "ं": "N", "ॅ": "", "ऑ": "", "ॉ": "",
}
NUKTA = {"क़": "K", "ख़": "K", "ग़": "G", "ज़": "J", "ड़": "R", "ढ़": "R", "फ़": "P", "य़": "Y"}
LETTER_HI = {"A": "ए", "B": "बी", "C": "सी", "D": "डी", "E": "ई", "F": "एफ", "G": "जी", "H": "एच", "I": "आई",
             "J": "जे", "K": "के", "L": "एल", "M": "एम", "N": "एन", "O": "ओ", "P": "पी", "Q": "क्यू", "R": "आर",
             "S": "एस", "T": "टी", "U": "यू", "V": "वी", "W": "डब्ल्यू", "X": "एक्स", "Y": "वाई", "Z": "जेड"}
DIGRAPH = [("ksh", "KS"), ("chh", "C"), ("ch", "C"), ("sh", "S"), ("th", "T"), ("dh", "D"), ("kh", "K"), ("gh", "G"),
           ("ph", "P"), ("bh", "B"), ("jh", "J"), ("zh", "L"), ("ck", "K"), ("qu", "KV")]
SINGLE = {"b": "B", "c": "K", "d": "D", "f": "P", "g": "G", "h": "H", "j": "J", "k": "K", "l": "L", "m": "M", "n": "N",
          "p": "P", "q": "K", "r": "R", "s": "S", "t": "T", "v": "V", "w": "V", "x": "KS", "y": "Y", "z": "J"}


def collapse(s):
    return re.sub(r"(.)\1+", r"\1", s)


@functools.lru_cache(maxsize=50000)
def skel_latin(w):
    w = re.sub(r"[^a-z]", "", w.lower())
    out, i = [], 0
    while i < len(w):
        for dg, cl in DIGRAPH:
            if w.startswith(dg, i):
                out.append(cl)
                i += len(dg)
                break
        else:
            ch = w[i]
            if ch == "c" and i + 1 < len(w) and w[i + 1] in "eiy":
                out.append("S")
            else:
                out.append(SINGLE.get(ch, ""))
            i += 1
    return collapse("".join(out))


@functools.lru_cache(maxsize=200000)
def skel_dev(w):
    out = []
    for i, ch in enumerate(w):
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if nxt == "़":
            out.append(NUKTA.get(ch + nxt, DEV.get(ch, "")))
        elif ch in NUKTA:
            out.append(NUKTA[ch])
        else:
            out.append(DEV.get(ch, ""))
    return collapse("".join(out))


def _dist(a, b):
    """Edit distance where M/N and B/V count as the same sound."""
    eq = lambda x, y: x == y or {x, y} in ({"M", "N"}, {"B", "V"}, {"D", "R"}, {"S", "C"}, {"J", "G"})
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if eq(x, y) else 1)))
        prev = cur
    return prev[-1]


@functools.lru_cache(maxsize=500000)
def _tok_match(lat, dev):
    if re.fullmatch(r"[A-Z]\.?", lat):
        return dev.strip(".") == LETTER_HI[lat[0]]
    a, b = skel_latin(lat), skel_dev(dev)
    if not a or not b:
        return False
    if len(a) <= 2:
        return _dist(a, b) == 0 or _dist(a.rstrip("Y"), b.rstrip("Y")) == 0
    return _dist(a, b) <= (1 if len(a) <= 5 else 2)


def hindi_name(name, hindi_text):
    """'Anurag Kumar' + Hindi text -> 'अनुराग कुमार' (as written there), or None when not found / not unique."""
    if not name or not hindi_text:
        return None
    toks = [t for t in re.split(r"[\s]+", name.replace(".", ". ").strip()) if t and t not in (".",)]
    toks = [t for t in toks if re.search(r"[A-Za-z]", t)]
    if not toks or all(re.fullmatch(r"[A-Z]\.?", t) for t in toks):
        return None
    words = list(re.finditer(r"[ऀ-ॿ]+", hindi_text))
    found = set()
    n = len(toks)
    first = toks[0]
    for i in range(len(words) - n + 1):
        if not _tok_match(first, words[i].group(0)):
            continue
        win = words[i:i + n]
        gap_ok = all(re.fullmatch(r"[\s.\-]*", hindi_text[win[k].end():win[k + 1].start()]) for k in range(n - 1))
        if gap_ok and all(_tok_match(t, w.group(0)) for t, w in zip(toks, win)):
            found.add(hindi_text[win[0].start():win[-1].end()])
    if len(found) == 1:
        return found.pop()
    return None


def same_name_in(name, hindi_text):
    return hindi_name(name, hindi_text) is not None
