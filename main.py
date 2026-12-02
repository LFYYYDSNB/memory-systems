import json, math, re, collections

STOP = set("a an the is are was were be been being what whats what s how why when where which who whom whose do does did can could should would will shall may might i me my we our you your he she it its they them their this that these those there here of in on at to for from with by about as into through after over under between out up down off so too very just not no yes and or but if then than more most other some any only own same such no nor not only own same so than too very can will just don should now".split())

SYN = {
    'live': ['moved', 'reside', 'resides', 'lived', 'lives'],
    'lives': ['live', 'moved', 'reside'],
    'lived': ['live', 'moved'],
    'moved': ['live', 'lives', 'reside'],
    'reside': ['live', 'lives', 'moved'],
    'work': ['job', 'works'],
    'called': ['name', 'named'],
    'named': ['name', 'called'],
    'located': ['live', 'lives', 'based'],
    'based': ['live', 'located'],
}

def split_terms(s):
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', s)
    return [t for t in re.findall(r"[a-z0-9]+", s.lower()) if t]

def stem(t):
    if len(t) > 4 and t.endswith('ies'):
        return t[:-3] + 'y'
    if len(t) > 3 and t.endswith('ing'):
        t2 = t[:-3]
        if len(t2) > 2 and t2[-1] == t2[-2]:
            t2 = t2[:-1]
        return t2
    if len(t) > 3 and t.endswith('ed'):
        t2 = t[:-2]
        if len(t2) > 2 and t2[-1] == t2[-2]:
            t2 = t2[:-1]
        return t2
    if len(t) > 3 and t.endswith('es') and t[-3] not in 'aeiou':
        return t[:-2]
    if len(t) > 2 and t.endswith('s') and not t.endswith('ss'):
        return t[:-1]
    return t

def lev(a, b, cap=2):
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    if len(a) > len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = cur[0]
        for j, cb in enumerate(b, 1):
            v = min(prev[j] + 1, cur[j-1] + 1, prev[j-1] + (ca != cb))
            cur.append(v)
            if v < best: best = v
        if best > cap:
            return cap + 1
        prev = cur
    return prev[-1]

def eligible(e, req):
    a = e.get('attributes') or {}
    if e.get('owner') != req.get('user'): return False
    if a.get('epistemic_status') in ('superseded', 'archived'): return False
    if a.get('superseded_by'): return False
    if a.get('resolved_at'): return False
    if a.get('type') == 'question': return False
    if a.get('pinned'): return False
    sc = a.get('scope') or []
    if 'user:universal' in sc: return False
    qs = req.get('scope') or []
    if qs and sc:
        qdom = {s.split(':', 1)[1] if ':' in s else s for s in qs}
        edom = {s.split(':', 1)[1] if ':' in s else s for s in sc}
        if not (qdom & edom): return False
    return True

def _fields(e):
    """Returns (content_tokens, name_tokens) where name covers canonical_name + aliases + whole forms."""
    a = e.get('attributes') or {}
    content = split_terms(e.get('content', '') or '')
    name = split_terms(a.get('canonical_name') or '')
    cn = (a.get('canonical_name') or '').lower()
    if cn: name.append(re.sub(r'[^a-z0-9]', '', cn))
    for al in (a.get('aliases') or []):
        name += split_terms(al)
        name.append(re.sub(r'[^a-z0-9]', '', al.lower()))
    return content, name

def _score(qt, evs):
    """BM25+fuzzy scores. Returns list of (score, event).
    Exact + synonym match anywhere. Stem/prefix/lev match name/alias tokens only,
    and lev/prefix require the first two characters to agree (prefix guard)."""
    if not evs: return []
    docs = [_fields(e) for e in evs]
    flat = [c + n * 3 for (c, n) in docs]
    name_only = [set(n) for (c, n) in docs]
    N = len(flat)
    df = collections.Counter()
    for doc in flat:
        for t in set(doc): df[t] += 1
    avgdl = sum(len(d) for d in flat) / max(1, N)
    idf = {t: math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5)) for t in df}
    all_toks = set()
    for doc in flat: all_toks |= set(doc)
    name_toks = set()
    for s in name_only: name_toks |= s
    stem_map = {}
    for t in name_toks: stem_map.setdefault(stem(t), []).append(t)
    qmatch = {}  # term -> list of (matched_token, credit, is_name_only)
    for t in set(qt):
        if t in all_toks:
            qmatch[t] = [(t, 1.0, False)]
            continue
        cands = []
        # synonym (any field)
        if t in SYN:
            for s2 in SYN[t]:
                if s2 in all_toks:
                    cands.append((s2, 0.7, False))
        # stem on name/alias tokens only
        st = stem(t)
        if st in stem_map:
            cands += [(x, 0.7, True) for x in stem_map[st]]
        # prefix + lev on name/alias tokens only, with 2-char prefix guard
        if len(t) >= 2:
            for dt in name_toks:
                if dt[:2] != t[:2]:
                    continue
                if abs(len(dt) - len(t)) > 2:
                    continue
                if len(t) >= 4 and (dt.startswith(t) or t.startswith(dt)):
                    cands.append((dt, 0.8, True))
                    continue
                d = lev(t, dt, 2)
                if d <= 2:
                    sim = 1 - d / max(len(t), len(dt))
                    if sim >= 0.7:
                        cands.append((dt, 0.6 * sim, True))
        qmatch[t] = cands
    out = []
    for idx, doc in enumerate(flat):
        dl = len(doc); tf = collections.Counter(doc); s = 0.0
        for t in set(qt):
            best = 0.0
            for mt, credit, name_only_flag in qmatch.get(t, []):
                # name-only matches only count if the token is in this doc's name field
                if name_only_flag and mt not in name_only[idx]:
                    continue
                if mt in tf:
                    v = credit * idf.get(mt, 0) * (tf[mt] * 2.2) / (tf[mt] + 1.2 * (1 - 0.75 + 0.75 * dl / avgdl))
                    if v > best: best = v
            s += best
        out.append((s, evs[idx]))
    return out

OVERVIEW = ['overview', 'summarize', 'summarise', "what's our stack", 'what is our stack',
            'what tools do we use', 'what are my preferences', 'give me an overview',
            'what do we use', 'tell me everything', 'what do you know about me']
OPENQ = ['open question', 'open questions', 'unresolved decision', 'unresolved decisions',
         'any unresolved', 'any open']

def solve(case):
    req = case.get('request') or {}
    q = (req.get('query') or '')
    ql = q.lower()
    if not q.strip():
        return []
    if any(p in ql for p in OPENQ):
        return []
    if any(p in ql for p in OVERVIEW):
        return []
    events = case.get('events') or []
    elig = [e for e in events if eligible(e, req)]
    if not elig:
        return []
    qt = [t for t in split_terms(q) if t not in STOP]
    if not qt:
        return []
    esc = sorted(_score(qt, elig), key=lambda x: (-x[0], x[1].get('sequence', 0)))
    etop = esc[0][0]
    if etop < 1.0:
        return []
    inelig = [e for e in events if not eligible(e, req)]
    if inelig:
        isc = sorted(_score(qt, inelig), key=lambda x: -x[0])
        itop, itop_ev = isc[0]
        if itop > 0 and etop > 0 and itop / etop > 3.0:
            a = itop_ev.get('attributes') or {}
            sc = a.get('scope') or []
            if 'user:universal' in sc or a.get('resolved_at') or a.get('superseded_by') or a.get('epistemic_status') in ('superseded', 'archived'):
                return []
            # The query names a pinned entity by its canonical name: the question
            # targets that pinned fact, which never surfaces as retrieved evidence.
            if a.get('pinned'):
                # all tokens of the pinned event's canonical name must appear in
                # the query (a single distinctive name, not a shared generic word)
                name_toks = set(split_terms(a.get('canonical_name') or ''))
                if name_toks and name_toks <= set(qt):
                    return []
    ranked = [e for _, e in esc]
    by_id = {e['id']: e for e in events}
    extra = []
    for e in ranked[:3]:
        a = e.get('attributes') or {}
        if a.get('type') == 'relation':
            for pid in (a.get('participants') or []):
                p = by_id.get(pid)
                if p is not None and p in elig and p not in ranked:
                    extra.append(p)
    out = ranked[:10]
    for p in extra:
        if len(out) >= 10: break
        out.append(p)
    return [e['id'] for e in out[:10]]

# ---------------------------------------------------------------------------
# Entry point: one case in, one answer out (make.fun program/v1 protocol).
#
# The sandbox mounts exactly one case file at /input/<id>.in; this program
# writes the ranked evidence ids as a JSON array to /output/<id>.out.
# For local testing, MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR override the
# directories, and argv[1] / argv[2] may name the input and output files.
# ---------------------------------------------------------------------------
import os
import sys

def _main():
    in_dir = os.environ.get('MAKEFUN_INPUT_DIR', '/input')
    out_dir = os.environ.get('MAKEFUN_OUTPUT_DIR', '/output')
    in_path = None
    out_path = None
    if len(sys.argv) >= 2:
        in_path = sys.argv[1]
    if len(sys.argv) >= 3:
        out_path = sys.argv[2]
    if in_path is None:
        names = sorted(n for n in os.listdir(in_dir) if n.endswith('.in'))
        if not names:
            return 1
        in_path = os.path.join(in_dir, names[0])
    if out_path is None:
        base = os.path.basename(in_path)
        stem = base[:-3] if base.endswith('.in') else base
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, stem + '.out')
    with open(in_path, 'r', encoding='utf-8') as f:
        case = json.load(f)
    ids = solve(case)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(json.dumps(ids, ensure_ascii=False))
    return 0

if __name__ == '__main__':
    sys.exit(_main())
