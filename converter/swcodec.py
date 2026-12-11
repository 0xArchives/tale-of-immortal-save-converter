import gzip, struct, os, sys, io, re, json

# ============================================================
#  1. load the C# type table (from cpp2il_out Assembly-CSharp.dll)
# ============================================================
OWN = {}      # type -> [(name, ctype, serialized)]
BASE = {}     # type -> base type name
_HERE = os.path.dirname(os.path.abspath(__file__))
_tbl = json.load(open(os.path.join(_HERE, "types.json"), encoding="utf-8"))
for _c in _tbl["classes"]:
    OWN.setdefault(_c, [])
    BASE[_c] = _tbl.get("base", {}).get(_c, "System.Object")
for _c, _fl in _tbl["fields"].items():
    OWN.setdefault(_c, [])
    BASE.setdefault(_c, "System.Object")
    for _n, _ty in _fl:
        OWN[_c].append((_n, _ty, True))
ENUMS = set(_tbl["enums"])
for _e in ENUMS:
    BASE.setdefault(_e, "System.Enum")

def base_def(name):
    if not name: return None
    n = name.split("<")[0].replace("/", "+")
    if n in OWN: return n
    parts = n.split("+")
    for k in range(1, 5):
        for cand in ("+".join(parts[:-1] + [parts[-1] + "`" + str(k)]),
                     "+".join([parts[0] + "`" + str(k)] + parts[1:])):
            if cand in OWN: return cand
    return None

def _subst(ftype, mapping):
    for k, v in mapping.items():
        ftype = re.sub(r"\b%s\b" % re.escape(k), v, ftype)
    return ftype

def flat(tn):
    """serialized fields: own first, then up the base chain, with generic substitution"""
    res, seen = [], set()
    t, mapping = tn, {}
    while t and t in OWN and t not in seen:
        seen.add(t)
        res += [(fn, _subst(ft, mapping)) for (fn, ft, s) in OWN[t] if s]
        braw = BASE.get(t, "")
        btn = base_def(braw)
        if not btn: break
        bargs = [_subst(x, mapping).replace("/", "+") for x in generic(braw)[1]]
        mapping = {("T%d" % (i+1)): a for i, a in enumerate(bargs)}
        t = btn
    return res

def is_class(tn):
    return tn in OWN and tn not in ENUMS and BASE.get(tn) != "System.Enum" and not is_prim(tn)

# ---- field order: Switch schema is authoritative, types come from PC ----
SW = {}        # type -> [field names] from the switch file schema
PIDX = {}      # type -> {field: ctype}
OVERRIDE = {   # fields that exist on Switch but not in PC 154
    ("CacheMgr+CacheData+Data", "createCacheVer"): "System.Int32",
    ("CacheMgr+CacheData+Data", "saveCacheVer"): "System.Int32",
    ("CacheMgr+CacheData+Data", "saveTicks"): "System.Int64",
    ("CacheMgr+CacheData+Data", "cacheVersion"): "System.Int32",
}
OVERRIDE_ANY = {
    "objBuildData": "OPAQUE",
    "objEventData": "OPAQUE",
    "pluginsData": "OPAQUE",
    "modificationsData": "OPAQUE",
}

def _pidx(tn):
    if tn not in PIDX:
        PIDX[tn] = {fn: ft for fn, ft in flat(tn)}
    return PIDX[tn]

def fields_for(tn):
    names = SW.get(tn)
    if names is None:
        return flat(tn)
    idx = _pidx(tn)
    out = []
    for fn in names:
        ft = idx.get(fn) or OVERRIDE.get((tn, fn)) or OVERRIDE_ANY.get(fn)
        if ft is None:
            raise Err("no C# type for %s.%s" % (tn, fn))
        out.append((fn, ft))
    return out

PRIMS = {"System.Int32", "System.Int64", "System.Boolean", "System.Single", "System.Double",
         "System.Byte", "System.SByte", "System.Int16", "System.UInt16", "System.UInt32",
         "System.UInt64", "System.Char"}
def is_prim(tn): return tn in PRIMS or tn in ENUMS

def generic(tn):
    """'List`1[X]' -> ('List`1', ['X'])"""
    if "<" not in tn: return tn, []
    head = tn.split("<")[0]
    inner = tn[tn.index("<")+1:tn.rindex(">")]
    parts, depth, buf = [], 0, ""
    for ch in inner:
        if ch == "<": depth += 1
        elif ch == ">": depth -= 1
        if ch == "," and depth == 0:
            parts.append(buf.strip()); buf = ""
        else:
            buf += ch
    if buf.strip(): parts.append(buf.strip())
    return head, parts

# ============================================================
#  2. reader / writer
# ============================================================
class Err(Exception): pass

class R:
    def __init__(self, d, i=0): self.d, self.i = d, i
    def need(self, n):
        if self.i + n > len(self.d): raise Err("eof at %d need %d" % (self.i, n))
    def u8(self):
        self.need(1); v = self.d[self.i]; self.i += 1; return v
    def i32(self):
        self.need(4); v = struct.unpack_from("<i", self.d, self.i)[0]; self.i += 4; return v
    def i64(self):
        self.need(8); v = struct.unpack_from("<q", self.d, self.i)[0]; self.i += 8; return v
    def f32(self):
        self.need(4); v = struct.unpack_from("<f", self.d, self.i)[0]; self.i += 4; return v
    def f64(self):
        self.need(8); v = struct.unpack_from("<d", self.d, self.i)[0]; self.i += 8; return v
    def take(self, n):
        self.need(n); v = self.d[self.i:self.i+n]; self.i += n; return v

I32_W = {0: 4, 1: 1, 2: 2, 3: 2}
I32_SIGNED = {0: True, 1: False, 2: True, 3: False}

EXTRA_STRUCTS = {
    "UnityEngine.Vector2Int": [("x", "System.Int32"), ("y", "System.Int32")],
    "UnityEngine.Vector2": [("x", "System.Single"), ("y", "System.Single")],
    "UnityEngine.Vector3": [("x", "System.Single"), ("y", "System.Single"), ("z", "System.Single")],
    "UnityEngine.Vector4": [("x", "System.Single"), ("y", "System.Single"),
                            ("z", "System.Single"), ("w", "System.Single")],
    "UnityEngine.Color": [("r", "System.Single"), ("g", "System.Single"),
                          ("b", "System.Single"), ("a", "System.Single")],
}

def rd_int(r):
    tag = r.u8()
    if tag not in I32_W: raise Err("bad int tag 0x%02x at %d" % (tag, r.i-1))
    n = I32_W[tag]
    b = r.take(n)
    v = int.from_bytes(b, "little", signed=I32_SIGNED[tag])
    return {"t": "i", "v": v, "w": n, "tag": tag}

def rd_prim(r, ct):
    if ct == "System.Boolean":
        return {"t": "b", "v": r.u8() != 0}
    if ct == "System.Int64":
        return {"t": "l", "v": r.i64()}
    if ct == "System.Single":
        return {"t": "f", "v": r.f32()}
    if ct == "System.Double":
        return {"t": "d", "v": r.f64()}
    if ct in ("System.Byte", "System.SByte"):
        return {"t": "i", "v": struct.unpack("<b" if ct.endswith("SByte") else "<B", r.take(1))[0],
                "w": 1, "raw": True}
    if ct in ("System.Int16", "System.UInt16"):
        return rd_int(r)
    return rd_int(r)

def rd_string(r):
    """string payload: [int32 charCount][utf16]; the field wrapper adds the total"""
    n = r.i32()
    s = r.take(2*n).decode("utf-16-le", "surrogatepass")
    return {"t": "s", "v": s}

def rd_payload(r, ct):
    """a reference value: [len already stripped] body"""
    h, args = generic(ct)
    if ct == "System.String":
        return rd_string(r)
    if h == "System.Collections.Generic.List`1":
        cnt = r.i32()
        items = [rd_elem(r, args[0]) for _ in range(cnt)]
        return {"t": "list", "items": items, "et": args[0]}
    if h == "System.Collections.Generic.Dictionary`2":
        cnt = r.i32()
        keys = [rd_elem(r, args[0]) for _ in range(cnt)]
        vals = [rd_elem(r, args[1]) for _ in range(cnt)]
        return {"t": "dict", "keys": keys, "vals": vals, "kt": args[0], "vt": args[1]}
    if ct.endswith("[]"):
        et = ct[:-2]
        cnt = r.i32()
        return {"t": "list", "items": [rd_elem(r, et) for _ in range(cnt)], "et": et}
    if ct == "System.Object":
        return {"t": "obj_raw", "raw": r.take(len(r.d) - r.i)}
    if ct in EXTRA_STRUCTS:
        flag = r.u8()
        node = {"t": "st", "ct": ct, "flag": flag, "fields": []}
        if flag == 0:
            inner = r.i32(); start = r.i
            for _fn, ft in EXTRA_STRUCTS[ct]:
                node["fields"].append(rd_field(r, ft))
            if r.i - start != inner:
                raise Err("%s inner %d != %d" % (ct, r.i - start, inner))
        return node
    if h == "DataStruct`2":
        f1 = rd_field(r, args[0]); f2 = rd_field(r, args[1])
        return {"t": "struct", "fields": [f1, f2], "args": args}
    if is_class(ct):
        flag = r.u8()
        node = {"t": "o", "ct": ct, "flag": flag, "fields": []}
        if flag == 0:
            inner = r.i32()
            start = r.i
            for fn, ft in fields_for(ct):
                try:
                    node["fields"].append((fn, ft, rd_field(r, ft)))
                except Err as e:
                    raise Err("%s.%s: %s" % (ct.rsplit("+", 1)[-1], fn, e))
            if r.i - start != inner:
                raise Err("%s inner %d != %d" % (ct, r.i - start, inner))
        return node
    raise Err("unsupported payload type %r" % ct)

TRACE = []

def rd_field(r, ct):
    """a field value: primitives inline, references length-prefixed (0 == null)"""
    if TRACE is not None:
        TRACE.append((ct, r.i))
    if ct == "OPAQUE":
        n = r.i32()
        return {"t": "opaque", "raw": r.take(n)}
    if is_prim(ct):
        return rd_prim(r, ct)
    total = r.i32()
    if total == 0:
        return {"t": "null"}
    start = r.i
    v = rd_payload(r, ct)
    if r.i - start != total:
        raise Err("%r field total %d != consumed %d (at %d)" % (ct, total, r.i - start, start - 4))
    return v

def rd_elem(r, ct):
    """collection element / dict value: primitives inline, refs [1B flag][int32 len]..."""
    if is_prim(ct):
        return rd_prim(r, ct)
    h, args = generic(ct)
    if ct == "System.String":
        return rd_string(r)
    if ct in EXTRA_STRUCTS:
        return rd_payload(r, ct)
    if h == "System.Collections.Generic.List`1" or ct.endswith("[]"):
        return rd_payload(r, ct)
    if h == "System.Collections.Generic.Dictionary`2":
        return rd_payload(r, ct)
    if is_class(ct):
        flag = r.u8()
        node = {"t": "o", "ct": ct, "flag": flag, "fields": []}
        if flag == 0:
            inner = r.i32()
            start = r.i
            for fn, ft in fields_for(ct):
                try:
                    node["fields"].append((fn, ft, rd_field(r, ft)))
                except Err as e:
                    raise Err("%s.%s: %s" % (ct.rsplit("+", 1)[-1], fn, e))
            if r.i - start != inner:
                raise Err("elem %s inner %d != %d" % (ct, r.i - start, inner))
        return node
    if ct == "System.Object":
        raise Err("object element unsupported")
    raise Err("unsupported element type %r" % ct)

# ---------------- writer ----------------
def wr_int(w, v):
    if v.get("raw"):
        w.extend(int(v["v"]).to_bytes(1, "little", signed=True)); return
    tag = v.get("tag")
    if tag is None:
        n = v["w"]; tag = {4: 0, 1: 1, 2: 2}[n]
    n = I32_W[tag]
    w.append(tag)
    w.extend(int(v["v"]).to_bytes(n, "little", signed=I32_SIGNED[tag]))

def wr_prim(w, ct, v):
    if ct == "System.Boolean": w.append(1 if v["v"] else 0)
    elif ct == "System.Int64": w.extend(int(v["v"]).to_bytes(8, "little", signed=True))
    elif ct == "System.Single": w.extend(struct.pack("<f", v["v"]))
    elif ct == "System.Double": w.extend(struct.pack("<d", v["v"]))
    else: wr_int(w, v)

def wr_string(w, v):
    b = v["v"].encode("utf-16-le", "surrogatepass")
    w.extend(struct.pack("<i", len(b)//2))
    w.extend(b)

def wr_payload(w, ct, v):
    h, args = generic(ct)
    if ct == "System.String": return wr_string(w, v)
    if h.endswith("List`1") or ct.endswith("[]"):
        w.extend(struct.pack("<i", len(v["items"])))
        for it in v["items"]: wr_elem(w, v["et"], it)
        return
    if h.endswith("Dictionary`2"):
        w.extend(struct.pack("<i", len(v["keys"])))
        for k in v["keys"]: wr_elem(w, v["kt"], k)
        for x in v["vals"]: wr_elem(w, v["vt"], x)
        return
    if v["t"] == "obj_raw":
        w.extend(v["raw"]); return
    if v["t"] == "struct":
        for a, f in zip(v["args"], v["fields"]): wr_field(w, a, f)
        return
    if v["t"] == "st":
        w.append(v["flag"])
        if v["flag"] == 0:
            inner = []
            for (_fn, ft), f in zip(EXTRA_STRUCTS[v["ct"]], v["fields"]):
                wr_field(inner, ft, f)
            w.extend(struct.pack("<i", len(inner)))
            w.extend(inner)
        return
    if v["t"] == "o":
        w.append(v["flag"])
        if v["flag"] == 0:
            inner = []
            for fn, ft, fv in v["fields"]: wr_field(inner, ft, fv)
            w.extend(struct.pack("<i", len(inner)))
            w.extend(inner)
        return
    raise Err("cannot write payload %r" % ct)

def wr_field(w, ct, v):
    if ct == "OPAQUE":
        raw = v.get("raw") or b""
        w.extend(struct.pack("<i", len(raw)))
        w.extend(raw); return
    if is_prim(ct): return wr_prim(w, ct, v)
    if v.get("t") == "null":
        w.extend(struct.pack("<i", 0)); return
    body = []
    wr_payload(body, ct, v)
    w.extend(struct.pack("<i", len(body)))
    w.extend(body)

def wr_elem(w, ct, v):
    if is_prim(ct): return wr_prim(w, ct, v)
    if ct == "System.String": return wr_string(w, v)
    h2, _ = generic(ct)
    if ct in EXTRA_STRUCTS or h2 == "System.Collections.Generic.List`1" or h2 == "System.Collections.Generic.Dictionary`2" or ct.endswith("[]"):
        return wr_payload(w, ct, v)
    if v["t"] == "o":
        w.append(v["flag"])
        if v["flag"] == 0:
            inner = []
            for fn, ft, fv in v["fields"]: wr_field(inner, ft, fv)
            w.extend(struct.pack("<i", len(inner)))
            w.extend(inner)
        return
    raise Err("cannot write elem %r" % ct)

# ============================================================
#  3. file level
# ============================================================
def parse_schema(blob):
    i = 0
    def u8():
        nonlocal i; v = blob[i]; i += 1; return v
    def i32():
        nonlocal i; v = struct.unpack_from("<i", blob, i)[0]; i += 4; return v
    def s():
        nonlocal i
        n = i32(); v = blob[i:i+2*n].decode("utf-16-le"); i += 2*n; return v
    ver = u8(); tc = u8(); out = []
    for _ in range(tc):
        tn = s(); fc = u8(); fs = []
        for _ in range(fc):
            fn = s(); u8(); b = u8()
            if b == 1: u8()
            elif b == 2: i += 2
            fs.append(fn)
        out.append((tn, fs))
    return ver, out, i

def decode_file(path):
    blob = gzip.decompress(open(path, "rb").read())
    ver, types, se = parse_schema(blob)
    SW.clear()
    for tn, fs in types:
        SW[tn] = fs
    r = R(blob, se)
    refcnt = struct.unpack_from("<h", blob, se)[0]; r.i += 2
    refs = []
    for _ in range(refcnt):
        slot = struct.unpack_from("<h", blob, r.i)[0]; r.i += 2
        n = r.i32(); name = r.take(2*n).decode("utf-16-le"); refs.append((slot, name))
    zero = r.u8()
    rootlen = r.i32()
    root_start = r.i
    short = os.path.basename(path).split(".")[0]
    cands = [tn for tn, _ in types if short in tn]
    cands.sort(key=lambda t: (0 if t.startswith(short) else 1, len(t)))
    best = None
    for tn in cands:
        r2 = R(blob, root_start)
        try:
            fields = []
            for fn, ft in fields_for(tn):
                fields.append((fn, ft, rd_field(r2, ft)))
            if r2.i - root_start == rootlen:
                best = (tn, fields); break
        except Err:
            continue
    if best is None:
        raise Err("no candidate root type parses the data exactly")
    root_type, fields = best
    if root_start + rootlen != len(blob):
        raise Err("trailing bytes after root")
    return {"ver": ver, "types": types, "refs": refs, "zero": zero,
            "rootlen": rootlen, "root_type": root_type, "fields": fields,
            "prefix": blob[:se], "blob": blob}

def encode_data(doc, schema_prefix=None):
    """re-emit only the data section (schema bytes copied verbatim)"""
    out = bytearray(doc["prefix"] if schema_prefix is None else schema_prefix)
    out += struct.pack("<h", len(doc["refs"]))
    for slot, name in doc["refs"]:
        b = name.encode("utf-16-le")
        out += struct.pack("<h", slot) + struct.pack("<i", len(b)//2) + b
    out.append(doc["zero"])
    body = []
    for fn, ft, fv in doc["fields"]:
        wr_field(body, ft, fv)
    out += struct.pack("<i", len(body))
    out.extend(body)
    return bytes(out)
