from common import *


def main(a):
    inv = load(a.work / "data_inventory.json")
    data = []
    if a.dict or a.workorder:
        ids = [
            x["asset_id"]
            for x in inv["assets"]
            if (x["role"] == "data_dictionary") == a.dict or (x["role"] == "data_table" and a.dict)
        ]
        data = [x for x in readlines(a.work / "rule_chunks.jsonl") if x["anchor"].split(":")[0] in ids]
    else:
        for t in inv["tables"]:
            if a.table and t["table_id"] != a.table:
                continue
            if a.faults:
                data.append(t["faults"])
            elif a.design:
                data.append([t["variables"], t["design"]])
            elif a.list or not (a.table or a.search):
                data.append([t["table_id"], t["name"], t["columns"], len(t["rows"])])
            else:
                s = slice(*[int(i) if i else None for i in a.rows.split(":")])
                data.extend(
                    {k: r[k] for k in (a.cols.split(",") if a.cols else (t.get("columns") or list(r)))}
                    for r in t["rows"][s]
                )
    rows = list(map(canon, data))
    if a.search:
        rows = [r for r in rows if re.search(a.search if a.regex else re.escape(a.search), r, re.I)]
    page = rows[a.offset : a.offset + min(50, max(1, a.limit))]
    cap = max(1, min(6000, a.max_chars) - 1)
    width = cap // max(1, len(page)) - 1
    print(
        "\n".join(v if len(v) <= width else v[: max(0, width - 14)] + "… --offset/cols" for v in page)[
            :cap
        ]
    )
    return dict(offset=a.offset, total=len(rows))


if __name__ == "__main__":
    p = parser()
    for k in "list faults design dict workorder regex".split():
        p.add_argument("--" + k, action="store_true")
    for k in "table cols search".split():
        p.add_argument("--" + k)
    p.add_argument("--rows", default=":")
    for k, x in [("limit", 20), ("offset", 0), ("max-chars", 6000)]:
        p.add_argument("--" + k, type=int, default=x)
    cli("stat_data_inspect", p, main)
