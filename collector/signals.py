#!/usr/bin/env python3
"""허가 신호 분석: 허가가 실제 계약으로 이어지는지, 얼마나 빨리, 얼마에

  data/permits-*.json (서울시 토지거래허가) + data/trades/{시군구}.json (국토부 매매 실거래)
  → data/signals.json (보고서 1장 '허가 신호'가 읽는 작은 요약)

짝짓기
  - 같은 구·법정동·지번(같은 단지)의 허가와 실거래를 날짜 순서대로 1:1로 묶습니다.
    허가 하나에 그 뒤(같은 날 포함) 120일 안의, 아직 다른 허가와 묶이지 않은 가장 이른 계약.
    허가 자료엔 동·호수가 없어 큰 단지에선 '어느 허가의 계약인지'는 어림이지만, 비율·일수 집계엔 충분합니다.
  - 대상: 승인(허가)된 건 중 그 지번에 2023년 이후 실거래가 한 번이라도 있는 곳(아파트·연립·다세대).
    단독주택·토지처럼 이 실거래 자료에 없는 유형은 빼서 비율이 낮게 나오지 않게 합니다.
  - 관찰 가능: 계약 신고 기한이 30일이라, 'X일 안 계약' 비율은 허가일 + X + 30일이 실거래 자료 날짜보다 앞선 허가만 셉니다.
  - 계약가 변화: 묶인 계약 가격 ÷ 같은 단지·비슷한 면적(±2㎡)의 직전 계약(1년 안, 해제 제외) − 1 의 중간값.

  python3 collector/signals.py
표준 라이브러리만 씁니다.
"""
import glob, json, os, re, statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
WINDOW = 120
GU = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구", "11230": "동대문구",
    "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구", "11530": "구로구", "11545": "금천구",
    "11560": "영등포구", "11590": "동작구", "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}
NON = ["취소", "취하", "불허가", "반려", "기타"]


def nj(j):
    j = re.sub(r"\s", "", str(j or ""))
    j = re.sub("번지$", "", j)
    j = re.sub(r"^(산?)0+(?=\d)", r"\1", j)
    j = re.sub(r"-0+(?=\d)", "-", j)
    return re.sub(r"-0+$", "", j)


def d8(s):
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def med(xs):
    return round(statistics.median(xs), 1) if xs else None


def pct(a, b):
    return round(100 * a / b, 1) if b else None


def load():
    permits = []
    for f in sorted(glob.glob(os.path.join(DATA, "permits-*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        fi = {k: i for i, k in enumerate(d["fields"])}
        for r in d["rows"]:
            a = str(r[fi["ADDRESS"]]).split()
            if len(a) < 3 or len(r[fi["HNDL_YMD"]]) != 8:
                continue
            permits.append({"d": r[fi["HNDL_YMD"]], "sg": r[fi["SGG_CD"]], "dong": a[1], "jb": nj(a[-1]),
                            "st": r[fi["JOB_GBN_NM"]], "pur": r[fi["USE_PURP"]]})
    trades, t_at = {}, ""
    for f in glob.glob(os.path.join(DATA, "trades", "1*.json")):
        sg = os.path.basename(f)[:5]
        d = json.load(open(f, encoding="utf-8"))
        for m, v in (d.get("months") or {}).items():
            if v.get("at", "") > t_at:
                t_at = v["at"]
        for t in d["rows"]:
            trades.setdefault((sg, str(t[1]).replace(" ", ""), nj(t[2])), []).append(t)
    for k in trades:
        trades[k].sort(key=lambda t: t[0])
    return permits, trades, t_at


def match(permits, trades):
    """허가마다 {lag, cancel, prem} (짝 없으면 lag None). 대상 밖(실거래 없는 지번)은 빠짐"""
    by_place = defaultdict(list)
    for p in permits:
        if p["st"] == "허가":
            by_place[(p["sg"], p["dong"], p["jb"])].append(p)
    out = []
    for k, ps in by_place.items():
        ts = trades.get(k)
        if not ts:
            continue
        used = set()
        for p in sorted(ps, key=lambda p: p["d"]):
            pd = d8(p["d"])
            hit = None
            for i, t in enumerate(ts):
                if i in used or t[0] < p["d"]:
                    continue
                if (d8(t[0]) - pd).days > WINDOW:
                    break
                hit = i
                break
            rec = {"d": p["d"], "sg": p["sg"], "lag": None, "cancel": False, "prem": None}
            if hit is not None:
                used.add(hit)
                t = ts[hit]
                rec["lag"] = (d8(t[0]) - pd).days
                rec["cancel"] = bool(t[7])
                if not t[7] and t[4] and t[6]:
                    lim = (d8(t[0]) - timedelta(days=365)).strftime("%Y%m%d")
                    prev = [x for x in ts[:hit] if not x[7] and x[4] and abs(x[4] - t[4]) <= 2 and lim <= x[0] < t[0]]
                    if prev:
                        rec["prem"] = round((t[6] / prev[-1][6] - 1) * 100, 2)
            out.append(rec)
    return out


def cohort(recs, t_at):
    """묶음 하나의 숫자. X일 비율은 관찰 가능한 허가만"""
    n = len(recs)
    res = {"n": n}
    for x in (7, 14, 30, 60, WINDOW):
        cut = (t_at - timedelta(days=x + 30)).strftime("%Y%m%d")
        obs = [r for r in recs if r["d"] <= cut]
        res[f"c{x}"] = pct(sum(1 for r in obs if r["lag"] is not None and r["lag"] <= x), len(obs)) if len(obs) >= max(20, n * 0.6) else None
    conv = [r["lag"] for r in recs if r["lag"] is not None]
    res["now"] = pct(len(conv), n)                          # 지금까지 계약 신고된 비율 (관찰 기간이 짧으면 낮음)
    res["med"] = med(conv)
    res["slow"] = pct(sum(1 for l in conv if l > 14), len(conv))   # 계약까지 2주 넘게 걸린 비율
    res["cancel"] = pct(sum(1 for r in recs if r["cancel"]), len(conv))
    pr = [r["prem"] for r in recs if r["prem"] is not None]
    res["prem"] = med(pr)
    res["premN"] = len(pr)
    return res


def main():
    now = datetime.now(KST)
    permits, trades, t_at_s = load()
    if not permits or not trades:
        print("[신호] 자료 없음 — 건너뜀")
        return
    t_at = date.fromisoformat(t_at_s) if t_at_s else now.date()
    end = max(p["d"] for p in permits)
    end_d = d8(end)
    recs = match(permits, trades)
    approved = sum(1 for p in permits if p["st"] == "허가")

    # 월별 (허가월)
    bym = defaultdict(list)
    for r in recs:
        bym[r["d"][:6]].append(r)
    monthly = [{"m": m, **cohort(v, t_at)} for m, v in sorted(bym.items())]

    # 주별 (월요일 시작) 최근 30주: 전환 + 비승인
    wk0 = end_d - timedelta(days=end_d.weekday())
    weeks = [wk0 - timedelta(days=7 * k) for k in range(29, -1, -1)]
    weekly = []
    for ws in weeks:
        a, b = ws.strftime("%Y%m%d"), (ws + timedelta(days=6)).strftime("%Y%m%d")
        rs = [r for r in recs if a <= r["d"] <= b]
        allp = [p for p in permits if a <= p["d"] <= b]
        non = {s: sum(1 for p in allp if p["st"] == s) for s in NON}
        row = {"w": ws.isoformat(), **cohort(rs, t_at), "all": len(allp), "non": non, "nonN": sum(non.values())}
        row["partial"] = b > end
        weekly.append(row)

    # 구별: 최근 관찰 가능한 3개월(허가일 61~150일 전) vs 그 전 3개월(151~240일 전), 120일 미계약은 151~240일 전 묶음
    def rng(lo, hi):
        return (end_d - timedelta(days=hi)).strftime("%Y%m%d"), (end_d - timedelta(days=lo)).strftime("%Y%m%d")
    R1, R0, R90, N8, N8p = rng(61, 150), rng(151, 240), rng(0, 89), rng(0, 55), rng(56, 111)
    inr = lambda d, r: r[0] <= d <= r[1]

    def area(pred_r, pred_p):
        rs = [r for r in recs if pred_r(r)]
        ps = [p for p in permits if pred_p(p)]
        cur, prev = [r for r in rs if inr(r["d"], R1)], [r for r in rs if inr(r["d"], R0)]
        c1, c0 = cohort(cur, t_at), cohort(prev, t_at)
        n8 = [p for p in ps if inr(p["d"], N8)]
        n8p = [p for p in ps if inr(p["d"], N8p)]
        non8, non8p = sum(1 for p in n8 if p["st"] != "허가"), sum(1 for p in n8p if p["st"] != "허가")
        return {"n90": sum(1 for p in ps if p["st"] == "허가" and inr(p["d"], R90)), "base": len(cur),
                "c30": c1["c30"], "c30prev": c0["c30"], "c7": c1["c7"], "c7prev": c0["c7"], "med": c1["med"], "medPrev": c0["med"],
                "slow": c1["slow"], "none120": (None if c0["c120"] is None else round(100 - c0["c120"], 1)),
                "prem": c1["prem"], "premN": c1["premN"], "premPrev": c0["prem"], "cancel": c1["cancel"],
                "non8": pct(non8, len(n8)), "non8prev": pct(non8p, len(n8p)), "non8N": non8}
    gu = {GU[sg]: area(lambda r, sg=sg: r["sg"] == sg, lambda p, sg=sg: p["sg"] == sg) for sg in GU}
    seoul = area(lambda r: True, lambda p: True)

    out = {"v": 1, "updatedAt": now.isoformat(timespec="minutes"), "permitsThrough": f"{end[:4]}-{end[4:6]}-{end[6:]}",
           "tradesAt": t_at.isoformat(), "window": WINDOW,
           "universe": {"approved": approved, "matched": len(recs), "converted": sum(1 for r in recs if r["lag"] is not None)},
           "ranges": {"cur": [R1[0], R1[1]], "prev": [R0[0], R0[1]], "n8": [N8[0], N8[1]], "n8prev": [N8p[0], N8p[1]]},
           "monthly": monthly, "weekly": weekly, "seoul": seoul, "gu": gu}
    with open(os.path.join(DATA, "signals.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"[신호] 허가 {approved:,}건 중 대상 {len(recs):,}건 · 계약 연결 {out['universe']['converted']:,}건 · "
          f"서울 30일 안 계약 {seoul['c30']}% (이전 {seoul['c30prev']}%) · 중간 {seoul['med']}일 · 계약가 변화 {seoul['prem']}% · "
          f"{os.path.getsize(os.path.join(DATA, 'signals.json')) / 1024:.0f}KB", flush=True)


if __name__ == "__main__":
    main()
