"""latch matcher: scores transcript text against every registered hook phrase.

Written in Flint's typed subset: top-level functions over lists of str/int/float, no classes,
exceptions or None. The registry arrives as flat parallel lists (built by prepare()), and rank()
scores a whole batch of utterances in one call, so a native build converts the registry once
per batch instead of once per utterance.

Text is handled byte-for-byte the same under Flint (byte strings) and CPython (unicode): only
ASCII letters and digits form tokens, and every code point / byte >= 128 is a separator. The CLI
folds accents to ASCII before calling in, so this rule only matters for text it could not fold.

Standalone drivers (Flint's whole-program mode cannot import a local module, so they live here):
  flint run matcher.py case < tests/cases/x.case     ranked output for a test case
  flint run matcher.py bench [hooks] [utterances]     synthetic benchmark, prints a checksum
"""
import sys

MAXTOK = 48     # utterance tokens considered for scoring (a {text:rest} slot still takes the full tail)
APPK = 4        # longest app name, in tokens
COMMIT = 0.8
SUGGEST = 0.5
TOPK = 3

FILLERS = " please pls can could would will you u the a an to me my for hey latch ok okay um uh er like just now and percent "
UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety"

# match codes
NONE = 0
EXACT = 1
PREFIX = 2
FUZZY = 3
PHONETIC = 4

# DP operations
OP_SKIP = 1
OP_MISS = 2
OP_LIT = 3
OP_INT = 4
OP_APP = 5
OP_TEXT = 6


def tokenize(text):
    """Lowercase ASCII word tokens with their [start, end) offsets. Apostrophes join ("what's" -> "whats")."""
    toks: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    cur = ""
    st = -1
    last = 0
    for i in range(len(text)):
        o = ord(text[i])
        if o == 39 and st >= 0:
            continue
        if 65 <= o <= 90:
            o = o + 32
        if (97 <= o <= 122) or (48 <= o <= 57):
            if st < 0:
                st = i
            cur += chr(o)
            last = i + 1
        elif st >= 0:
            toks.append(cur)
            starts.append(st)
            ends.append(last)
            cur = ""
            st = -1
    if st >= 0:
        toks.append(cur)
        starts.append(st)
        ends.append(last)
    return toks, starts, ends


def is_filler(t):
    return (" " + t + " ") in FILLERS


def edit1(a, b):
    """True when a and b are one edit apart: an insert, delete, substitution or swap of two
    neighbouring letters (optimal-string-alignment distance 1)."""
    la = len(a)
    lb = len(b)
    if la == lb:
        first = -1
        second = -1
        for i in range(la):
            if a[i] != b[i]:
                if first < 0:
                    first = i
                elif second < 0:
                    second = i
                else:
                    return False
        if first < 0:
            return False
        if second < 0:
            return True
        return second == first + 1 and a[first] == b[second] and a[second] == b[first]
    if la - lb != 1 and lb - la != 1:
        return False
    s = a
    l = b
    if la > lb:
        s = b
        l = a
    i = 0
    j = 0
    skipped = False
    while i < len(s) and j < len(l):
        if s[i] == l[j]:
            i += 1
            j += 1
        else:
            if skipped:
                return False
            skipped = True
            j += 1
    return True


def phonetic(w):
    """A small sound-alike key: ph->f, gh silent, c->k/s, z->s, v->f, d->t, a final e is silent, and
    every run of vowels becomes one "a" (so "foto" ~ "photo" and "nite" ~ "night", but "calc" != "clock")."""
    if len(w) == 0 or w.isdigit():
        return w
    s = w.replace("ph", "f").replace("ck", "k").replace("gh", "").replace("sh", "X").replace("ch", "X")
    s = s.replace("th", "0").replace("wh", "w").replace("qu", "kw")
    if s.startswith("kn") or s.startswith("wr") or s.startswith("ps"):
        s = s[1:]
    if len(s) > 3 and s.endswith("e"):
        s = s[:len(s) - 1]
    out = ""
    last = ""
    for i in range(len(s)):
        c = s[i]
        piece = c
        if c == "c":
            piece = "k"
            if i + 1 < len(s) and s[i + 1] in "eiy":
                piece = "s"
        elif c == "q" or c == "g":
            piece = "k"
        elif c == "x":
            piece = "ks"
        elif c == "z":
            piece = "s"
        elif c == "v":
            piece = "f"
        elif c == "d":
            piece = "t"
        elif c in "aeiouy":
            piece = "a"
        elif (c == "h" or c == "w") and i > 0:
            continue
        if piece != last:
            out += piece
        last = piece
    return out


def sim_code(u, uk, p, pk, partial):
    """How utterance token u (key uk) matches phrase token p (key pk); partial: u is still being spoken."""
    if u == p:
        return EXACT
    if partial and len(u) < len(p) and p.startswith(u):
        return PREFIX
    if len(u) >= 4 and len(p) >= 4:
        if edit1(u, p):
            return FUZZY
        if len(uk) >= 3 and uk == pk:
            return PHONETIC
    return NONE


def credit(code, ulen, plen):
    if code == EXACT:
        return 1.0
    if code == PREFIX:
        return 0.4 + 0.5 * ulen / plen
    if code == FUZZY:
        return 0.85
    if code == PHONETIC:
        return 0.8
    return 0.0


def how_name(code):
    if code == EXACT:
        return "exact"
    if code == PREFIX:
        return "prefix"
    if code == FUZZY:
        return "fuzzy"
    if code == PHONETIC:
        return "phonetic"
    return "none"


def index_of(words, w):
    for i in range(len(words)):
        if words[i] == w:
            return i
    return -1


def parse_int_at(toks, j, n, units, tens):
    """(value, tokens used) for an integer starting at toks[j]: digits (up to 9) or number words."""
    t = toks[j]
    if t.isdigit():
        if len(t) <= 9:
            return int(t), 1
        return 0, 0
    u = index_of(units, t)
    if u >= 0:
        if j + 1 < n and toks[j + 1] == "hundred" and u > 0:
            return u * 100, 2
        return u, 1
    if t == "hundred":
        return 100, 1
    tn = index_of(tens, t)
    if tn >= 2:
        if j + 1 < n:
            v = index_of(units, toks[j + 1])
            if 1 <= v <= 9:
                return tn * 10 + v, 2
        return tn * 10, 1
    return 0, 0


def slot_kind(typ):
    if typ == "int":
        return 1
    if typ == "appname" or typ == "app":
        return 2
    return 3


def prepare(phrases, phrase_hook, app_alias, app_canon):
    """Flattens phrases (with {name:type} slots) and app names into the parallel lists rank() takes.

    Index 0 of the vocabulary and of the app table is a sentinel that never matches, so no list is
    ever empty (an empty list has no type signature in Flint's hybrid mode)."""
    ph_hook: list[int] = []
    ph_start: list[int] = []
    ph_len: list[int] = []
    ph_w: list[float] = []
    pt_kind: list[int] = []
    pt_vid: list[int] = []
    pt_w: list[float] = []
    pt_name: list[str] = []
    voc = [""]
    voc_key = [""]
    vid = {"": 0}
    for p in range(len(phrases)):
        text = phrases[p]
        start = len(pt_kind)
        total = 0.0
        i = 0
        seg_start = 0
        while i <= len(text):
            if i == len(text) or text[i] == "{":
                toks, ss, ee = tokenize(text[seg_start:i])
                for t in toks:
                    if t not in vid:
                        vid[t] = len(voc)
                        voc.append(t)
                        voc_key.append(phonetic(t))
                    w = 1.0
                    if is_filler(t):
                        w = 0.3
                    pt_kind.append(0)
                    pt_vid.append(vid[t])
                    pt_w.append(w)
                    pt_name.append(t)
                    total += w
                if i == len(text):
                    break
                close = text.find("}", i)
                if close < 0:
                    close = len(text)
                inner = text[i + 1:close]
                colon = inner.find(":")
                name = inner.strip()
                typ = "rest"
                if colon >= 0:
                    name = inner[:colon].strip()
                    typ = inner[colon + 1:].strip()
                pt_kind.append(slot_kind(typ))
                pt_vid.append(0)
                pt_w.append(1.0)
                pt_name.append(name)
                total += 1.0
                i = close + 1
                seg_start = i
            else:
                i += 1
        ph_hook.append(phrase_hook[p])
        ph_start.append(start)
        ph_len.append(len(pt_kind) - start)
        ph_w.append(total)
    app_tok = [""]
    app_key = [""]
    app_start = [0]
    app_len = [1]
    app_name = [""]
    for a in range(len(app_alias)):
        toks, ss, ee = tokenize(app_alias[a])
        if len(toks) == 0 or len(toks) > APPK:
            continue
        app_start.append(len(app_tok))
        app_len.append(len(toks))
        app_name.append(app_canon[a])
        for t in toks:
            app_tok.append(t)
            app_key.append(phonetic(t))
    return (ph_hook, ph_start, ph_len, ph_w, pt_kind, pt_vid, pt_w, pt_name, voc, voc_key,
            app_tok, app_key, app_start, app_len, app_name)


def relax(reach, cred, ext, par, op, det, src, dst, cv, ev, o, d):
    if reach[dst] == 0 or cv - 0.5 * ev > cred[dst] - 0.5 * ext[dst]:
        reach[dst] = 1
        cred[dst] = cv
        ext[dst] = ev
        par[dst] = src
        op[dst] = o
        det[dst] = d


def align(s0, m, n, toks, filler, vs, num_len, appc, pt_kind, pt_vid, pt_w, voc, growing, partial,
          reach, cred, ext, par, op, det):
    """Best monotone alignment of phrase tokens s0..s0+m-1 against utterance tokens 0..n-1.
    growing: the utterance isn't final. partial: also, its last token is still being spoken.

    Objective: credit earned minus 0.5 per skipped non-filler utterance token. Ties keep the first
    path found, so the result is deterministic. Returns (credit, extra tokens) of the best path."""
    w = n + 1
    for c in range((m + 1) * w):
        reach[c] = 0
    reach[0] = 1
    cred[0] = 0.0
    ext[0] = 0
    for i in range(m + 1):
        for j in range(n + 1):
            c = i * w + j
            if reach[c] == 0:
                continue
            cv = cred[c]
            ev = ext[c]
            if j < n:
                e2 = ev + 1
                if filler[j] == 1:
                    e2 = ev
                relax(reach, cred, ext, par, op, det, c, c + 1, cv, e2, OP_SKIP, 0)
            if i < m:
                t = s0 + i
                kind = pt_kind[t]
                nxt = (i + 1) * w + j
                relax(reach, cred, ext, par, op, det, c, nxt, cv, ev, OP_MISS, 0)
                if j < n:
                    if kind == 0:
                        v = pt_vid[t]
                        code = vs[v * n + j]
                        if code > 0:
                            got = pt_w[t] * credit(code, len(toks[j]), len(voc[v]))
                            relax(reach, cred, ext, par, op, det, c, nxt + 1, cv + got, ev, OP_LIT, code)
                    elif kind == 1:
                        if num_len[j] > 0:
                            relax(reach, cred, ext, par, op, det, c, nxt + num_len[j], cv + 1.0, ev, OP_INT, num_len[j])
                    elif kind == 2:
                        for k in range(1, APPK + 1):
                            if j + k <= n and appc[j * APPK + k - 1] > 0.0:
                                relax(reach, cred, ext, par, op, det, c, nxt + k, cv + appc[j * APPK + k - 1], ev, OP_APP, k)
                    elif cv > 0.0 and (not growing or op[c] != OP_MISS):
                        # Free text only counts once something before it matched, so "{text}" can't win on its own.
                        # While the utterance is still growing, free text can't start right after a phrase word
                        # the speaker hasn't said (yet): "search for fl" must not read "for fl" as the search
                        # text. And free text that is nothing but a half-spoken word earns only the least
                        # prefix credit, so "new note ab" reads "ab" as the start of "about".
                        tc = 1.0
                        if partial and j == n - 1:
                            tc = 0.4
                        relax(reach, cred, ext, par, op, det, c, (i + 1) * w + n, cv + tc, ev, OP_TEXT, n - j)
    last = m * w + n
    return cred[last], ext[last]


def can_score(s0, m, pt_kind, pt_vid, vhit, any_num, any_app):
    """A phrase can only score above 0 if one of its literals or int/app slots matches something.
    (A rest slot needs an earlier match.) Most phrases fail this, so their DP is skipped."""
    for t in range(s0, s0 + m):
        k = pt_kind[t]
        if k == 0 and vhit[pt_vid[t]] == 1:
            return True
        if k == 1 and any_num == 1:
            return True
        if k == 2 and any_app == 1:
            return True
    return False


def rank(utts, finals, ph_hook, ph_start, ph_len, ph_w, pt_kind, pt_vid, pt_w, pt_name, voc, voc_key,
         app_tok, app_key, app_start, app_len, app_name, n_hooks, hook_on, top_k):
    """Ranks hooks for every utterance. finals[u] == 0 means utterance u may still be growing, so
    its last token gets prefix credit. hook_on[h] == 0 leaves hook h out (it is scoped to apps that
    aren't frontmost). Returns flat result lists: per utterance res_count[u] results,
    each with hook, phrase, score, why, res_holes[r] and res_nslots[r] slots (name, value, start,
    end offsets). res_holes[r] counts what keeps a result from committing whatever its score: slots
    the best path left unfilled (the action would have a hole), and a free-text slot in an utterance
    that isn't final yet (the text is still growing)."""
    units = UNITS.split()
    tens = TENS.split()
    maxm = 0
    for p in range(len(ph_len)):
        if ph_len[p] > maxm:
            maxm = ph_len[p]
    res_count: list[int] = []
    res_hook: list[int] = []
    res_phrase: list[int] = []
    res_score: list[float] = []
    res_why: list[str] = []
    res_nslots: list[int] = []
    res_holes: list[int] = []
    slot_name: list[str] = []
    slot_val: list[str] = []
    slot_start: list[int] = []
    slot_end: list[int] = []
    for u in range(len(utts)):
        text = utts[u]
        toks, starts, ends = tokenize(text)
        ntot = len(toks)
        n = ntot
        if n > MAXTOK:
            n = MAXTOK
        partial = finals[u] == 0 and ntot > 0 and n == ntot and ends[ntot - 1] == len(text)
        keys: list[str] = []
        filler: list[int] = []
        num_val: list[int] = []
        num_len: list[int] = []
        for j in range(n):
            keys.append(phonetic(toks[j]))
            filler.append(1 if is_filler(toks[j]) else 0)
            nv, nl = parse_int_at(toks, j, n, units, tens)
            num_val.append(nv)
            num_len.append(nl)
        # every vocabulary word against every utterance token, once per utterance
        vs = [0] * (len(voc) * n)
        vhit = [0] * len(voc)
        for v in range(1, len(voc)):
            for j in range(n):
                code = sim_code(toks[j], keys[j], voc[v], voc_key[v], partial and j == n - 1)
                vs[v * n + j] = code
                if code > 0:
                    vhit[v] = 1
        # These flag loops read the flag too, so Flint's hybrid loop outlining (which runs rank's loops
        # on their own when rank itself falls back to Python) passes it in instead of losing it.
        any_num = 0
        for j in range(n):
            if any_num == 0 and num_len[j] > 0:
                any_num = 1
        # best app for each (start token, token count)
        appc = [0.0] * (n * APPK)
        appi = [0] * (n * APPK)
        appw = [0] * (n * APPK)
        for a in range(1, len(app_start)):
            L = app_len[a]
            a0 = app_start[a]
            for j in range(n):
                tot = 0.0
                worst = EXACT
                kmax = L
                if n - j < kmax:
                    kmax = n - j
                for k in range(1, kmax + 1):
                    q = j + k - 1
                    code = sim_code(toks[q], keys[q], app_tok[a0 + k - 1], app_key[a0 + k - 1], partial and q == n - 1)
                    if code == NONE:
                        break
                    tot += credit(code, len(toks[q]), len(app_tok[a0 + k - 1]))
                    if code > worst:
                        worst = code
                    if k == L or (partial and q == n - 1):
                        cr = tot / L
                        how = worst
                        if k < L:
                            how = PREFIX
                        idx = j * APPK + k - 1
                        if cr > appc[idx]:
                            appc[idx] = cr
                            appi[idx] = a
                            appw[idx] = how
        any_app = 0
        for idx in range(n * APPK):
            if any_app == 0 and appc[idx] > 0.0:
                any_app = 1
        size = (maxm + 1) * (n + 1)
        reach = [0] * size
        cred = [0.0] * size
        ext = [0] * size
        par = [0] * size
        op = [0] * size
        det = [0] * size
        best = [0.0] * n_hooks
        best_p = [-1] * n_hooks
        for p in range(len(ph_start)):
            if hook_on[ph_hook[p]] == 0 or ph_w[p] <= 0.0:
                continue
            if not can_score(ph_start[p], ph_len[p], pt_kind, pt_vid, vhit, any_num, any_app):
                continue
            cr, ex = align(ph_start[p], ph_len[p], n, toks, filler, vs, num_len, appc, pt_kind, pt_vid, pt_w, voc, finals[u] == 0, partial,
                           reach, cred, ext, par, op, det)
            score = cr / (ph_w[p] + 0.5 * ex)
            h = ph_hook[p]
            if score > best[h]:
                best[h] = score
                best_p[h] = p
        order = sorted(range(n_hooks), key=lambda x: (-best[x], x))
        count = 0
        for h in order:
            if count >= top_k or best[h] <= 0.0:
                break
            p = best_p[h]
            s0 = ph_start[p]
            m = ph_len[p]
            align(s0, m, n, toks, filler, vs, num_len, appc, pt_kind, pt_vid, pt_w, voc, finals[u] == 0, partial,
                  reach, cred, ext, par, op, det)
            w = n + 1
            steps: list[int] = []
            c = m * w + n
            while c != 0:
                steps.append(c)
                c = par[c]
            items: list[str] = []
            nslots = 0
            holes = 0
            for s in range(len(steps) - 1, -1, -1):
                c = steps[s]
                o = op[c]
                d = det[c]
                i = par[c] // w
                j = par[c] % w
                if o == OP_SKIP:
                    items.append(toks[j] + (":filler" if filler[j] == 1 else ":extra"))
                elif o == OP_MISS:
                    t = s0 + i
                    if pt_kind[t] == 0:
                        items.append("[" + pt_name[t] + "]:missing")
                    else:
                        items.append("[{" + pt_name[t] + "}]:missing")
                        holes += 1
                elif o == OP_LIT:
                    word = voc[pt_vid[s0 + i]]
                    if d == EXACT:
                        items.append(word + ":exact")
                    else:
                        items.append(toks[j] + ">" + word + ":" + how_name(d))
                elif o == OP_INT:
                    used = "_".join(toks[j:j + d])
                    items.append(used + ">{" + pt_name[s0 + i] + "}:int")
                    slot_name.append(pt_name[s0 + i])
                    slot_val.append(str(num_val[j]))
                    slot_start.append(starts[j])
                    slot_end.append(ends[j + d - 1])
                    nslots += 1
                elif o == OP_APP:
                    idx = j * APPK + d - 1
                    used = "_".join(toks[j:j + d])
                    items.append(used + ">{" + pt_name[s0 + i] + "}:" + how_name(appw[idx]))
                    slot_name.append(pt_name[s0 + i])
                    slot_val.append(app_name[appi[idx]])
                    slot_start.append(starts[j])
                    slot_end.append(ends[j + d - 1])
                    nslots += 1
                elif o == OP_TEXT:
                    # free text runs from its first word to the end of the utterance (trailing space trimmed)
                    tail = len(text)
                    while tail > ends[ntot - 1] and text[tail - 1] in " \t\r\n":
                        tail -= 1
                    growing = ""
                    if finals[u] == 0:
                        growing = "..."
                        holes += 1
                    items.append("{" + pt_name[s0 + i] + "}:rest(" + str(ntot - j) + ")" + growing)
                    slot_name.append(pt_name[s0 + i])
                    slot_val.append(text[starts[j]:tail])
                    slot_start.append(starts[j])
                    slot_end.append(tail)
                    nslots += 1
            res_hook.append(h)
            res_phrase.append(p)
            res_score.append(best[h])
            res_why.append(" ".join(items))
            res_nslots.append(nslots)
            res_holes.append(holes)
            count += 1
        res_count.append(count)
    return (res_count, res_hook, res_phrase, res_score, res_why, res_nslots, res_holes,
            slot_name, slot_val, slot_start, slot_end)


def decision(score, holes):
    """2 commit, 1 suggest, 0 low. A result with an unfilled slot never commits."""
    if score >= COMMIT and holes == 0:
        return 2
    if score >= SUGGEST:
        return 1
    return 0


# ---------------------------------------------------------------- synthetic benchmark data

SYN_WORDS = ("open close show hide start stop play pause next previous skip mute louder quieter brighter dimmer "
             "lock unlock save print share copy paste undo redo zoom scroll search find call message mail send "
             "reply forward archive star flag mark read unread calendar meeting timer alarm reminder note list "
             "photo music video podcast radio weather news traffic map route home work office kitchen light "
             "lamp fan heater door window garage camera screen display volume brightness focus mode dark light "
             "theme wallpaper battery wifi bluetooth hotspot airplane printer scanner backup sync upload download "
             "folder file document desktop finder terminal browser tab bookmark history private incognito reader")
SYN_APPS = ("Safari,Notes,Mail,Calendar,Music,Photos,Messages,Maps,Reminders,Finder,Terminal,Preview,Xcode,"
            "Slack,Spotify,Google Chrome,Visual Studio Code,Microsoft Word,Microsoft Excel,Keynote,Pages,Numbers,"
            "Zoom,Discord,Figma,Notion,Obsidian,Arc,Firefox,System Settings,Activity Monitor,App Store,"
            "FaceTime,Podcasts,TextEdit,Calculator,Weather,Clock,Books,Contacts")


def rnd(st, m):
    """Deterministic LCG step (products stay inside 64 bits); returns a value in [0, m)."""
    st[0] = (st[0] * 1103515245 + 12345) % 2147483648
    return (st[0] // 65536) % m


def synth(nhooks, nutts, seed):
    """Synthetic registry (nhooks hooks, 1-3 phrases each) and nutts noisy utterances."""
    words = SYN_WORDS.split()
    apps = SYN_APPS.split(",")
    st = [seed]
    phrases: list[str] = []
    phrase_hook: list[int] = []
    for h in range(nhooks):
        nph = 1 + rnd(st, 3)
        for q in range(nph):
            nw = 1 + rnd(st, 3)
            parts: list[str] = []
            for k in range(nw):
                parts.append(words[rnd(st, len(words))])
            r = rnd(st, 10)
            if r == 0:
                parts.append("{n:int}")
            elif r == 1:
                parts.append("{app:appname}")
            elif r == 2:
                parts.append("{text:rest}")
            phrases.append(" ".join(parts))
            phrase_hook.append(h)
    utts: list[str] = []
    finals: list[int] = []
    for u in range(nutts):
        p = rnd(st, len(phrases))
        toks = phrases[p].split(" ")
        out: list[str] = []
        noise = rnd(st, 20)
        if noise < 3:
            out.append("please")
        if noise == 3:
            out.append("can you")
        for t in toks:
            if t == "{n:int}":
                out.append(str(rnd(st, 100)))
            elif t == "{app:appname}":
                out.append(apps[rnd(st, len(apps))])
            elif t == "{text:rest}":
                out.append(words[rnd(st, len(words))] + " " + words[rnd(st, len(words))])
            elif noise >= 4 and noise < 7 and len(t) > 4 and len(out) == 0:
                k = 1 + rnd(st, len(t) - 2)
                out.append(t[:k] + "x" + t[k + 1:])
            else:
                out.append(t)
        text = " ".join(out)
        final = 1
        if noise >= 7 and noise < 10 and len(text) > 6:
            text = text[:len(text) - 2]
            final = 0
        if noise == 10:
            text = words[rnd(st, len(words))] + " " + words[rnd(st, len(words))] + " banana"
        utts.append(text)
        finals.append(final)
    return phrases, phrase_hook, utts, finals


# ---------------------------------------------------------------- standalone drivers

def show_results(utts, finals, ids, res):
    res_count, res_hook, res_phrase, res_score, res_why, res_nslots, res_holes, slot_name, slot_val, slot_start, slot_end = res
    r = 0
    s = 0
    for u in range(len(utts)):
        state = "final" if finals[u] == 1 else "partial"
        print("utt " + state + " [" + utts[u] + "]")
        if res_count[u] == 0:
            print("  (no candidates)")
        for k in range(res_count[u]):
            sc = res_score[r]
            mark = "      "
            d = decision(sc, res_holes[r])
            if d == 2:
                mark = "COMMIT"
            elif d == 1:
                mark = "maybe "
            slots: list[str] = []
            for q in range(res_nslots[r]):
                slots.append(slot_name[s] + "=" + slot_val[s])
                s += 1
            print(f"  {k + 1}. {sc:.4f} {mark} {ids[res_hook[r]]} p{res_phrase[r]} [" + "; ".join(slots) + "] " + res_why[r])
            r += 1


def front_matches(scope, front):
    """True when a hook scoped to scope (comma-separated app names or bundle ids, "" = every app)
    is active with front frontmost. Case-insensitive."""
    if scope == "":
        return True
    f = front.strip().lower()
    for s in scope.split(","):
        if s.strip().lower() == f:
            return True
    return False


def run_case(data):
    ids: list[str] = []
    hook_front: list[str] = []
    utt_front: list[str] = []
    front = ""
    phrases: list[str] = []
    phrase_hook: list[int] = []
    app_alias: list[str] = []
    app_canon: list[str] = []
    utts: list[str] = []
    finals: list[int] = []
    for raw in data.split("\n"):
        line = raw.rstrip("\r")
        if line.startswith("app "):
            body = line[4:]
            eq = body.find("=")
            if eq >= 0:
                app_alias.append(body[:eq].strip())
                app_canon.append(body[eq + 1:].strip())
            else:
                app_alias.append(body.strip())
                app_canon.append(body.strip())
        elif line.startswith("hook "):
            parts = line[5:].split("|")
            head = parts[0].strip()
            at = head.find("@")
            if at >= 0:
                ids.append(head[:at].strip())
                hook_front.append(head[at + 1:].strip())
            else:
                ids.append(head)
                hook_front.append("")
            for q in range(1, len(parts)):
                phrases.append(parts[q].strip())
                phrase_hook.append(len(ids) - 1)
        elif line.startswith("front "):
            front = line[6:].strip()
        elif line == "utt" or line.startswith("utt "):
            utts.append(line[4:])
            finals.append(0)
            utt_front.append(front)
        elif line == "final" or line.startswith("final "):
            utts.append(line[6:])
            finals.append(1)
            utt_front.append(front)
    reg = prepare(phrases, phrase_hook, app_alias, app_canon)
    ph_hook, ph_start, ph_len, ph_w, pt_kind, pt_vid, pt_w, pt_name, voc, voc_key, app_tok, app_key, app_start, app_len, app_name = reg
    for u in range(len(utts)):
        if u == 0 or utt_front[u] != utt_front[u - 1]:
            if utt_front[u] != "" or u > 0:
                print("front [" + utt_front[u] + "]")
        hook_on = [1 if front_matches(hook_front[h], utt_front[u]) else 0 for h in range(len(ids))]
        res = rank([utts[u]], [finals[u]], ph_hook, ph_start, ph_len, ph_w, pt_kind, pt_vid, pt_w, pt_name,
                   voc, voc_key, app_tok, app_key, app_start, app_len, app_name, len(ids), hook_on, TOPK)
        show_results([utts[u]], [finals[u]], ids, res)


def run_bench(nhooks, nutts):
    phrases, phrase_hook, utts, finals = synth(nhooks, nutts, 7)
    apps = SYN_APPS.split(",")
    reg = prepare(phrases, phrase_hook, apps, apps)
    ph_hook, ph_start, ph_len, ph_w, pt_kind, pt_vid, pt_w, pt_name, voc, voc_key, app_tok, app_key, app_start, app_len, app_name = reg
    res = rank(utts, finals, ph_hook, ph_start, ph_len, ph_w, pt_kind, pt_vid, pt_w, pt_name, voc, voc_key,
               app_tok, app_key, app_start, app_len, app_name, nhooks, [1] * nhooks, 1)
    print(bench_summary(len(phrases), utts, res[0], res[1], res[3]))


def bench_summary(nphrases, utts, res_count, res_hook, res_score):
    """One line that must be identical for every runtime: proves they computed the same ranking."""
    commits = 0
    hsum = 0
    total = 0.0
    r = 0
    for u in range(len(utts)):
        if res_count[u] > 0:
            hsum += res_hook[r] * (u + 1)
            total += res_score[r]
            if res_score[r] >= COMMIT:
                commits += 1
            r += res_count[u]
    return f"phrases={nphrases} utterances={len(utts)} commits={commits} hook_checksum={hsum} score_sum={total:.6f}"


if __name__ == "__main__":
    mode = "case"
    if len(sys.argv) > 1:
        mode = sys.argv[1]
    if mode == "bench":
        nh = 200
        nu = 1000
        if len(sys.argv) > 2:
            nh = int(sys.argv[2])
        if len(sys.argv) > 3:
            nu = int(sys.argv[3])
        run_bench(nh, nu)
    else:
        run_case(sys.stdin.read())
