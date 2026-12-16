from common import *
import posixpath


class HTMLTables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.cell = False

    def handle_starttag(self, t, attrs):
        if t == "table":
            self.tables.append([])
        elif self.tables and t == "tr":
            self.tables[-1].append([])
        elif self.tables and self.tables[-1] and t in ("th", "td"):
            self.tables[-1][-1].append("")
            self.cell = True

    def handle_endtag(self, t):
        if t in ("th", "td"):
            self.cell = False

    def handle_data(self, d):
        if self.cell:
            self.tables[-1][-1][-1] += d


def xlsx(path):
    with zipfile.ZipFile(path) as z:

        def xml(k):
            e = ET.fromstring(z.read(k)) if k in z.namelist() else ET.Element("empty")
            for a in e.iter():
                a.tag = a.tag.split("}")[-1]
            return e

        def txt(e):
            return "".join(t.text or "" for t in e.iter("t"))

        ss = list(map(txt, xml("xl/sharedStrings.xml").findall("si")))
        st = xml("xl/styles.xml")
        dates = set(range(14, 23)) | set(range(45, 48))
        for f in st.iter("numFmt"):
            if re.search("[ymdhs]", re.sub(r'\[[^]]*\]|"[^"]*"|\\.', "", f.get("formatCode", "")), re.I):
                dates.add(int(f.get("numFmtId")))
        styles = [int(x.get("numFmtId", "0")) in dates for x in st.findall("cellXfs/xf")]
        wb = xml("xl/workbook.xml")
        epoch = any(e.get("date1904") in ("1", "true") for e in wb.iter("workbookPr"))
        rel = {
            e.get("Id"): posixpath.normpath(posixpath.join("xl", e.get("Target"))).lstrip("/")
            for e in xml("xl/_rels/workbook.xml.rels")
        }
        names = {}
        for i, s in enumerate(wb.iter("sheet"), 1):
            rid = next((v for k, v in s.attrib.items() if k.endswith("}id")), None)
            names[rel.get(rid, f"xl/worksheets/sheet{i}.xml")] = s.get("name")
        for key in sorted(k for k in z.namelist() if re.fullmatch("xl/worksheets/[^/]+.xml", k)):
            rows = []
            for row in xml(key).iter("row"):
                r = []
                for c in row.findall("c"):
                    col = 0
                    for a in re.findall("[A-Z]", c.get("r", "")):
                        col = 26 * col + ord(a) - 64
                    r += [""] * (col - 1 - len(r))
                    t = c.get("t")
                    v = c.findtext("v") or ""
                    i = int(c.get("s", "0"))
                    if t == "s":
                        v = ss[int(v)] if v.strip() else ""
                    elif t == "inlineStr":
                        v = txt(c)
                    elif t == "b":
                        v = {"1": "TRUE", "0": "FALSE"}.get(v, v)
                    elif t in ("str", "e"):
                        pass
                    elif v and t in ("n", None) and i < len(styles) and styles[i]:
                        n = float(v)
                        base = (
                            dt.datetime(1904, 1, 1)
                            if epoch
                            else dt.datetime(1899, 12, 30 if n >= 60 else 31)
                        )
                        date = base + dt.timedelta(days=n)
                        v = (date.date() if n.is_integer() else date).isoformat()
                    r.append(v)
                if r:
                    rows.append(r)
            yield names.get(key, key), rows, {}


def json_tables(x, key="data"):
    if isinstance(x, list) and x:
        if all(isinstance(v, dict) for v in x):
            if all(isinstance(v.get("rows"), list) for v in x):
                for i, v in enumerate(x):
                    yield from json_tables(v.get("rows"), v.get("name") or str(i))
            else:
                cols = list(dict.fromkeys(k for r in x for k in r))
                yield key, [cols] + [[r.get(k) for k in cols] for r in x], {}
        elif all(isinstance(v, list) for v in x):
            yield key, x, {}
    elif isinstance(x, dict):
        for k, v in x.items():
            if k.lower() not in RULE["skip"]:
                yield from json_tables(v, k)


def structured_text(rows):
    rows = [r for r in rows if r]
    if len(rows) < 2 or len(rows[0]) < 2 or any(len(r) != len(rows[0]) for r in rows):
        return []
    header = [s.strip() for s in rows[0]]
    if not all(header) or len(set(header)) != len(header):
        return []
    # A consistent comma count alone also occurs in parallel prose sentences.
    if any(re.search(r"[。！？!?]|[.]\s*$", r[-1]) for r in rows):
        return []
    if any(len(s.split()) > 3 or len(s) > 64 for s in header):
        return []
    if not any(re.search(r"\d", s) for r in rows[1:] for s in r):
        if all(any(" " in s.strip() or len(s.strip()) > 12 for s in r) for r in rows):
            return []
    return rows


def parse(path, asset, stdlib=False, fallback=False):
    ext = path.suffix.lower()
    aid = asset["asset_id"]
    role = asset["role"]
    issues = asset["issues"]
    if role == "noise_asset":
        return [], []
    tables = []
    text = ""
    if ext == ".xlsx":
        tables = list(xlsx(path))
    elif ext in (".sqlite", ".db", ".sqlite3"):
        uri = path.resolve().as_uri() + "?mode=ro"
        try:
            c = sqlite3.connect(uri + "&immutable=1", uri=True)
        except sqlite3.Error:
            c = sqlite3.connect(uri, uri=True)
        try:
            c.execute("pragma query_only=ON")
            for (name,) in c.execute(
                "select name from sqlite_master where type in ('table','view') order by name"
            ):
                if name.startswith("sqlite_"):
                    continue
                q = '"' + name.replace('"', '""') + '"'
                try:
                    decl = {r[1]: r[2] for r in c.execute("pragma table_info(" + q + ")")}
                    tables.append(
                        (name, [list(decl)] + [list(r) for r in c.execute("SELECT * FROM " + q)], decl)
                    )
                except sqlite3.Error as e:
                    issues.append("query_failed:" + str(e))
        finally:
            c.close()
    elif ext == ".pdf":
        pdf = extract_pdf(path, stdlib)
        issues.extend(pdf["issues"])
        asset["backend"] = pdf["extractor"]
        if pdf["status"] != "ok":
            issues.append(pdf["status"])
        text = "\n".join("\n".join(r) for i, r in pdf["pages"])
    else:
        text, asset["encoding"], notes = decode_text(path.read_bytes())
        issues.extend(notes)
        asset["newline"] = "CRLF" if "\r\n" in text else "LF"
        if role == "control_meta" and ext == ".json":
            case = obj(json.loads(text))
            keys = "dataset data records observations samples table tables rows".split()
            if fallback:
                tables = list(json_tables({k: case[k] for k in keys if k in case}))
            text = dump({k: v for k, v in case.items() if k not in keys + RULE["skip"]})
        elif role == "data_table":
            if ext in (".csv", ".tsv", ".txt"):
                try:
                    sep = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
                except csv.Error:
                    sep = "\t" if ext == ".tsv" else ","
                rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=sep))
                if ext == ".txt":
                    rows = structured_text(rows)
                if rows or ext != ".txt":
                    asset["delimiter"] = sep
                    tables = [("data", rows, {})]
            elif ext in (".json", ".jsonl"):
                tables = list(
                    json_tables(
                        json.loads(text)
                        if ext == ".json"
                        else [json.loads(l) for l in text.splitlines() if l.strip()]
                    )
                )
            elif ext in (".html", ".htm"):
                h = HTMLTables()
                h.feed(text)
                tables = [(str(i), r, {}) for i, r in enumerate(h.tables)]
            elif ext == ".md":
                prose = re.sub(r"(?ms)^[ \t]*(\x60{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", "", text)
                rows = prose.splitlines()
                for i, l in enumerate(rows):
                    if i and "|" in l and re.fullmatch(r"[\s:|\-]+", l) and "|" in rows[i - 1]:
                        data = [rows[i - 1]]
                        for v in rows[i + 1 :]:
                            if "|" not in v:
                                break
                            data.append(v)
                        tables.append(
                            (
                                str(i),
                                [[c.strip() for c in v.strip().strip("|").split("|")] for v in data],
                                {},
                            )
                        )
            if not tables and ext in (".md", ".txt", ".json"):
                asset["role"] = "analysis_protocol_or_workorder"
            if ext in (".csv", ".tsv", ".jsonl") or (tables and ext == ".json"):
                text = ""
    out = []
    for name, matrix, decl in tables:
        if role == "data_dictionary" or re.search("metadata|dictionary|codebook|字典", name, re.I):
            text += "\n" + dump(matrix)
            continue
        if len(matrix) < 2:
            if role != "control_meta":
                issues.append("empty_table:" + name)
            continue
        out.append(profile(aid, name, matrix, decl))
    return out, list(chunks(text, aid))


def profile(aid, name, matrix, decl):
    cols = []
    faults = []
    for j in range(max(map(len, matrix))):
        col = str(matrix[0][j]).strip() if j < len(matrix[0]) else ""
        if not col or col in cols:
            col = f"{col}__{j+1}"
            faults.append("header_repaired")
        cols.append(col)
    if any(len(r) != len(matrix[0]) for r in matrix):
        faults.append("ragged_rows")
    rows = [
        dict(zip(cols, ["" if v is None else str(v) for v in r] + [""] * len(cols))) for r in matrix[1:]
    ]
    design = {}
    variables = {}
    for k in cols:
        vals = [r[k].strip() for r in rows]
        cnt = Counter(vals)
        missing = sum(cnt[m] for m in RULE["missing"] + RULE["nd"] + RULE["below"])
        nums = sum(bool(re.match(r"^[+-]?(?:\d|\.\d)", v)) for v in vals)
        if nums and "TEXT" in decl.get(k, "").upper():
            faults.append("sqlite_text_numeric_mix:" + k)
        scale = "continuous" if nums else "nominal"
        candidate = "outcome_candidate" if nums else "group_candidate"
        if re.search(r"(^id$|_id$|subject|sample|编号)", k, re.I):
            scale = "id"
            candidate = "pairing_or_subject_candidate"
            if len(cnt) < len(vals):
                faults.append("possible_repeated_subject:" + k)
        elif re.search("date|日期", k, re.I):
            scale = "date"
            candidate = "batch_or_timepoint"
        elif re.search("group|class|组别|treatment|arm", k, re.I):
            scale = "nominal"
            candidate = "group_candidate"
        elif re.search("unit|单位", k, re.I):
            candidate = "unit_column"
        elif set(vals) & set(RULE["elements"]):
            candidate = "chemical_or_code"
        elif re.search("count|次数", k, re.I):
            scale = "count"
        elif re.search("score|grade", k, re.I):
            scale = "ordinal"
        elif re.search("age|sex|年龄", k, re.I):
            candidate = "covariate_candidate"
        if len(cnt) <= 50:
            design[k] = dict(k=len(cnt), counts=dict(cnt))
        units = sorted(set(u for v in vals for u in re.findall(r"(?<=\d)\s*([a-zA-Zµμ%/]+)$", v)))
        if len(units) > 1:
            faults.append("mixed_units:" + k)
        variables[k] = dict(
            scale=scale, role=candidate, missing=missing, inline_units=units, declared_type=decl.get(k)
        )
    return dict(
        asset_id=aid,
        name=name,
        columns=cols,
        variables=variables,
        design=design,
        faults=faults,
        rows=rows,
    )


def role(p, controls):
    if p in controls or p.name.lower() in ("case.json", "task.md"):
        return "control_meta"
    if re.search("dictionary|dict|codebook|字典", p.stem, re.I):
        return "data_dictionary"
    if re.search("protocol|workorder|readme|rubric|协议", p.stem, re.I) or p.suffix.lower() == ".pdf":
        return "analysis_protocol_or_workorder"
    return (
        "data_table"
        if p.suffix.lower()
        in ".csv .tsv .txt .json .jsonl .md .xlsx .html .htm .sqlite .db .sqlite3".split()
        else "noise_asset"
    )


def walk(root, exclude):
    for p in sorted(root.iterdir()):
        rel = p.name
        if rel in exclude:
            continue
        if p.is_symlink():
            yield p, "symlink"
            continue
        m = p.stat().st_mode
        if not m & 0o444 or (p.is_dir() and not m & 0o111):
            yield p, "unreadable"
            continue
        if p.is_dir():
            try:
                yield from walk(p, [s[len(rel) + 1 :] for s in exclude if s.startswith(rel + "/")])
            except OSError:
                yield p, "unreadable"
        elif p.is_file():
            yield p, ""


def main(a):
    w = a.work
    o = a.output
    i = a.input
    case = a.case or i / "case.json"
    task = a.task or i / "task.md"
    cid = obj(load(case)).get("case_id") if case.exists() else None
    write(o / "result.json", dict(case_id=cid, status="partial", uncertainty=["inventory pending"]))
    tables = []
    assets = []
    rules = []
    warnings = []
    blocking = []
    seen = set()
    exclude = [x for x in a.exclude if x != "."]
    for j, (p, err) in enumerate(walk(i, exclude), 1):
        rel = str(p.relative_to(i))
        aid = f"A{j:02d}_" + digest(rel.encode())[:7]
        asset = dict(
            asset_id=aid, relpath=rel, role=role(p, [case, task]), issues=[], mode=p.lstat().st_mode
        )
        assets.append(asset)
        if p.name in seen:
            warnings.append("same_basename:" + rel)
        seen.add(p.name)
        if err:
            blocking.append(err + ":" + rel)
            asset["issues"].append(err)
            continue
        snap = w / "snapshots/raw" / (aid + "__" + re.sub(r"[^\w.-]", "_", p.name))
        try:
            data = p.read_bytes()
            write(snap, data)
            try:
                os.chmod(snap, 0o444)
            except OSError:
                pass
            asset.update(snapshot=str(snap.relative_to(w)), sha256=digest(data), size_bytes=len(data))
            ts, cs = parse(snap, asset, a.stdlib_only)
            tables.extend(ts)
            rules.extend(cs)
            if asset["role"] == "noise_asset":
                warnings.append("noise_asset:" + rel)
        except Exception as e:
            asset["issues"].append("read_failure:" + str(e))
        for msg in asset["issues"]:
            (
                blocking
                if msg.startswith(
                    (
                        "empty_table",
                        "read_failure",
                        "query_failed",
                        "unextractable",
                        "corrupt",
                        "truncated",
                        "undecodable",
                    )
                )
                else warnings
            ).append(rel + ":" + msg)
    if not tables:
        for asset in assets:
            if i / asset["relpath"] == case and asset.get("snapshot"):
                tables.extend(parse(w / asset["snapshot"], asset, a.stdlib_only, True)[0])
    if not tables:
        blocking.append("no_data")
    for j, t in enumerate(tables, 1):
        t["table_id"] = f"T{j:02d}"
    inv = dict(
        input=str(i),
        output=str(o),
        case_id=cid,
        case_sha256=hashfile(case) if case.exists() else None,
        task_sha256=hashfile(task) if task.exists() else None,
        assets=assets,
        tables=tables,
        exclude=exclude,
        advisory_issues=warnings,
        blocking_issues=blocking,
    )
    write(w / "snapshot_manifest.json", assets)
    write(w / "data_inventory.json", inv)
    write(w / "rule_chunks.jsonl", lines(rules))
    summary = [
        f"{t['table_id']} {t['asset_id']} {t['name']} n={len(t['rows'])} {t['columns']} {t['faults']}"
        for t in tables
    ]
    write(
        w / "inventory_digest.md",
        "\n".join(blocking + warnings + [a["asset_id"] + " " + a["relpath"] for a in assets] + summary)[
            :950
        ],
    )
    return dict(
        inventory_sha256=sig(inv), chunks_sha256=sig(rules), tables=len(tables), boundaries=blocking
    )


if __name__ == "__main__":
    p = parser()
    p.add_argument("--exclude", nargs="*", default=[])
    cli("stat_inventory", p, main)
