#!/usr/bin/env python3
"""집중 분석 지역의 장기 아파트 실거래 (서울부동산정보광장, 2006년~)

자치구 하나의 아파트 매매 실거래를 분기별로 받아
  data/focus/{시군구}-raw.json : 거래 원자료 (다음 실행 때 최근 2분기만 다시 받음)
  data/focus/{시군구}.json     : 앱이 읽는 요약 (동별 월 거래 수·평당 중위가·단지 고정 가격지수, 단지별 표)
를 만듭니다.

  python3 collector/focus.py 11230            # 동대문구 (이미 받은 분기는 건너뜀)
  python3 collector/focus.py 11230 --full     # 처음부터 다시
  python3 collector/focus.py                  # data/focus 에 이미 있는 구 모두 갱신 (없으면 동대문구)

표준 라이브러리만 씁니다.
"""
import glob, html, json, math, os, re, sys, time, urllib.parse, urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

BASE = "https://land.seoul.go.kr/land"
KST = timezone(timedelta(hours=9))
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "focus")
FROM_YEAR = 2006
DEFAULT = ["11230"]
GU = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구", "11230": "동대문구",
    "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구", "11530": "구로구", "11545": "금천구",
    "11560": "영등포구", "11590": "동작구", "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}


def post(path, data, tries=4, timeout=300):
    body = urllib.parse.urlencode(data).encode()
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(BASE + path, data=body, headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "User-Agent": "Mozilla/5.0 (seoul-permit-radar focus)", "Referer": BASE + "/rtms/rtmsApartment.do"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"{path} {data.get('sggCd')} {data.get('startDate', '')}: {last}")


TR = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
LAND = re.compile(r"landCd='(\d{19})'")


def quarter_rows(sgg, y, q, dongs):
    """분기(3개월)를 한 번에. 응답이 너무 커서 끊기면 달마다 나눠 받음"""
    m0 = (q - 1) * 3 + 1
    try:
        return range_rows(sgg, y, m0, 3, dongs, tries=2)
    except RuntimeError:
        out, bad = [], 0
        for k in range(3):
            o, b = range_rows(sgg, y, m0 + k, 1, dongs)
            out += o; bad += b
        return out, bad


def range_rows(sgg, y, m0, span, dongs, tries=4):
    """y년 m0월부터 span개월(같은 분기 안). 표의 세 칸 묶음은 그 분기의 각 달"""
    mend = m0 + span - 1
    qs0 = (m0 - 1) // 3 * 3 + 1
    last_day = (datetime(y + (mend == 12), mend % 12 + 1, 1) - timedelta(days=1)).day
    res = post("/rtms/getRtmsPriceList.do", {
        "sggCd": sgg, "rightGbnGrp": "RTMS", "bjdong10Cd": "", "selectGubun": "1", "rnCd": "",
        "startDate": f"{y}{m0:02d}01", "endDate": f"{y}{mend:02d}{last_day:02d}", "bldgNm": "", "bldgGbn": "AP"}, tries=tries)
    h = "".join(x.get("HTML", "") for x in (res.get("result") or []))
    out, bad, prev = [], 0, None
    for tr in TR.findall(h):
        lm = LAND.search(tr)
        cells = [html.unescape(re.sub("<[^>]+>", " ", c)).replace("\xa0", " ").strip() for c in TD.findall(tr)]
        if len(cells) < 12:
            continue
        if lm:
            nm = re.match(r"(.*?)\s*\[(\d{4})?\]\s*$", cells[0])
            name, built = (nm.group(1).strip(), nm.group(2) or "") if nm else (cells[0], "")
            prev = (lm.group(1), name, built)
        elif not prev or cells[0] or cells[1]:
            continue
        pnu, name, built = prev            # 이름 칸이 비어 있으면 위 단지의 다른 평형
        dong = dongs.get(pnu[5:10], "")
        try:
            area = float(cells[2])
        except ValueError:
            continue
        for g in range(3):                 # 세 칸 묶음 = 그 분기의 1·2·3번째 달
            mm = qs0 + g
            if not (m0 <= mm <= mend):
                continue
            days, prices = re.sub(r"\D", "", cells[3 + g * 3]), cells[4 + g * 3]
            if not days:
                continue
            ds = [days[i:i + 2] for i in range(0, len(days), 2)]
            ps = [p.replace(",", "") for p in prices.split()]
            if len(ds) != len(ps) or not all(p.isdigit() for p in ps):
                bad += 1
                continue
            for d, p in zip(ds, ps):
                out.append([f"{y}{mm:02d}{d}", dong, pnu[10:], name, built, area, int(p)])
    return out, bad


def jibun_of(code9):
    gb, bun, ji = code9[0], int(code9[1:5]), int(code9[5:9])
    return ("산" if gb == "2" else "") + (f"{bun}-{ji}" if ji else f"{bun}")


# ---------- 요약 ----------
def months_list(a, b):
    y, m, out = int(a[:4]), int(a[4:]), []
    while f"{y}{m:02d}" <= b:
        out.append(f"{y}{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    return None if not n else xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def fe_index(rows, ms):
    """단지·평형 고정효과 + 월 효과 (로그 ㎡당 가격). 거래된 단지 구성이 바뀌어도 흔들리지 않는 가격 흐름"""
    pos = {m: i for i, m in enumerate(ms)}
    obs = []
    for r in rows:
        i = pos.get(r[0][:6])
        if i is not None and r[5] > 0:
            obs.append((i, f"{r[2]}|{r[4]}|{round(r[5])}", math.log(r[6] / r[5])))   # 재건축 전후는 다른 단지로
    if len(obs) < 50:
        return None
    t = [0.0] * len(ms)
    c = defaultdict(float)
    for _ in range(25):
        s, n = defaultdict(float), defaultdict(int)
        for i, k, y in obs:
            s[k] += y - t[i]; n[k] += 1
        c = {k: s[k] / n[k] for k in s}
        s2, n2 = [0.0] * len(ms), [0] * len(ms)
        for i, k, y in obs:
            s2[i] += y - c[k]; n2[i] += 1
        t = [s2[i] / n2[i] if n2[i] else None for i in range(len(ms))]
        # 결측 월은 앞 값으로 (다음 반복의 단지 효과 계산용)
        last = 0.0
        for i in range(len(t)):
            if t[i] is None:
                t[i] = last
            last = t[i]
    cnt = [0] * len(ms)
    for i, _, _ in obs:
        cnt[i] += 1
    # 3개월 가중 이동평균, 3개월 거래가 6건 미만이면 비움
    sm = []
    for i in range(len(ms)):
        w = [(t[j], cnt[j]) for j in range(max(0, i - 2), i + 1) if cnt[j]]
        tot = sum(n for _, n in w)
        sm.append(sum(v * n for v, n in w) / tot if tot >= 6 else None)
    base = next((v for v in sm if v is not None), None)
    return [None if v is None else round(100 * math.exp(v - base), 2) for v in sm]


def summarize(sgg, rows, now):
    cur = now.strftime("%Y%m")
    ms = months_list(f"{FROM_YEAR}01", cur)
    by_dong = defaultdict(list)
    for r in rows:
        by_dong[r[1]].append(r)
    by_dong["전체"] = rows
    dongs = {}
    for d, rs in by_dong.items():
        if not d:
            continue
        cnt = defaultdict(int)
        ppy = defaultdict(list)
        for r in rs:
            cnt[r[0][:6]] += 1
            ppy[r[0][:6]].append(r[6] / r[5] * 3.3058)
        med = []
        for i, m in enumerate(ms):
            w = [v for j in range(max(0, i - 2), i + 1) for v in ppy.get(ms[j], [])]
            med.append(round(median(w)) if len(w) >= 5 else None)
        dongs[d] = {"n": [cnt.get(m, 0) for m in ms], "pyeong": med, "idx": fe_index(rs, ms), "total": len(rs)}
    # 단지별 (최근 3년 거래가 있는 곳)
    cut3 = f"{now.year - 3}{now.strftime('%m%d')}"
    cut1 = f"{now.year - 1}{now.strftime('%m%d')}"
    cut2 = f"{now.year - 2}{now.strftime('%m%d')}"
    cut92 = (now - timedelta(days=92)).strftime("%Y%m%d")
    cx = defaultdict(list)
    for r in rows:
        cx[(r[1], r[2])].append(r)
    complexes = defaultdict(list)
    alt_names = {}
    for f, ni in (("apt.json", 3), ("bld.json", 3)):
        try:
            for r in json.load(open(os.path.join(DIR, "..", f), encoding="utf-8"))["rows"]:
                if r[0] == GU.get(sgg):
                    alt_names.setdefault((r[1], r[2]), r[ni])
        except (OSError, ValueError, KeyError, IndexError):
            pass
    for (dong, jb), rs in cx.items():
        rec = [r for r in rs if r[0] >= cut3]
        if len(rec) < 3 or not dong:
            continue
        bands = defaultdict(int)
        for r in rec:
            bands[round(r[5])] += 1
        band = max(bands, key=lambda b: (bands[b], -abs(b - 84)))
        inb = sorted([r for r in rs if abs(r[5] - band) <= 2], key=lambda r: r[0])
        last = inb[-1]
        y1 = [r[6] for r in inb if r[0] >= cut1]
        y0 = [r[6] for r in inb if cut2 <= r[0] < cut1]
        yearly = defaultdict(list)
        for r in inb:
            yearly[r[0][:4]].append(r[6])
        peak_y = max(yearly, key=lambda y: median(yearly[y])) if yearly else ""
        names = defaultdict(int)
        for r in rs:
            if r[3]:
                names[r[3]] += 1
        if not names:                       # 실거래 자료에 단지명이 비어 있으면 단지명 DB·건축물대장에서
            nm = alt_names.get((dong, jibun_of(jb)))
            names[nm or f"{jibun_of(jb)} (단지명 미표기)"] = 1
        complexes[dong].append({
            "name": max(names, key=names.get), "jibun": jibun_of(jb), "built": max((r[4] for r in rs), default=""),
            "band": band, "last": [last[0], last[5], last[6]], "med12": median(y1), "n12": len(y1), "medPrev12": median(y0),
            "n3y": len(rec), "peak": [peak_y, median(yearly[peak_y])] if peak_y else None,
            "maxPrev": (lambda xs: [xs[-1][0], xs[-1][6]] if xs else None)(sorted([r for r in inb if r[0] < cut92], key=lambda r: r[6])),
            "years": {y: [round(median(v)), len(v)] for y, v in sorted(yearly.items())}})
    for d in complexes:
        complexes[d].sort(key=lambda x: -x["n3y"])
        complexes[d] = complexes[d][:40]
    return {"v": 1, "sgg": sgg, "gu": GU.get(sgg, sgg), "source": "서울부동산정보광장 아파트 실거래가 (land.seoul.go.kr)",
            "updatedAt": now.isoformat(timespec="minutes"), "months": ms, "partial": [ms[-1]], "provisional": [ms[-2]],
            "dongs": dongs, "complexes": complexes}


def run(sgg, full, now):
    raw_path = os.path.join(DIR, f"{sgg}-raw.json")
    old = {} if full or not os.path.exists(raw_path) else json.load(open(raw_path, encoding="utf-8"))
    qs = old.get("quarters", {})
    dongs = {x["bjdongCd"]: x["bjdongNm"].strip() for x in post("/common/getBjdongList.do", {"sggCd": sgg})["result"] if x.get("bjdongCd")}
    cy, cq = now.year, (now.month - 1) // 3 + 1
    todo = []
    for y in range(FROM_YEAR, cy + 1):
        for q in range(1, 5):
            if (y, q) > (cy, cq):
                continue
            key = f"{y}Q{q}"
            recent = (cy * 4 + cq) - (y * 4 + q) <= 1      # 이번·지난 분기는 늘 다시 받음 (신고 지연)
            if key not in qs or recent:
                todo.append((y, q, key))
    print(f"[집중] {GU.get(sgg, sgg)} · 받을 분기 {len(todo)}개", flush=True)
    t0 = time.time()
    for y, q, key in todo:
        try:
            rows, bad = quarter_rows(sgg, y, q, dongs)
            qs[key] = rows
            print(f"  {key}: {len(rows):,}건{f' (해석 못 한 칸 {bad})' if bad else ''} · {time.time() - t0:.0f}초", flush=True)
        except Exception as e:
            print(f"  ! {key}: {e}", flush=True)
        if time.time() - t0 > 45 * 60:
            print("  (시간 한도 — 남은 분기는 다음 실행 때)", flush=True)
            break
    raw = {"v": 1, "sgg": sgg, "updatedAt": now.isoformat(timespec="minutes"),
           "fields": ["ymd", "dong", "pnu9", "name", "built", "area", "price"], "quarters": dict(sorted(qs.items()))}
    with open(raw_path, "w", encoding="utf-8") as f:
        f.write('{"v":1,"sgg":"%s","updatedAt":"%s","fields":%s,"quarters":{\n' % (sgg, raw["updatedAt"], json.dumps(raw["fields"])))
        f.write(",\n".join(f'"{k}":' + json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in raw["quarters"].items()))
        f.write("\n}}\n")
    rows = [r for v in raw["quarters"].values() for r in v]
    summ = summarize(sgg, rows, now)
    with open(os.path.join(DIR, f"{sgg}.json"), "w", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, separators=(",", ":"))
    print(f"[완료] {GU.get(sgg, sgg)} 거래 {len(rows):,}건 · 동 {len(summ['dongs']) - 1}곳 · 요약 {os.path.getsize(os.path.join(DIR, f'{sgg}.json')) / 1024:.0f}KB", flush=True)


def main():
    os.makedirs(DIR, exist_ok=True)
    now = datetime.now(KST)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    env = [x.strip() for x in os.environ.get("FOCUS_GU", "").replace(",", " ").split() if x.strip()]
    have = [os.path.basename(p)[:5] for p in glob.glob(os.path.join(DIR, "*-raw.json"))]
    targets = []
    for x in args + env + have + ([] if (args or env or have) else DEFAULT):
        cd = x if x in GU else next((k for k, v in GU.items() if v == x), None)
        if cd and cd not in targets:
            targets.append(cd)
    for sgg in targets:
        if "--summary-only" in sys.argv:     # 다시 받지 않고 요약만 (개발용)
            raw = json.load(open(os.path.join(DIR, f"{sgg}-raw.json"), encoding="utf-8"))
            summ = summarize(sgg, [r for v in raw["quarters"].values() for r in v], now)
            with open(os.path.join(DIR, f"{sgg}.json"), "w", encoding="utf-8") as f:
                json.dump(summ, f, ensure_ascii=False, separators=(",", ":"))
            continue
        run(sgg, "--full" in sys.argv, now)
    meta = {os.path.basename(p)[:5]: GU.get(os.path.basename(p)[:5]) for p in sorted(glob.glob(os.path.join(DIR, "?????.json")))}
    with open(os.path.join(DIR, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({"updatedAt": now.isoformat(timespec="minutes"), "gus": meta}, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
