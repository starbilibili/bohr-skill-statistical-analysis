"""Offline distribution checks. Write every generated fixture outside this tree."""

from common import *
from stat_data_inventory import parse, walk, xlsx
from stat_executor import clean_value
import py_compile
from unittest.mock import patch


def package(tmp, strict):
    url = ROOT / "GITHUB_URL.txt"
    if strict or url.is_file():
        require(url.is_file(), "missing GitHub URL")
        parts = url.read_text().splitlines()
        require(
            1 <= len(parts) <= 2
            and re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+(?:/[\w./%-]*)?", parts[0]),
            "invalid GitHub URL",
        )
        if len(parts) == 2:
            file = (ROOT / parts[1]).resolve()
            require(ROOT in file.parents and file.exists(), "GitHub subpath")
    files = []
    for f in ROOT.rglob("*"):
        require(not f.is_symlink() and f.name not in (".git", ".DS_Store", "__pycache__"), f.name)
        if f.is_dir():
            continue
        files.append(f)
        b = f.read_bytes()
        s = b.decode("utf-8")
        require(
            len(b) <= 500000
            and b"\0" not in b
            and (f.name == "LICENSE" or f.suffix in ".md .py .txt .json .csv .tsv .yaml".split()),
            f.name,
        )
        require(
            not any(x in s for x in ("/Use" + "rs/", "/ho" + "me/", "C:" + chr(92)))
            and not re.search(
                r"(?:gh[pousr]_|sk-|github_pat_)[a-zA-Z0-9_-]{20,}|-----BEGI[N] .*PRIVATE KEY|[\w.-]+@[\w.-]+\.[a-z]{2,}",
                s,
            ),
            f.name,
        )
        if f.suffix == ".py":
            py_compile.compile(str(f), cfile=str(tmp / (f.name + "c")), doraise=True)
        if f.suffix in (".json", ".yaml"):
            load(f)
    require(
        len(files) == 35 + int(url.is_file()) and sum(f.stat().st_size for f in files) <= 2000000,
        "file count or size",
    )
    skill = (ROOT / "SKILL.md").read_text()
    doc = (ROOT / "SUBMISSION.md").read_text()
    require(175 <= len(skill.splitlines()) <= 195 and estimate(skill) < 3000, "skill budget")
    require(
        50 <= len(doc.splitlines()) <= 70
        and re.findall("^## (.*)$", doc, re.M) == ["好任务", "好作品", "好效果"],
        "submission",
    )
    return len(files)


def formats(tmp):
    x = tmp / "probe.xlsx"
    with zipfile.ZipFile(x, "w") as z:
        z.writestr(
            "xl/styles.xml",
            '<styleSheet><numFmts><numFmt numFmtId="165" formatCode="[Red]0.00&quot;days&quot;"/></numFmts><cellXfs><xf numFmtId="165"/><xf numFmtId="14"/></cellXfs></styleSheet>',
        )
        z.writestr("xl/sharedStrings.xml", "<sst><si><t>name</t></si></sst>")
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet><sheetData><row><c t="s"><v>0</v></c></row><row><c><v>12</v></c><c s="1" t="str"><f>A1</f><v>cache</v></c><c t="e"><v>#N/A</v></c><c s="1"><v>43831.5</v></c><c t="s"><v/></c><c t="e"><v>#DIV/0!</v></c><c t="b"><v>1</v></c></row></sheetData></worksheet>',
        )
    require(
        list(xlsx(x))[0][1]
        == [["name"], ["12", "cache", "#N/A", "2020-01-01T12:00:00", "", "#DIV/0!", "TRUE"]],
        "xlsx",
    )
    db = tmp / "probe.sqlite"
    c = sqlite3.connect(db)
    try:
        c.executescript(
            "create table a(v TEXT);insert into a values ('1 mg/L');create table b(v REAL);create view c as select * from a;create table metadata(v TEXT);"
        )
    finally:
        c.close()
    asset = dict(asset_id="A", role="data_table", issues=[])
    before = hashfile(db)
    ts, _ = parse(db, asset)
    require(
        len(ts) == 2
        and "sqlite_text_numeric_mix:v" in ts[0]["faults"]
        and "empty_table:b" in asset["issues"]
        and hashfile(db) == before,
        "sqlite",
    )
    doc = tmp / "task.md"
    write(
        doc,
        "a|b\n---|---\n1|2\n~~~\nrule\n~~~\nReferences\nMethods: author et al. 1995\nAppendix A\nreset",
    )
    tables, cs = parse(doc, dict(role="control_meta", asset_id="A", issues=[]))
    body = canon(cs)
    require(
        not tables
        and "rule" in body
        and "reset" in body
        and "1995" not in body
        and BODY_HEADING.match("3.1 Results — cohort"),
        "chunks",
    )
    require(
        clean_value("Na", dict(scale="nominal"), {}, {})[0] == "Na"
        and clean_value("NA", dict(scale="nominal"), {}, {})[0] == "",
        "Na",
    )
    require(doc.stat().st_mode & 0o777 == 0o644, "mode")
    try:
        os.chmod(doc, 0)
        require(dict(walk(tmp, []))[doc] == "unreadable", "permission")
    finally:
        os.chmod(doc, 0o644)


def pdfs(tmp):
    p = tmp / "probe.pdf"
    write(p, b"%PDF-1.4\n/Encrypt 7 0 R\n%%EOF")
    with patch(
        "common.subprocess.run",
        return_value=subprocess.CompletedProcess(
            [], 0, b"The measured concentration (cid:12) is reported in grams"
        ),
    ):
        info = extract_pdf(p)
        require(
            "partial_glyph_loss" in info["issues"] and info["pages"] and len(info["attempts"]) == 5,
            "glyph fallback",
        )
    require(extract_pdf(p, True)["status"] == "corrupt_or_encrypted", "encrypted")
    stream = base64.a85encode(b"BT (Known sample) Tj ET") + b"~>"
    write(
        p,
        b"%PDF-1.4\n1 0 obj << /Type /Page /Contents 2 0 R >> endobj\n2 0 obj << /Filter /ASCII85Decode >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n%%EOF"
        + b" " * 1500,
    )
    require("Known sample" in canon(extract_pdf(p, True)["pages"]), "ASCII85")
    write(p, b"%PDF-1.4\n/Subtype /Image\n%%EOF")
    require(extract_pdf(p, True)["status"] == "unextractable_scan_layer", "scan")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        n = package(root, "--strict-github" in sys.argv)
        formats(root)
        pdfs(root)

        def demo(args):
            return json.loads(
                subprocess.check_output(
                    [sys.executable, "-B", str(ROOT / "examples/run_minimal_demo.py"), *args],
                    text=True,
                    timeout=420,
                )
            )

        first = demo([])
        second = demo(["--stdlib-only"])
        require(
            first["fingerprint"] == second["fingerprint"]
            and first["status"] == second["status"] == "complete",
            "dual mode",
        )
        print(canon(dict(files=n, modes=2, **first)))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(str(e)[:450])
        sys.exit(2)
