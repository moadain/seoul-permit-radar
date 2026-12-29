#!/usr/bin/env python3
"""
허가 필지별 주택 종류 판별 → data/kinds.json

토지거래허가 원자료에는 건물 종류가 없으므로, 같은 필지(구·법정동·지번)를 아래 자료와 대조합니다.
  ① 건축물대장 (data/bld.json, 건물 주용도)       — 공식 용도라 가장 우선
  ② 단지명 DB (data/apt.json, 아파트 실거래 단지)
  ③ 국토부 실거래 (data/trades/*.json, 아파트 / 연립·다세대 구분)
자료끼리 아파트·빌라로 서로 다르면 '혼합'(아파트와 연립·다세대가 섞인 단지일 가능성)으로 둡니다.

행: [구, 법정동, 지번, 종류(아파트|빌라|혼합|기타), 설명, 근거(bld+apt+trade), 연립·다세대 이름(실거래)]
판별 근거가 하나도 없는 필지는 싣지 않습니다(앱에서 '미확인').
collect.py 가 매시간 부르고, 단독으로도 실행할 수 있습니다:  python3 collector/build_kinds.py
"""
import glob, json, os, re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
OUT = os.path.join(DATA, "kinds.json")
JIBUN_RE = re.compile(r"^(산)?(\d+)(?:-(\d+))?$")
VILLA = {"연립", "다세대", "연립주택", "다세대주택"}
OTHER = {"도시형생활주택", "오피스텔", "단독·다가구", "단독주택", "다가구주택", "다중주택", "기숙사"}


def nj(j):
    """지번 정규화: '0056-0045' → '56-45', '12-0' → '12', '산 3' → '산3'. 형식이 다르면 공백만 지움"""
    s = re.sub(r"\s+", "", str(j or "")).replace("번지", "")
    m = JIBUN_RE.match(s)
    if not m:
        return s
    return (m.group(1) or "") + str(int(m.group(2))) + (f"-{int(m.group(3))}" if m.group(3) and int(m.group(3)) else "")


def load(name):
    try:
        return json.load(open(os.path.join(DATA, name), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def permit_lots():
    lots = set()
    for f in glob.glob(os.path.join(DATA, "permits-*.json")):
        d = json.load(open(f, encoding="utf-8")); i = d["fields"].index("ADDRESS")
        for r in d["rows"]:
            p = str(r[i]).split()
            if len(p) >= 3:
                lots.add((p[0], re.sub(r"\s+", "", p[1]), nj("".join(p[2:]))))
    return lots


def build(quiet=False):
    lots = permit_lots()
    apt = {(r[0], re.sub(r"\s+", "", r[1]), nj(r[2])) for r in (load("apt.json") or {}).get("rows", [])}
    bld = {}
    for r in (load("bld.json") or {}).get("rows", []):
        bld.setdefault((r[0], re.sub(r"\s+", "", r[1]), nj(r[2])), r)
    tr = defaultdict(lambda: {"A": 0, "R": Counter(), "names": Counter()})
    for f in glob.glob(os.path.join(DATA, "trades", "1*.json")):
        t = json.load(open(f, encoding="utf-8")); gu = t.get("gu", "")
        for r in t.get("rows", []):
            k = (gu, re.sub(r"\s+", "", r[1]), nj(r[2]))
            if k not in lots:
                continue
            x = tr[k]
            if r[10] == "A":
                x["A"] += 1
            else:
                x["R"]["연립" if r[10] == "R연" else "다세대" if r[10] == "R다" else "연립·다세대"] += 1
                nm = r[3].strip()
                if nm and re.sub(r"[()\s]", "", nm) not in (k[2], re.sub(r"[()\s]", "", r[2])):   # '(154-16)'처럼 지번뿐인 이름은 버림
                    x["names"][nm] += 1

    rows, tally = [], Counter()
    for k in sorted(lots):
        votes, src, desc, vname = [], [], [], ""
        b = bld.get(k)
        if b and b[4]:
            bk = b[4]
            v = "아파트" if bk == "아파트" else "빌라" if bk in VILLA else "기타" if bk in OTHER else ""
            if v:
                votes.append(v); src.append("bld")
                desc.append(f"건축물대장 {bk}" + (f" {b[5]}세대" if b[5] else "") + (f"·{b[6]}년" if b[6] else ""))
        if k in apt:
            votes.append("아파트"); src.append("apt"); desc.append("아파트 실거래 단지")
        t = tr.get(k)
        if t:
            nr = sum(t["R"].values())
            if t["A"] or nr:
                src.append("trade")
                if t["A"]:
                    votes.append("아파트")
                if nr:
                    votes.append("빌라")
                parts = ([f"아파트 {t['A']}건"] if t["A"] else []) + [f"{n} {c}건" for n, c in t["R"].most_common()]
                desc.append("실거래 " + " · ".join(parts))
                if t["names"]:
                    vname = t["names"].most_common(1)[0][0]
        if not votes:
            continue
        s = set(votes)
        if "기타" in s and len(s) == 1:
            kind = "기타"
        elif "기타" in s:            # 건축물대장이 기타라도 실거래가 있으면 실거래를 따름
            s.discard("기타"); kind = "혼합" if len(s) > 1 else s.pop()
        else:
            kind = "혼합" if len(s) > 1 else s.pop()
        rows.append([k[0], k[1], k[2], kind, " / ".join(desc), "+".join(src), vname])
        tally[kind] += 1
    data = {"v": 1, "updatedAt": datetime.now(KST).isoformat(timespec="minutes"),
            "fields": ["gu", "dong", "jibun", "kind", "detail", "src", "villaName"],
            "lots": len(lots), "count": len(rows), "tally": dict(tally), "rows": rows}
    old = load("kinds.json")
    if old and old.get("rows") == rows and old.get("lots") == len(lots):   # 내용이 같으면 그대로 (앱이 다시 받지 않게)
        if not quiet:
            print(f"[주택 종류] 변경 없음 · {dict(tally)}", flush=True)
        return old
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{"v":1,"updatedAt":"' + data["updatedAt"] + '","fields":' + json.dumps(data["fields"]) + ',"lots":' + str(len(lots)) +
                ',"count":' + str(len(rows)) + ',"tally":' + json.dumps(data["tally"], ensure_ascii=False) + ',\n"rows":[\n' +
                ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n]}\n")
    os.replace(tmp, OUT)
    if not quiet:
        print(f"[주택 종류] 허가 필지 {len(lots):,}곳 중 판별 {len(rows):,}곳 · {dict(tally)}", flush=True)
    return data


if __name__ == "__main__":
    build()
