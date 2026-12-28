#!/usr/bin/env python3
"""서울 아파트 시장 지표 수집·통계 (서울부동산정보광장, 2006년~)

자치구(25곳)와 서울 전체의 월별
  - 거래량: 매매·전세·월세 건수 (실거래 신고 기준, 계약월)
  - 평균 거래금액: 매매·전세 (만원)
를 받아 data/market.json 에 저장하고, 20년 통계(거래량-가격 선후행, 규제 전후, 단순 통계 전망)를 함께 계산합니다.

  python3 collector/market.py

표준 라이브러리만 씁니다.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
BASE = "https://land.seoul.go.kr/land"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "market.json")
IDX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "indices.json")   # indices.py 결과 (KB·부동산원)
FROM = "200601"

AREAS = {
    "11000": "서울", "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구",
    "11230": "동대문구", "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구",
    "11350": "노원구", "11380": "은평구", "11410": "서대문구", "11440": "마포구", "11470": "양천구",
    "11500": "강서구", "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
    "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}

# 서울 아파트 시장에 큰 영향을 준 정책 (통계 비교용)
EVENTS = [
    ("2008-09", "글로벌 금융위기(리먼 사태)"),
    ("2014-09", "9.1 대책 (재건축 연한 단축 등 규제 완화)"),
    ("2017-08", "8.2 대책 (투기과열지구·다주택 양도세 중과)"),
    ("2018-09", "9.13 대책 (종부세 강화·대출 규제)"),
    ("2019-12", "12.16 대책 (15억 초과 주담대 금지)"),
    ("2020-06", "토허제 첫 지정 (잠실·삼성·청담·대치)"),
    ("2021-04", "토허제 확대 (압구정·여의도·목동·성수)"),
    ("2022-07", "기준금리 빅스텝 (금리 급등기)"),
    ("2025-03", "토허제 강남3구·용산 전역 확대"),
    ("2025-10", "10.15 대책 (서울 전역 토허제)"),
]


def post(path, data, tries=4, timeout=120):
    body = urllib.parse.urlencode(data).encode()
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(BASE + path, data=body, headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "User-Agent": "Mozilla/5.0 (seoul-permit-radar market)",
                "Referer": BASE + "/rtms/aptTrend.do",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))["result"]
        except Exception as e:
            last = e
            time.sleep(4 * (i + 1))
    raise RuntimeError(f"{path} {data}: {last}")


def months(a, b):
    y, m = int(a[:4]), int(a[4:])
    out = []
    while f"{y}{m:02d}" <= b:
        out.append(f"{y}{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def fetch_area(cd, to):
    q = {"selectSigungu": cd, "changeBgnde": FROM, "changeEndde": to, "selectKind": "S"}
    cnt = {"매매": {}, "전세": {}, "월세": {}}
    for x in post("/rtms/getAptDealQntyList.do", q):
        k = (x.get("trGbnNm") or "").strip()
        if k in cnt and x.get("statYm"):
            cnt[k][x["statYm"]] = int(x.get("dealCnt") or 0)
    avg = {}
    for kind, key in (("S", "매매"), ("D", "전세")):
        avg[key] = {x["statYm"]: int(x["avgAmt"]) for x in post("/rtms/getAptDealPriceAvgList.do", dict(q, selectKind=kind))
                    if x.get("statYm") and x.get("avgAmt")}
    return cnt, avg


# ---------- 통계 ----------
def ma(xs, n):
    out = []
    for i in range(len(xs)):
        w = [v for v in xs[max(0, i - n + 1):i + 1] if v is not None]
        out.append(sum(w) / len(w) if len(w) == n else None)
    return out


def chg(xs, lag, fwd=False):
    """로그 변화율(%). fwd=True 면 t→t+lag, 아니면 t-lag→t"""
    out = []
    for i in range(len(xs)):
        j = i + lag if fwd else i - lag
        if not (0 <= j < len(xs)):
            out.append(None)
            continue
        a, b = (xs[i], xs[j]) if fwd else (xs[j], xs[i])
        if a in (None, 0) or b in (None, 0):
            out.append(None)
        else:
            out.append(100 * math.log(b / a))
    return out


def corr(a, b):
    p = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(p) < 24:
        return None, len(p)
    n = len(p)
    mx = sum(x for x, _ in p) / n
    my = sum(y for _, y in p) / n
    sx = math.sqrt(sum((x - mx) ** 2 for x, _ in p))
    sy = math.sqrt(sum((y - my) ** 2 for _, y in p))
    return (sum((x - mx) * (y - my) for x, y in p) / (sx * sy) if sx and sy else None), n


def ols(X, y):
    """최소제곱 (절편 포함). X: [[x1,x2..]], 반환 (계수, 잔차표준편차, R², n)"""
    rows = [([1.0] + list(x), t) for x, t in zip(X, y) if t is not None and all(v is not None for v in x)]
    n, k = len(rows), len(rows[0][0]) if rows else 0
    if n < 36:
        return None
    A = [[sum(r[0][i] * r[0][j] for r in rows) for j in range(k)] for i in range(k)]
    v = [sum(r[0][i] * r[1] for r in rows) for i in range(k)]
    # 가우스 소거
    M = [A[i] + [v[i]] for i in range(k)]
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        if abs(M[c][c]) < 1e-12:
            return None
        for r in range(k):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
    beta = [M[i][k] / M[i][i] for i in range(k)]
    res = [t - sum(b * xi for b, xi in zip(beta, x)) for x, t in rows]
    my = sum(t for _, t in rows) / n
    sst = sum((t - my) ** 2 for _, t in rows)
    sse = sum(e * e for e in res)
    return {"beta": beta, "sd": math.sqrt(sse / max(1, n - k)), "r2": 1 - sse / sst if sst else 0, "n": n}


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * q
    lo, hi = math.floor(i), math.ceil(i)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def sp(l):
    """로그 변화(×100) → 보통 % 변화"""
    return None if l is None else 100 * (math.exp(l / 100) - 1)


def r1(x, d=1):
    return None if x is None else round(x, d)


def stats_for(ms, vol, price, last_full, smooth=3):
    """ms: 월 목록, vol/price: 같은 길이 리스트. last_full: 통계에 쓰는 마지막 완결 월 인덱스.
    smooth: 가격 이동평균 개월 수 (평균 거래가는 3, 조사 지수(KB)는 1)"""
    vol = vol[:last_full + 1]
    price = price[:last_full + 1]
    ms = ms[:last_full + 1]
    v3, p3 = ma(vol, 3), ma(price, smooth)
    v_yoy = chg(v3, 12)            # 거래량(3개월 평균) 전년비
    p_yoy = chg(p3, 12)            # 가격(3개월 평균) 전년비
    out = {"lastMonth": ms[-1]}

    # 1) 거래량 → 가격 선행성: corr(거래량 전년비(t), 가격 전년비(t+k))
    lead = []
    for k in range(0, 13):
        c, n = corr(v_yoy, [p_yoy[i + k] if i + k < len(p_yoy) else None for i in range(len(p_yoy))])
        lead.append({"k": k, "r": r1(c, 2), "n": n})
    best = max((x for x in lead if x["r"] is not None), key=lambda x: x["r"], default=None)
    out["leadLag"] = {"series": lead, "best": best}

    # 2) 단순 통계 전망: 향후 h개월 가격변화 ~ 거래량 전년비 + 과거 12개월 가격변화(모멘텀)
    fc = {}
    for h in (6, 12):
        fut = chg(p3, h, fwd=True)
        m = ols(list(zip(v_yoy, p_yoy)), fut)
        if not m:
            continue
        x_now = (v_yoy[-1], p_yoy[-1])
        if None in x_now:
            continue
        pred = m["beta"][0] + m["beta"][1] * x_now[0] + m["beta"][2] * x_now[1]
        to_pct = lambda l: 100 * (math.exp(l / 100) - 1)
        fc[str(h)] = {"mid": r1(to_pct(pred)), "lo80": r1(to_pct(pred - 1.2816 * m["sd"])), "hi80": r1(to_pct(pred + 1.2816 * m["sd"])),
                      "r2": r1(m["r2"], 2), "n": m["n"], "bVol": r1(m["beta"][1], 3), "bMom": r1(m["beta"][2], 3)}
    out["forecast"] = fc
    out["now"] = {"volYoY": r1(sp(v_yoy[-1])), "priceYoY": r1(sp(p_yoy[-1])), "vol3": r1(v3[-1], 0), "price3": r1(p3[-1], 0)}

    # 3) 기저율: 과거 모든 시점의 향후 12개월 가격변화 분포 / 지금과 비슷한 거래량 국면일 때의 분포
    f12 = [r1(sp(x), 3) for x in chg(p3, 12, fwd=True)]
    allv = [x for x in f12 if x is not None]
    base = {"n": len(allv), "upShare": r1(100 * sum(1 for x in allv if x > 0) / len(allv)) if allv else None,
            "median": r1(pct(allv, .5)), "p10": r1(pct(allv, .1)), "p90": r1(pct(allv, .9))}
    if v_yoy[-1] is not None:
        lo, hi = v_yoy[-1] - 15, v_yoy[-1] + 15
        sim = [f for v, f in zip(v_yoy, f12) if v is not None and f is not None and lo <= v <= hi]
        base["similar"] = {"band": [r1(sp(lo), 0), r1(sp(hi), 0)], "n": len(sim),
                           "upShare": r1(100 * sum(1 for x in sim if x > 0) / len(sim)) if sim else None,
                           "median": r1(pct(sim, .5)), "p10": r1(pct(sim, .1)), "p90": r1(pct(sim, .9))}
    out["baseRate"] = base

    # 4) 계절성: 월별 거래량 지수 (12개월 이동평균 대비)
    v12 = ma(vol, 12)
    seas = {}
    for i, mm in enumerate(ms):
        if v12[i] and vol[i] is not None and i >= 6:
            seas.setdefault(mm[4:], []).append(vol[i] / v12[i])
    out["season"] = {m_: r1(100 * sum(v) / len(v), 0) for m_, v in sorted(seas.items())}

    # 5) 정책·사건 전후: 거래량(직전 3개월 → 이후 3개월), 가격(직전 3개월 평균 → 6·12개월 뒤)
    ev = []
    idx = {m_: i for i, m_ in enumerate(ms)}
    for ym, name in EVENTS:
        i = idx.get(ym.replace("-", ""))
        if i is None or i < 3:
            continue
        before_v = sum(vol[i - 3:i]) / 3
        after_v = sum(vol[i + 1:i + 4]) / 3 if i + 4 <= len(vol) else None
        def p_at(j):
            return p3[j] if 0 <= j < len(p3) else None
        b = p3[i - 1]
        row = {"ym": ym, "name": name,
               "vol": r1(100 * (after_v / before_v - 1)) if after_v and before_v else None,
               "p6": r1(100 * (p_at(i + 6) / b - 1)) if b and p_at(i + 6) else None,
               "p12": r1(100 * (p_at(i + 12) / b - 1)) if b and p_at(i + 12) else None}
        ev.append(row)
    out["events"] = ev

    # 6) 국면: 20년 중 지금 가격·거래량 위치(백분위)
    vv = [x for x in v_yoy if x is not None]
    pp = [x for x in p_yoy if x is not None]
    if vv and v_yoy[-1] is not None:
        out["now"]["volYoYPct"] = r1(100 * sum(1 for x in vv if x <= v_yoy[-1]) / len(vv), 0)
    if pp and p_yoy[-1] is not None:
        out["now"]["priceYoYPct"] = r1(100 * sum(1 for x in pp if x <= p_yoy[-1]) / len(pp), 0)
    return out


def align(src, ms):
    """indices.json 의 {dates, areas} → 월 목록 ms 에 맞춘 {지역코드: [값]}"""
    if not src or not src.get("dates"):
        return {}
    pos = {d: i for i, d in enumerate(src["dates"])}
    return {cd: [vals[pos[m]] if m in pos and pos[m] < len(vals) else None for m in ms] for cd, vals in src["areas"].items()}


def long_base(dates, vals):
    """조사 지수 전체 기간(1986~)의 12개월 뒤 변화 분포"""
    pts = [(d, v) for d, v in zip(dates, vals) if v]
    if len(pts) < 60:
        return None
    f = [100 * (pts[i + 12][1] / pts[i][1] - 1) for i in range(len(pts) - 12)]
    worst = min(range(len(f)), key=lambda i: f[i])
    return {"from": pts[0][0], "n": len(f), "upShare": r1(100 * sum(1 for x in f if x > 0) / len(f)), "median": r1(pct(f, .5)),
            "p10": r1(pct(f, .1)), "p90": r1(pct(f, .9)), "worst": {"ym": pts[worst][0], "chg": r1(f[worst])}}


def main():
    now = datetime.now(KST)
    cur = now.strftime("%Y%m")
    ms = months(FROM, cur)
    areas, errors = {}, {}
    if "--stats-only" in sys.argv:          # 다시 받지 않고 저장된 자료로 통계만 다시 계산 (개발용)
        old = json.load(open(OUT, encoding="utf-8"))
        ms, areas = old["months"], old["areas"]
    for cd, nm in ([] if areas else AREAS.items()):
        try:
            cnt, avg = fetch_area(cd, cur)
            areas[cd] = {"name": nm,
                         "sale": [cnt["매매"].get(m) for m in ms], "jeonse": [cnt["전세"].get(m) for m in ms],
                         "wolse": [cnt["월세"].get(m) for m in ms],
                         "salePrice": [avg["매매"].get(m) for m in ms], "jeonsePrice": [avg["전세"].get(m) for m in ms]}
            print(f"  {nm}: 매매 {sum(x or 0 for x in areas[cd]['sale']):,}건", flush=True)
        except Exception as e:
            errors[cd] = str(e)[:200]
            print(f"  {nm}: 실패 {e}", file=sys.stderr, flush=True)
    if "11000" not in areas or len(errors) > 5:
        print("[시장] 실패가 많아 저장하지 않음", file=sys.stderr)
        sys.exit(1)

    # 실거래 신고기한(계약 후 30일) 때문에 이번 달은 미완결, 지난달은 거의 완결(잠정)
    last_full = len(ms) - 2

    # 서울 '구 고정가중 가격지수': 서울 평균가는 비싼 구 거래가 줄면 실제 가격과 무관하게 떨어지므로(구성 효과),
    # 구별 평균가(3개월 평균)의 월간 변화율을 20년 누적 거래량 비중으로 고정 가중해 이어 붙인다. 2006-01 = 100
    gus = [cd for cd in areas if cd != "11000"]
    tot = {cd: sum(x or 0 for x in areas[cd]["sale"][:last_full + 1]) for cd in gus}
    wsum = sum(tot.values())
    p3s = {cd: ma(areas[cd]["salePrice"], 3) for cd in gus}
    idx = [None] * len(ms)
    for i in range(len(ms)):
        if i == 0 or idx[i - 1] is None:
            idx[i] = 100.0 if p3s[gus[0]][i] is not None else None
            continue
        num = den = 0.0
        for cd in gus:
            a0, a1 = p3s[cd][i - 1], p3s[cd][i]
            if a0 and a1:
                num += tot[cd] * math.log(a1 / a0)
                den += tot[cd]
        idx[i] = idx[i - 1] * math.exp(num / den) if den > wsum * 0.6 else idx[i - 1]
    areas["11000"]["index"] = [r1(x, 2) for x in idx]

    # KB·한국부동산원 지수 (indices.py). 통계의 가격은 KB 월간 지수(장기 기준) → 없으면 참고지수/평균가
    ind = json.load(open(IDX, encoding="utf-8")) if os.path.exists(IDX) else {}
    kbm = (ind.get("kb") or {}).get("saleMonthly") or {}
    kb, reb = align(kbm, ms), align((ind.get("reb") or {}).get("saleMonthly"), ms)
    for cd, a in areas.items():
        a["kb"], a["reb"] = kb.get(cd), reb.get(cd)
        if a["kb"] and sum(1 for x in a["kb"][:last_full + 1] if x) >= 120:
            series, smooth, src = a["kb"], 1, "kb"
        else:
            # 결측(거래 0건 월의 평균가)은 None 그대로. 서울 전체는 구성 효과를 없앤 지수로 통계를 낸다
            series, smooth, src = (a["index"], 3, "ref") if cd == "11000" else (a["salePrice"], 3, "avg")
        a["stats"] = stats_for(ms, [x or 0 for x in a["sale"]], series, last_full, smooth)
        a["stats"]["priceSource"] = src
        if kbm.get("areas", {}).get(cd):
            a["stats"]["longBase"] = long_base(kbm["dates"], kbm["areas"][cd])
    a = areas["11000"]
    a["stats"]["refPriceYoY"] = stats_for(ms, [x or 0 for x in a["sale"]], a["index"], last_full)["now"]["priceYoY"]
    a["stats"]["rawPriceYoY"] = stats_for(ms, [x or 0 for x in a["sale"]], a["salePrice"], last_full)["now"]["priceYoY"]

    # 한국부동산원 서울 아파트 매매가격 월간 변동률 (공식 지수, 최근값만 제공됨)
    try:
        rr = post("/rtms/getAptPriceChngRateMon.do", {})
        official = [{"ym": (x.get("dealYm") or "").strip(), "rate": x.get("chngRate")} for x in rr]
    except Exception as e:
        official = []
        errors["official"] = str(e)[:200]
    data = {"v": 1, "source": "서울부동산정보광장 아파트 동향(실거래 신고 기준, 계약월)", "updatedAt": now.strftime("%Y-%m-%dT%H:%M:%S+09:00"),
            "months": ms, "partial": [ms[-1]], "provisional": [ms[-2]], "official": official, "events": [{"ym": a, "name": b} for a, b in EVENTS],
            "areas": areas, "errors": errors,
            "indices": {"kb": (ind.get("kb") or {}).get("source"), "reb": (ind.get("reb") or {}).get("source"), "updatedAt": ind.get("updatedAt")},
            "note": "통계의 가격은 KB 월간 아파트 매매가격지수(없으면 평균 거래가 기반 참고지수)입니다. 평균 거래금액은 그달 거래된 단지·면적 구성에 따라 흔들립니다(지수 아님)."}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    s = areas["11000"]["stats"]
    print(f"[시장] 저장 {os.path.getsize(OUT):,}B · 서울 거래량 전년비 {s['now']['volYoY']}% · 지수 전년비 {s['now']['priceYoY']}% (가격 기준 {s['priceSource']} · 참고지수 {s['refPriceYoY']}% · 평균가 {s['rawPriceYoY']}%) · 장기 {s.get('longBase')} · 12개월 통계전망 {s['forecast'].get('12')} · 공식 {official}")


if __name__ == "__main__":
    main()
