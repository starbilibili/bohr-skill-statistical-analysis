"""Local parsers and shared I/O. All positions refer to the input, never a renamed copy."""

import base64
import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path

VERSION = "1.0"
ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hashfile(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def uid(*values):
    return digest(json.dumps(values, ensure_ascii=False, sort_keys=True).encode())[:20]


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def load(path):
    return json.loads(Path(path).read_text("utf-8-sig"))


def ensure_dir(path):
    path = Path(path)
    if path.exists():
        return
    ensure_dir(path.parent)
    path.mkdir(exist_ok=True)
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass


def write(path, value):
    path = Path(path)
    ensure_dir(path.parent)
    data = (
        value
        if isinstance(value, bytes)
        else (value if isinstance(value, str) else dump(value)).encode("utf8")
    )
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as f:
        f.write(data)
    try:
        os.chmod(f.name, 0o644)
    except OSError:
        pass
    os.replace(f.name, path)


def pdfstr(b):
    if not isinstance(b, bytes):
        return str(b or "")
    if b.startswith((b"\xfe\xff", b"\xff\xfe")):
        return b.decode("utf-16", "replace")
    try:
        return b.decode()
    except UnicodeError:
        return b.decode("cp1252", "replace")


LEX = re.compile(rb"%[^\r\n]*|<<|>>|<[a-fA-F0-9\s]*>|\[|\]|\(|/?[^\s<>\[\]()%/]+")
REF = re.compile(rb"(\d+)\s+\d+\s+R\b")


def pdf_tokens(data):
    i = 0
    while True:
        m = LEX.search(data, i)
        if not m:
            return
        t, i = m[0], m.end()
        if t.startswith(b"%"):
            continue
        if t == b"(":
            depth, buf = 1, bytearray()
            while i < len(data) and depth:
                c = data[i : i + 1]
                i += 1
                if c == b"\\":
                    octal = re.match(rb"[0-7]{1,3}", data[i : i + 3])
                    if octal:
                        buf.append(int(octal[0], 8) % 256)
                        i += len(octal[0])
                        continue
                    c = data[i : i + 1]
                    i += 1
                    if c in (b"\r", b"\n"):
                        i += int(c == b"\r" and data[i : i + 1] == b"\n")
                        continue
                    c = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}.get(c, c)
                else:
                    depth += (c == b"(") - (c == b")")
                if depth:
                    buf.extend(c)
            yield bytes(buf)
        elif t.startswith(b"<") and t != b"<<":
            h = b"".join(t[1:-1].split())
            yield bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
        elif re.fullmatch(rb"[+-]?(?:\d+\.?\d*|\.\d+)", t):
            ref = REF.match(data, m.start())
            if ref:
                yield (int(t),)
                i = ref.end()
            else:
                yield float(t) if b"." in t else int(t)
        else:
            yield t.decode("latin1")


def values(stream):
    for t in stream:
        if t in ("]", ">>"):
            return
        if t in ("[", "<<"):
            a = list(values(stream))
            yield a if t == "[" else dict(zip(a[::2], a[1::2]))
        else:
            yield t


def pdf_lines(stream, maps):
    x = y = ox = oy = leading = 0
    sx = sy = 1
    size, font, stack, spans = 12, "", [], []
    ctm = (1, 0, 0, 1, 0, 0)
    saved = []

    def point(x, y):
        a, b, c, d, e, f = ctm
        return a * x + c * y + e, b * x + d * y + f

    for op in values(pdf_tokens(stream)):
        if not isinstance(op, str) or op.startswith("/"):
            stack.append(op)
            continue
        args, stack = stack, []
        if op == "q":
            saved.append(ctm)
        elif op == "Q" and saved:
            ctm = saved.pop()
        elif op == "cm" and len(args) >= 6:
            a, b, c, d, e, f = args[-6:]
            A, B, C, D, _, _ = ctm
            ctm = (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, *point(e, f))
        elif op == "BT":
            x = y = ox = oy = 0
            sx = sy = 1
        elif op == "Tf":
            font, size = args[-2:]
        elif op == "Tm":
            sx, sy = args[-6], args[-3]
            x, y = ox, oy = args[-2:]
        elif op in ("Td", "TD"):
            if op == "TD":
                leading = -args[-1]
            x = ox = ox + sx * args[-2]
            y = oy = oy + sy * args[-1]
        elif op == "TL":
            leading = args[-1]
        elif op in ("T*", "'", '"', "Tj", "TJ"):
            if op in ("T*", "'", '"'):
                x = ox
                y = oy = oy - sy * leading
            if op == "T*":
                continue
            cmap = maps.get(font, {})

            def decode(raw):
                if not cmap:
                    return pdfstr(raw)
                n = len(next(iter(cmap)))
                return "".join(cmap.get(raw[i : i + n], "�") for i in range(0, len(raw), n))

            s = "".join(
                decode(v) if isinstance(v, bytes) else (" " if v < -120 else "")
                for v in (args[-1] if op == "TJ" else [args[-1]])
            )
            width = sx * size * sum(1 if ord(c) > 255 else 0.5 for c in s)
            X, Y = point(x, y)
            if s.strip():
                spans.append((X, Y, s, abs(point(x + width, y)[0] - X), abs(sy * size * ctm[3])))
            x += width
    return spans


def ordered(spans, width):
    rows = sorted(spans, key=lambda s: (-round(s[1], 1), s[0]))
    left = [s for s in rows if s[0] < width * 0.45 and s[0] + s[3] <= width * 0.54]
    right = [s for s in rows if s[0] >= width * 0.48]
    if min(len(left), len(right)) >= 2 and max(min(s[1] for s in col) for col in (left, right)) <= min(
        max(s[1] for s in col) for col in (left, right)
    ):
        top = max(s[1] for s in right)
        return (
            [s for s in rows if s[1] > top]
            + [s for s in left if s[1] <= top]
            + [s for s in right]
            + [s for s in rows if s not in left + right and s[1] <= top]
        ), True
    return rows, False


def cmap_for(data):
    out = {}
    for kind, block in re.findall(rb"beginbf(char|range)(.*?)endbf\1", data, re.S):
        entries = values(pdf_tokens(block))
        for first in entries:
            last = first if kind == b"char" else next(entries)
            dest = next(entries)
            start = int.from_bytes(first, "big")
            count = min(65536, int.from_bytes(last, "big") - start + 1)
            for j in range(count):
                key = (start + j).to_bytes(len(first), "big")
                if isinstance(dest, list):
                    value = dest[j]
                else:
                    value = (int.from_bytes(dest, "big") + j).to_bytes(len(dest), "big")
                out[key] = value.decode("utf-16-be", "replace")
    return out


def parse_pdf(data, path, stdlib):
    if b"%PDF-" not in data[:1024] or b"%%EOF" not in data[-2048:]:
        raise ValueError("truncated_pdf")
    objects, streams, issues = {}, {}, []

    def resolve(obj):
        return objects.get(obj[0]) if isinstance(obj, tuple) else obj

    def dictionary(ref):
        obj = resolve(ref)
        return obj if isinstance(obj, dict) else {}

    def numbers(ref):
        seq = resolve(ref)
        if not isinstance(seq, list):
            return []
        try:
            vals = [float(resolve(v)) for v in seq]
            return (
                [int(v) if v.is_integer() else v for v in vals] if all(map(math.isfinite, vals)) else []
            )
        except (TypeError, ValueError, OverflowError):
            return []

    for m in re.finditer(rb"(?s)(\d+)\s+\d+\s+obj\b(.*?)endobj", data):
        num = int(m[1])
        parts = re.split(rb"\bstream\r?\n|\bstream\r", m[2], 1)
        obj = next(values(pdf_tokens(parts[0])), None)
        objects[num] = obj
        if len(parts) > 1:
            raw = parts[1].rsplit(b"endstream", 1)[0]
            filters = obj.get("/Filter") or [] if isinstance(obj, dict) else []
            if isinstance(filters, str):
                filters = [filters]
            if isinstance(obj, dict) and obj.get("/Subtype") == "/Image":
                continue
            try:
                for filt in filters:
                    if filt in ("/ASCII85Decode", "/A85"):
                        raw = raw.strip()
                        if raw.endswith(b"~>") and not raw.startswith(b"<~"):
                            raw = b"<~" + raw
                        raw = base64.a85decode(raw, adobe=True)
                    elif filt in ("/ASCIIHexDecode", "/AHx"):
                        raw = bytes.fromhex(raw.strip().rstrip(b">").decode("ascii"))
                    elif filt in ("/FlateDecode", "/Fl"):
                        raw = zlib.decompress(raw)
                    else:
                        raise ValueError("unsupported PDF filter")
            except (ValueError, zlib.error):
                issues.append("stream_decode_error")
                continue
            streams[num] = raw
            if isinstance(obj, dict) and obj.get("/Type") == "/ObjStm":
                try:
                    first = int(obj["/First"])
                    idx = list(map(int, raw[:first].split()))
                    if not 0 < first < len(raw) or not idx or len(idx) % 2:
                        raise ValueError("invalid index")
                    for k, off in zip(idx[::2], idx[1::2]):
                        if not 0 <= off < len(raw) - first:
                            raise ValueError("invalid offset")
                        objects[k] = next(values(pdf_tokens(raw[first + off :])))
                except (KeyError, ValueError, TypeError, OverflowError, StopIteration, RecursionError):
                    issues.append("invalid_object_stream")
    meta, marks, pages, columns = {}, [], [], []
    tree, seen = [], set()

    def descend(node, inherited):
        d = resolve(node)
        if not isinstance(d, dict) or id(d) in seen:
            return
        seen.add(id(d))
        params = {**inherited, **{k: d[k] for k in ["/MediaBox", "/Resources", "/Rotate"] if k in d}}
        if d.get("/Type") == "/Page":
            tree.append({**params, **d})
        for child in resolve(d.get("/Kids")) or []:
            descend(child, params)

    for d in objects.values():
        if isinstance(d, dict) and d.get("/Type") == "/Catalog":
            descend(d.get("/Pages"), {})
    if not tree:
        tree = [d for d in objects.values() if isinstance(d, dict) and d.get("/Type") == "/Page"]
        issues.append("page_order_unverified")
    if not tree:
        raise ValueError("no_page_tree")
    has_content = False
    for p, d in enumerate(tree, 1):
        media = numbers(d.get("/MediaBox"))
        if len(media) != 4:
            media = [0, 0, 612, 792]
        contents = d.get("/Contents")
        refs = resolve(contents) if isinstance(resolve(contents), list) else [contents]
        spans, maps = [], {}
        resources = dictionary(d.get("/Resources"))
        for name, ref in dictionary(resources.get("/Font")).items():
            font = dictionary(ref)
            to = font.get("/ToUnicode")
            if isinstance(to, tuple):
                try:
                    maps[name] = cmap_for(streams[to[0]])
                except Exception:
                    issues.append("unsupported_cmap")
            elif font.get("/Subtype") == "/Type0":
                issues.append("missing_cmap")
        for ref in refs:
            if isinstance(ref, tuple):
                try:
                    has_content |= bool(streams[ref[0]].strip())
                    spans.extend(pdf_lines(streams[ref[0]], maps))
                except Exception:
                    issues.append("unsupported_page_stream")
        rows, two = ordered(spans, media[2] - media[0])
        if two:
            columns.append(p)
        pages.append("\n".join(s[2] for s in rows))
        for ref in resolve(d.get("/Annots")) or []:
            rect = numbers(dictionary(ref).get("/Rect"))
            if len(rect) == 4:
                x, y, u, v = rect
                marks.append({"rect": [min(x, u), min(y, v), max(x, u), max(y, v)]})
    backend = "stdlib"
    return dict(
        text="\f".join(pages),
        annotations=marks,
        metadata=meta,
        issues=sorted(set(issues)),
        two_column_pages=columns,
        backend=backend,
        empty_pages=[i for i, s in enumerate(pages, 1) if not s.strip()],
    )


def decode_text(data):
    candidates = ["utf-8-sig"]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates.append("utf-16")
    for enc in candidates + ["gb18030", "cp1252"]:
        try:
            text = data.decode(enc)
        except UnicodeError:
            continue
        notes = [] if enc == "utf-8-sig" else ["decoded_as:" + enc]
        if "\0" in text:
            notes.append("nul_bytes")
        return text, enc, notes
    return data.decode("cp1252", "replace"), "cp1252", ["undecodable_bytes"]


PDF_BACKENDS = {
    "fitz": """import fitz
doc=fitz.open(p)
if doc.needs_pass and not doc.authenticate(''): raise ValueError('locked')
pages=[x.get_text('text') for x in doc]""",
    "pdftotext": None,
    "pypdf": """from pypdf import PdfReader
doc=PdfReader(p)
if doc.is_encrypted and not doc.decrypt(''): raise ValueError('locked')
pages=[x.extract_text() or '' for x in doc.pages]""",
    "pdfminer": "from pdfminer.high_level import extract_text\npages=extract_text(p).split('\\f')",
    "pdfplumber": "import pdfplumber\npages=[x.extract_text() or '' for x in pdfplumber.open(p,password='').pages]",
}


BAD_GLYPH = re.compile(r"�|\(cid:\d+\)")
UNSAFE_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f]")
MIN_READABLE = 20


def clean(s):
    return any(c.isalnum() for c in s) and not (BAD_GLYPH.search(s) or UNSAFE_CONTROL.search(s))


def extract_pdf(path, stdlib_only=False):
    path = Path(path).resolve()
    raw = path.read_bytes()
    locked = bool(re.search(rb"/Encrypt\s+(?:\d+\s+\d+\s+R\b|<<)", raw))
    images = len(re.findall(rb"/Subtype\s*/Image\b", raw))
    issues = []
    attempts = []
    text = ""
    engine = "none"
    base = {}
    best_fallback = None

    def consider(out, name):
        nonlocal text, engine, best_fallback
        # Only external readers can decrypt a PDF with an empty user password.
        if locked and name == "stdlib":
            return False
        if clean(out):
            text, engine = out, name
            return True
        readable, lost = BAD_GLYPH.subn("", out)
        count = sum(c.isalnum() for c in readable)
        if count >= MIN_READABLE and lost * 10 < count + lost:
            score = (count, -lost)
            if best_fallback is None or score > best_fallback[0]:
                best_fallback = score, name, UNSAFE_CONTROL.sub("", out)
        return False

    if b"%%EOF" not in raw[-2048:] or b"%PDF-" not in raw[:1024]:
        issues.append("truncated_pdf")
    else:
        if not stdlib_only:
            for name, script in PDF_BACKENDS.items():
                cmd = ["pdftotext", "-enc", "UTF-8", str(path), "-"]
                if script:
                    cmd = [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys\np=sys.argv[1]\n"
                        + script
                        + "\nsys.stdout.buffer.write('\\f'.join(pages).encode())",
                        str(path),
                    ]
                attempts.append(name)
                try:
                    out = subprocess.run(cmd, capture_output=True, check=True, timeout=30).stdout.decode(
                        "utf8", errors="replace"
                    )
                    if consider(out, name):
                        break
                except (subprocess.SubprocessError, OSError):
                    pass
        try:
            base = parse_pdf(raw, path, True)
            issues.extend(base["issues"])
            if not text and not locked:
                attempts.append("stdlib")
                consider(base["text"], "stdlib")
        except Exception as exc:
            issues.append("stdlib:" + str(exc)[:120])
    status = "ok"
    if not text and best_fallback:
        _, engine, text = best_fallback
        issues.append("partial_glyph_loss")
    elif not text and (locked or "truncated_pdf" in issues or not images):
        status = "corrupt_or_encrypted"
    elif images and sum(c.isalnum() for c in text) < min(MIN_READABLE, max(8, images * 3)):
        status = "unextractable_scan_layer"
    # Stream exporters terminate pages. Page-list backends only join them.
    if engine in ("pdftotext", "pdfminer"):
        text = text.rstrip("\r\n \t")
        n = text.count("\f") + 1
        real_blank = n in (base.get("empty_pages") or []) and n == base["text"].count("\f") + 1
        if not real_blank:
            text = text.removesuffix("\f")
    pages = [(i, p.splitlines()) for i, p in enumerate(text.split("\f"), 1)] if status == "ok" else []
    meta = base.get("metadata") or {}
    if status == "ok" and any(not any(s.strip() for s in ls) for _, ls in pages):
        issues.append("empty_pdf_page")
    return dict(
        pages=pages,
        metadata=meta,
        status=status,
        extractor=engine,
        issues=issues,
        encrypted=locked,
        attempts=attempts,
        two_column_pages=base.get("two_column_pages") or [],
        annotations=base.get("annotations") or [],
    )


import argparse, sqlite3, statistics as st, datetime as dt
from collections import Counter, defaultdict
from decimal import Decimal as D, getcontext

getcontext().prec = 28
csv.field_size_limit(32000000)
RULE = load(ROOT / "config/cleaning_units_and_audit.yaml")
ROUTE = load(ROOT / "config/stat_routing_and_assumptions.yaml")


def obj(v):
    return v if isinstance(v, dict) else {}


def arr(v):
    return v if isinstance(v, list) else []


def string(v):
    return v if isinstance(v, str) else ""


def canon(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def sig(v):
    return digest(canon(v).encode())


def lines(rows):
    return "".join(canon(x) + "\n" for x in rows)


def readlines(p):
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def csv_text(rows, keys):
    f = io.StringIO(newline="")
    c = csv.writer(f)
    c.writerow(keys)
    for r in rows:
        c.writerow([canon(r[k]) if isinstance(r.get(k), (dict, list)) else r.get(k) for k in keys])
    return f.getvalue()


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def estimate(s):
    return sum(2 if ord(c) > 127 else 0.5 for c in s)


def normalize(s):
    s = unicodedata.normalize("NFKC", string(s)).replace("\xad", "")
    return " ".join(s.translate(str.maketrans("–—‐‑“”‘’", "----\"\"''")).split())


def quote_in_text(q, text):
    hay = normalize(re.sub(r"(?<=\w)[-‐‑]\s*\n\s*(?=\w)", "\ue000", text))
    for p in normalize(q).split("..."):
        p = p.strip()
        if not p:
            return False
        pat = "\ue000?".join("[-\ue000]" if c == "-" else re.escape(c) for c in p)
        m = re.search(
            (r"(?<![\d.])" if p[0].isdigit() else "")
            + pat
            + (r"(?!\d|\.\d)" if p[-1].isdigit() else ""),
            hay,
        )
        if not m:
            return False
        hay = hay[m.end() :]
    return True


BODY_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?(?:Methods?|Results?|Discussion|Conclusion|Introduction|Appendix|Supplement|附录|结果|方法|讨论)(?:\b|[：: ]|$)",
    re.I,
)
ABSTRACT_LABEL = re.compile(r"^(Abstract|摘要)\b", re.I)


def leaves_references(title, line):
    return len(line) <= 80 and not re.search(
        r"[\.\。]$|https?://|doi|(?:19|20)\d\d|press|publisher|et al|pp?\.|\d+[-–:]\d+|出版社|期刊",
        line,
        re.I,
    )


def chunks(text, aid):
    refs = abstract = False
    buf = []
    start = 1
    line_count = len(text.splitlines())
    for i, line in enumerate(text.splitlines() + [""], 1):
        t = line.strip("#* \t")
        head = BODY_HEADING.match(t)
        ref = re.match(r"^(References|Bibliography|Works Cited|参考文献)\s*[:：]?$", t, re.I)
        if abstract and re.match(r"\w+:", t):
            head = None
        if ref or head or len(buf) >= 40 or i > line_count:
            if buf and any(buf):
                yield dict(anchor=f"{aid}:p1:l{start}", text="\n".join(buf))
            buf = []
            start = i
        if ref:
            refs = True
            abstract = False
        if head and leaves_references(t, line) and not (abstract and re.match(r"\w+:", t)):
            refs = abstract = False
        if ABSTRACT_LABEL.match(t):
            abstract = True
        if not refs:
            buf.append(line)


def compact(s):
    matches = list(re.finditer(r"\[?[\w.-]+:p\d+:[\w:-]+\]?", s))
    return (
        s[: matches[11].end()].rstrip(",;，； |") + f"…(+{len(matches)-12})" if len(matches) > 12 else s
    )


def overclaim_scan(v):
    if isinstance(v, dict):
        return any(
            overclaim_scan(x)
            for k, x in v.items()
            if k not in ("raw_task", "sources", "uncertainty", "quote") and not k.endswith("_quote")
        )
    if isinstance(v, list):
        return any(map(overclaim_scan, v))
    for part in re.split(r"[,，。;；!?]|但|然而|\b(?:yet|but|however)\b", string(v), flags=re.I):
        for m in re.finditer(RULE["overclaim"], part, re.I):
            if not re.search(RULE["negation"], part[: m.start()][-26:], re.I):
                return True
    return False


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--work", type=lambda x: Path(x).resolve(), required=True)
    for k in ("output", "case", "input", "task", "plan", "payload", "draft-report"):
        p.add_argument("--" + k, type=lambda x: Path(x).resolve())
    p.add_argument("--stdlib-only", action="store_true")
    return p


class TraceLogger:
    def __init__(self, w):
        self.path = w / "tool_trace.jsonl"

    def log(self, tool, record):
        cmd = shlex.join([sys.executable, "-B", *sys.argv])
        row = dict(tool=tool, replay_cmd=cmd, record=record, time_ns=time.time_ns())
        row["sha256"] = sig(row)
        write(self.path, (self.path.read_bytes() if self.path.exists() else b"") + lines([row]).encode())


def cli(tool, p, fn):
    a = p.parse_args()
    w = a.work
    try:
        if a.input:
            paths = [a.input, w, a.output]
            require(
                all(
                    x != y and x not in y.parents and y not in x.parents
                    for i, x in enumerate(paths)
                    for y in paths[i + 1 :]
                ),
                "isolation required",
            )
        elif (w / "data_inventory.json").exists():
            inv = load(w / "data_inventory.json")
            if a.output:
                require(str(a.output) == inv["output"], "output mismatch")
        ensure_dir(w)
    except Exception as e:
        print(str(e)[:400])
        sys.exit(2)
    try:
        info = fn(a) or {}
    except Exception as e:
        info = {"blocking_issues": [f"{type(e).__name__}: {e}"[:350]]}
        write(w / (tool + "_errors.json"), info)
    TraceLogger(w).log(tool, info)
    if (
        tool == "consistency_audit" or (tool == "contract_compile" and not info.get("blocking_issues"))
    ) and a.output:
        write(a.output / "tool_trace.json", readlines(w / "tool_trace.jsonl"))
    if tool != "stat_data_inspect" or info.get("blocking_issues"):
        print(canon(info)[:490])
    if info.get("blocking_issues"):
        sys.exit(2)


TYPES = {
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "array": list,
    "object": dict,
    "null": type(None),
}
WRAPS = "schema json_schema output_schema result_schema result_json response_schema result_json_schema".split()


def spec(x):
    if isinstance(x, str):
        return {"type": x} if x in TYPES else {"description": x}
    return obj(x)


def discover_output_contract(case, notes=None):
    notes = [] if notes is None else notes
    x = obj(case).get("output_contract")
    if not x:
        return load(ROOT / "schemas/result_fallback.schema.json")

    def unpack(v):
        if isinstance(v, str) and v.strip().startswith("{"):
            try:
                return obj(json.loads(v))
            except ValueError:
                pass
        return obj(v)

    x = unpack(x)
    for _ in range(8):
        sub = next(
            (
                unpack(x.get(k))
                for k in WRAPS
                if set(unpack(x.get(k)))
                & set("properties required type $schema $ref anyOf oneOf allOf".split())
            ),
            None,
        )
        if not sub:
            break
        x = sub
    if not x or "text_spec" in x:
        notes.append("text_spec")
    if not set(x) & {"properties", "type", "$ref", "oneOf", "anyOf", "allOf"}:
        props = {
            k: spec(v)
            for k, v in x.items()
            if k not in WRAPS + ["text_spec", "required", "required_fields", "additionalProperties"]
        }
        x = dict(
            type="object",
            properties=props,
            required=arr(x.get("required") or x.get("required_fields")),
            additionalProperties=x.get("additionalProperties", True),
        )
    return x


def resolve_spec(s, root):
    s = spec(s)
    seen = set()
    while "$ref" in s:
        ref = s["$ref"]
        require(ref.startswith("#/") and ref not in seen, "invalid ref")
        seen.add(ref)
        v = root
        for k in ref[2:].split("/"):
            v = v[k.replace("~1", "/").replace("~0", "~")]
        s = {**v, **{k: x for k, x in s.items() if k != "$ref"}}
    return s


def validate_against_contract(value, contract, notes=None):
    notes = [] if notes is None else notes

    def check(v, s, path):
        s = resolve_spec(s, contract)
        errors = []
        for key in s:
            if (
                key
                not in "$schema $defs $id definitions type properties items required enum const nullable additionalProperties anyOf oneOf allOf if then else description title default examples minimum maximum minItems maxItems minLength maxLength pattern".split()
            ):
                notes.append("annotation:" + key)
        if v is None and s.get("nullable"):
            return []
        if "if" in s:
            branch = "else" if check(v, s["if"], path) else "then"
            if branch in s:
                errors += check(v, s[branch], path)
        for op in ("oneOf", "anyOf", "allOf"):
            if op in s:
                matches = sum(not check(v, q, path) for q in s[op])
                if (
                    not matches
                    or (op == "oneOf" and matches != 1)
                    or (op == "allOf" and matches != len(s[op]))
                ):
                    errors.append(path + ":" + op)
        t = s.get("type")
        if t and not any(
            isinstance(v, TYPES.get(a, object))
            and not (isinstance(v, bool) and a in ("number", "integer"))
            for a in (t if isinstance(t, list) else [t])
        ):
            errors.append(path + ":type")
        if ("enum" in s and v not in s["enum"]) or ("const" in s and v != s["const"]):
            errors.append(path + ":enum")
        if isinstance(v, dict):
            props = obj(s.get("properties"))
            for k in arr(s.get("required")):
                if k not in v:
                    errors.append(path + "." + k + " required")
            for k, vv in v.items():
                if k in props:
                    errors += check(vv, props[k], path + "." + k)
                elif s.get("additionalProperties") is False:
                    errors.append(path + "." + k + " extra")
                elif isinstance(s.get("additionalProperties"), dict):
                    errors += check(vv, s["additionalProperties"], path + "." + k)
        if isinstance(v, list):
            for j, item in enumerate(v):
                errors += check(item, s.get("items"), path + str(j))
        if isinstance(v, (list, str, int, float)):
            lo, hi = (
                ("minItems", "maxItems")
                if isinstance(v, list)
                else ("minLength", "maxLength") if isinstance(v, str) else ("minimum", "maximum")
            )
            a = len(v) if isinstance(v, (list, str)) else v
            if a < s.get(lo, a) or a > s.get(hi, a):
                errors.append(path + ":bounds")
        if isinstance(v, str) and "pattern" in s and not re.search(s["pattern"], v):
            errors.append(path + ":pattern")
        return errors

    return check(value, contract, "$")


def status(result, s, partial):
    root = resolve_spec(s, s)
    props = obj(root.get("properties"))
    if "status" not in props and root.get("additionalProperties") is False:
        return
    aliases = (
        ("partial", "incomplete", "needs_review", "limited", "warning", "pending", "failed", "部分完成")
        if partial
        else ("complete", "completed", "ok", "success", "done", "passed", "succeeded", "完成")
    )
    choices = resolve_spec(props.get("status"), s).get("enum") or []
    result["status"] = next((x for a in aliases for x in choices if string(x).lower() == a), aliases[0])


def downgrade(result, errors, s):
    status(result, s, True)
    for k in ("uncertainty", "change_records"):
        if k in result and isinstance(result[k], list):
            result[k].append(dict(blocking_issues=errors))
    return result
