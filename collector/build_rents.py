#!/usr/bin/env python3
"""
국토교통부 전월세 실거래 → data/rents/{시군구코드}-{연도}.json + data/rents/summary.json

  - 아파트 전월세 (RTMSDataSvcAptRent)
  - 연립다세대 전월세 (RTMSDataSvcRHRent)

매매(build_trades.py)와 같은 기간(2023-01~)을 보관합니다. 자료가 매매의 몇 배라 구·연도별로 파일을 나누고,
같은 단지(동·지번·이름)는 lots 표에 한 번만 적고 거래 줄은 그 번호를 씁니다. 매일 최근 3개월만 다시 받으므로
지난 연도 파일은 바뀌지 않습니다.

파일 형식
  {"v":1, "sgg", "gu", "year", "months": {YYYYMM: {count, at}},
   "lots": [[동, 지번, 이름, 종류(A|R연|R다|R), 건축연도]],
   "rows": [[계약일(YYYYMMDD 정수), lot번호, 전용㎡, 층, 보증금(만원), 월세(만원), 계약구분(0 없음·1 신규·2 갱신),
             (갱신이면) 종전 보증금, 종전 월세, 갱신요구권 사용(1|0)]]}

summary.json: 보고서용 구별·월별 집계(전세·월세 건수, 월세 비중, 전세 중간 보증금, 전세가율, 갱신 비율·인상률).

  DATA_GO_KR_KEY=... python3 collector/build_rents.py          # 최근 3개월 갱신 + 아직 없는 달
  DATA_GO_KR_KEY=... python3 collector/build_rents.py --full   # 처음부터 전부
  python3 collector/build_rents.py --summary                   # 받은 파일로 집계만 다시
"""
import glob, json, os, re, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from statistics import median

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_apt as B  # noqa: E402

KST = timezone(timedelta(hours=9))
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
DIR = os.path.join(ROOT, "rents")
START = (2023, 1)
RECENT = 3
SVC = {"A": "RTMSDataSvcAptRent", "R": "RTMSDataSvcRHRent"}
MINUTES = float(os.environ.get("RENTS_MINUTES", "48"))   # 이 시간이 지나면 새 구는 시작하지 않음
WORKERS = int(os.environ.get("RENTS_WORKERS", "6"))
DOWN_AFTER = 8
calls = 0
fail_streak = 0
lock = threading.Lock()


class NoAccess(Exception):
    pass


def months_between(a, b):
    y, m = a
    while (y, m) <= b:
        yield f"{y}{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def num(s, f=int):
    try:
        return f(str(s).replace(",", "").strip())
    except ValueError:
        return None


def fetch(kind, sgg, ym):
    """한 구·한 달 → [(lotkey, row)]"""
    global calls, fail_streak
    key = os.environ["DATA_GO_KR_KEY"].strip()
    svc, out, page = SVC[kind], [], 1
    while True:
        url = (f"https://apis.data.go.kr/1613000/{svc}/get{svc}?serviceKey={urllib.parse.quote(key, safe='')}"
               f"&LAWD_CD={sgg}&DEAL_YMD={ym}&pageNo={page}&numOfRows=1000")
        last = None
        for i in range(4):
            with lock:
                calls += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "seoul-permit-radar"}), timeout=45) as r:
                    root = ET.fromstring(r.read())
                code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
                if code not in ("00", "000"):
                    raise RuntimeError(f"결과코드 {code} {root.findtext('.//resultMsg') or root.findtext('.//returnAuthMsg')}")
                break
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise NoAccess(f"{svc} HTTP {e.code}")
                last = e
            except Exception as e:
                last = e
            time.sleep(2 * (i + 1))
        else:
            with lock:
                fail_streak += 1
            raise RuntimeError(f"{svc} {sgg} {ym}: {last}")
        with lock:
            fail_streak = 0
        items = root.findall(".//item")
        for it in items:
            g = lambda t: (it.findtext(t) or "").strip()  # noqa: E731
            y, m, d = num(g("dealYear")), num(g("dealMonth")), num(g("dealDay"))
            dep, mon = num(g("deposit")), num(g("monthlyRent"))
            if not (y and m and d) or dep is None:
                continue
            area = num(g("excluUseAr"), float)
            area = round(area, 2) if area else 0
            kd = "A" if kind == "A" else ("R" + (g("houseType")[:1] if g("houseType") else ""))
            name = g("aptNm") if kind == "A" else g("mhouseNm")
            ct = {"신규": 1, "갱신": 2}.get(g("contractType"), 0)
            row = [y * 10000 + m * 100 + d, None, area, num(g("floor")), dep, mon or 0, ct]
            if ct == 2:
                pd, pm = num(g("preDeposit")), num(g("preMonthlyRent"))
                row += [pd, pm, 1 if g("useRRRight") else 0]
            out.append(((g("umdNm"), g("jibun"), name, kd, g("buildYear")), row))
        total = int(root.findtext(".//totalCount") or 0)
        if page * 1000 >= total or not items:
            return out
        page += 1


def year_path(sgg, year):
    return os.path.join(DIR, f"{sgg}-{year}.json")


def read_year(sgg, year):
    p = year_path(sgg, year)
    if not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


def write_year(sgg, gu, year, months, recs):
    """recs: [(lotkey, row)] → lots 표로 묶어 저장"""
    lots, idx, rows = [], {}, []
    for lk, row in sorted(recs, key=lambda x: (x[1][0], x[0][0], x[0][1])):
        k = lk[:4]
        if k not in idx:
            idx[k] = len(lots)
            lots.append(list(lk))
        r = list(row)
        r[1] = idx[k]
        while len(r) > 7 and r[-1] in (None,):
            r.pop()
        rows.append(r)
    tmp = year_path(sgg, year) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{"v":1,"sgg":"' + sgg + '","gu":"' + gu + '","year":' + str(year) + ',"months":' + json.dumps(months, sort_keys=True) +
                ',\n"lots":[\n' + ",\n".join(json.dumps(l, ensure_ascii=False, separators=(",", ":")) for l in lots) +
                '\n],\n"rows":[\n' + ",\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n]}\n")
    os.replace(tmp, year_path(sgg, year))
    return len(rows)


def unpack(d):
    """파일 → [(lotkey, row)]"""
    lots = d.get("lots", [])
    return [(tuple(lots[r[1]]), r) for r in d.get("rows", [])]


def collect(full):
    now = datetime.now(KST)
    today = now.date()
    os.makedirs(DIR, exist_ok=True)
    all_months = list(months_between(START, (today.year, today.month)))
    recent = all_months[-RECENT:]
    status, errors, skipped, partial = {}, [], [], []
    print(f"[전월세] {now:%Y-%m-%d %H:%M} KST · {all_months[0]}~{all_months[-1]} · 이번에 받는 달 {'전부' if full else ', '.join(recent)} + 없는 달", flush=True)
    t0 = time.time()

    def do_gu(sgg, gu):
        if time.time() - t0 > MINUTES * 60:
            skipped.append(gu)
            return
        years = sorted({int(m[:4]) for m in all_months})
        old = {y: read_year(sgg, y) for y in years}
        have = {m: info for y in years if old[y] for m, info in old[y].get("months", {}).items()}
        old_recs = {y: unpack(old[y]) if old[y] else [] for y in years}
        months, recs = {y: {} for y in years}, {y: [] for y in years}
        touched = set()
        for ym in all_months:
            y = int(ym[:4])
            keep = lambda: (months[y].__setitem__(ym, have[ym]), recs[y].extend(x for x in old_recs[y] if str(x[1][0])[:6] == ym)) if ym in have else None  # noqa: E731
            need = full or ym in recent or ym not in have or len(have[ym].get("kinds", [])) < len([k for k in SVC if status.get(k) != "no-access"])
            if not need:
                keep()
                continue
            if time.time() - t0 > (MINUTES + 4) * 60 or fail_streak >= DOWN_AFTER:
                if gu not in partial:
                    partial.append(gu)
                keep()
                continue
            got = []
            for k in SVC:
                if status.get(k) == "no-access":
                    continue
                try:
                    got += fetch(k, sgg, ym)
                    status.setdefault(k, "ok")
                except NoAccess as e:
                    status[k] = "no-access"
                    print(f"  · {e} → 이 종류는 건너뜀", flush=True)
                except Exception as e:
                    errors.append(str(e))
                    print("  ! " + str(e)[:160], flush=True)
                    got = None
                    break
            if got is None:
                keep()
                continue
            got = [x for x in got if str(x[1][0])[:6] == ym]
            months[y][ym] = {"count": len(got), "at": now.strftime("%Y-%m-%d"), "kinds": [k for k in SVC if status.get(k) == "ok"]}
            recs[y] += got
            touched.add(y)
        n = 0
        for y in years:
            if y in touched or (old[y] is None and months[y]):
                n += write_year(sgg, gu, y, months[y], recs[y])
            else:
                n += len(recs[y])
        print(f"  {gu}: {n:,}건 (아파트 {sum(1 for y in years for x in recs[y] if x[0][3] == 'A'):,} · 연립다세대 {sum(1 for y in years for x in recs[y] if x[0][3] != 'A'):,})", flush=True)

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(lambda kv: do_gu(*kv), B.GU.items()))
    if skipped:
        print(f"  · 시간 한도({MINUTES:.0f}분)로 다음 실행에 넘긴 구: {', '.join(skipped)}", flush=True)
    if partial:
        print(f"  · 일부 달만 받고 다음 실행에 넘긴 구{' (서버 연속 실패)' if fail_streak >= DOWN_AFTER else ''}: {', '.join(partial)}", flush=True)
    meta = {"v": 1, "updatedAt": now.isoformat(timespec="minutes"), "from": all_months[0], "to": all_months[-1],
            "kinds": {k: status.get(k, "skip") for k in SVC}, "calls": calls, "errors": errors[:20], "deferred": skipped + partial}
    with open(os.path.join(DIR, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"[완료] 호출 {calls:,}회 · 종류별 {meta['kinds']} · 오류 {len(errors)}", flush=True)


# ---------------- 보고서용 집계 ----------------
def norm_jibun(j):
    j = re.sub(r"\s", "", str(j or "")).replace("산", "")
    m = re.match(r"^0*(\d+)(?:-0*(\d+))?$", j)
    if not m:
        return j
    return m.group(1) + (f"-{m.group(2)}" if m.group(2) and m.group(2) != "0" else "")


def ratio_pairs(sales, jeonse):
    """같은 단지(동·지번)·같은 평형(전용 ±1.5㎡)에 매매와 전세가 모두 있으면 전세 중간값 ÷ 매매 중간값"""
    S = {}
    for (dong, jib, area, amt) in sales:
        S.setdefault((dong, jib), []).append((area, amt))
    J = {}
    for (dong, jib, area, dep) in jeonse:
        J.setdefault((dong, jib), []).append((area, dep))
    out = []
    for k, js in J.items():
        ss = S.get(k)
        if not ss:
            continue
        js.sort()
        used = set()
        for a, _ in js:
            b = round(a)
            if b in used:
                continue
            jv = [d for x, d in js if abs(x - a) <= 1.5]
            sv = [m for x, m in ss if abs(x - a) <= 1.5]
            if jv and sv:
                used.add(b)
                out.append(median(jv) / median(sv))
    return out


def summarize():
    now = datetime.now(KST)
    files = sorted(glob.glob(os.path.join(DIR, "1*-20*.json")))
    if not files:
        return
    by_gu = {}
    for f in files:
        d = json.load(open(f, encoding="utf-8"))
        g = by_gu.setdefault(d["gu"], {"sgg": d["sgg"], "recs": [], "months": {}})
        g["recs"] += unpack(d)
        g["months"].update(d.get("months", {}))
    last_full = (now.replace(day=1) - timedelta(days=1)).strftime("%Y%m")   # 지난달 = 신고가 거의 다 들어온 마지막 달
    months = sorted({m for g in by_gu.values() for m in g["months"]})
    if last_full not in months and months:
        last_full = months[-1]
    ms = [m for m in months if m <= last_full]
    win = ms[-3:]                     # 최근 3개월(지난달까지)
    prev = ms[-6:-3]
    win_from = int(win[0] + "01") if win else 0
    win_to = int(win[-1] + "31") if win else 0

    def stats(recs, sales):
        R = [r for _, r in recs if win_from <= r[0] <= win_to]
        A = [(lk, r) for lk, r in recs if win_from <= r[0] <= win_to and lk[3] == "A"]
        j = [r for r in R if r[5] == 0]
        w = [r for r in R if r[5] > 0]
        aj = [r for lk, r in A if r[5] == 0]
        mid = [r[4] for r in aj if 60 < r[2] <= 85]
        typed = [r for r in R if r[6]]
        ren = [r for r in R if r[6] == 2]
        rates = [r[4] / r[7] - 1 for r in ren if r[5] == 0 and len(r) > 8 and r[7] and not r[8]]
        rr = [r for r in ren if len(r) > 9 and r[9]]
        pairs = ratio_pairs(sales, [(lk[0], norm_jibun(lk[1]), r[2], r[4]) for lk, r in A if r[5] == 0])
        return {"j": len(j), "w": len(w), "wShare": round(len(w) / len(R) * 100, 1) if R else None,
                "aptJ": len(aj), "aptJMed": round(median(mid)) if mid else None, "aptJMedN": len(mid),
                "typed": round(len(typed) / len(R) * 100, 1) if R else None,
                "renew": round(len(ren) / len(typed) * 100, 1) if typed else None,
                "raise": round(median(rates) * 100, 1) if rates else None, "raiseN": len(rates),
                "raise5": round(sum(1 for x in rates if x <= 0.0501) / len(rates) * 100, 1) if rates else None,
                "rr": round(len(rr) / len(ren) * 100, 1) if ren else None,
                "ratio": round(median(pairs) * 100, 1) if pairs else None, "ratioN": len(pairs)}

    def sales_of(sgg):
        try:
            d = json.load(open(os.path.join(ROOT, "trades", f"{sgg}.json"), encoding="utf-8"))
        except Exception:
            return []
        return [(t[1], norm_jibun(t[2]), t[4], t[6]) for t in d.get("rows", [])
                if t[10] == "A" and not t[7] and not t[8] and win_from <= int(t[0]) <= win_to and t[4]]

    gu_out, all_recs, all_sales = {}, [], []
    for gu, g in sorted(by_gu.items()):
        sales = sales_of(g["sgg"])
        series = {}
        for lk, r in g["recs"]:
            m = str(r[0])[:6]
            s = series.setdefault(m, [0, 0, 0, 0])   # 아파트 전세, 아파트 월세, 연립·다세대 전세, 연립·다세대 월세
            s[(0 if lk[3] == "A" else 2) + (1 if r[5] > 0 else 0)] += 1
        st = stats(g["recs"], sales)
        # 직전 3개월 아파트 전세 중간값(같은 60~85㎡)으로 변화율
        pv = [r[4] for lk, r in g["recs"] if lk[3] == "A" and r[5] == 0 and 60 < r[2] <= 85 and prev and int(prev[0] + "01") <= r[0] <= int(prev[-1] + "31")]
        st["aptJMedPrev"] = round(median(pv)) if pv else None
        st["series"] = {m: series[m] for m in sorted(series)}
        gu_out[gu] = st
        all_recs += g["recs"]
        all_sales += [(gu + s[0], s[1], s[2], s[3]) for s in sales]
    # 서울 전체 (전세가율은 구 이름을 붙여 동 이름이 겹치지 않게)
    seoul = stats([((gu + lk[0],) + tuple(lk[1:]), r) for gu, g in by_gu.items() for lk, r in g["recs"]], all_sales)
    pv = [r[4] for lk, r in all_recs if lk[3] == "A" and r[5] == 0 and 60 < r[2] <= 85 and prev and int(prev[0] + "01") <= r[0] <= int(prev[-1] + "31")]
    seoul["aptJMedPrev"] = round(median(pv)) if pv else None
    ser = {}
    for st in gu_out.values():
        for m, v in st["series"].items():
            s = ser.setdefault(m, [0, 0, 0, 0])
            for i in range(4):
                s[i] += v[i]
    seoul["series"] = {m: ser[m] for m in sorted(ser)}
    out = {"v": 1, "updatedAt": now.isoformat(timespec="minutes"), "from": months[0] if months else "", "to": months[-1] if months else "",
           "lastFull": last_full, "window": win, "prevWindow": prev, "seoul": seoul, "gu": gu_out}
    with open(os.path.join(DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print(f"[집계] 구 {len(gu_out)}곳 · 최근 3개월 {', '.join(win)} · 서울 전세 {seoul['j']:,} 월세 {seoul['w']:,} · 전세가율 {seoul['ratio']}% ({seoul['ratioN']:,}쌍)", flush=True)


if __name__ == "__main__":
    if "--summary" not in sys.argv:
        collect("--full" in sys.argv)
    summarize()
