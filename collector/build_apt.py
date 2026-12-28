#!/usr/bin/env python3
"""단지명 DB 생성기

서울부동산정보광장 '아파트 실거래가'(land.seoul.go.kr/land/rtms) 자료에서 필지번호(PNU)와 단지명을 뽑아
data/apt.json 에 '자치구·법정동·지번 → 단지명' 표로 저장합니다. 앱은 이 표로 허가 건에 단지명을 붙입니다.

  python3 collector/build_apt.py             # 작년 1월부터 다시 조회해 기존 표에 추가 (매주 실행)
  python3 collector/build_apt.py --full      # FROM_YEAR(2016)부터 전부 조회 (처음 한 번)

한 필지에 단지가 여럿이면(예: 개포주공6·7단지) 이름을 ' / '로 이어 붙입니다. 표준 라이브러리만 사용합니다.
"""
import html, json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

BASE = "https://land.seoul.go.kr/land"
KST = timezone(timedelta(hours=9))
FROM_YEAR = int(os.environ.get("APT_FROM_YEAR", "2016"))
WORKERS = 2
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "apt.json")
GU = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구", "11230": "동대문구",
    "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구", "11530": "구로구", "11545": "금천구",
    "11560": "영등포구", "11590": "동작구", "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}
ROW_RE = re.compile(r"id='bldgnmTD\d+'[^>]*landCd='(\d{19})'>\s*<a [^>]*>(.*?)<br>\s*\[(\d{4})?\]", re.S)


def post(path, data, tries=4, timeout=240):
    body = urllib.parse.urlencode(data).encode()
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(BASE + path, data=body, headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "User-Agent": "Mozilla/5.0 (seoul-permit-radar apt builder)",
                "Referer": BASE + "/rtms/rtmsApartment.do",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"{path} {data.get('sggCd')} {data.get('startDate', '')}: {last}")


def dong_names(sgg):
    res = post("/common/getBjdongList.do", {"sggCd": sgg})["result"]
    return {sgg + x["bjdongCd"]: x["bjdongNm"].strip() for x in res if x.get("bjdongCd")}


def trades(sgg, y0, today):
    """y0년 1월 1일부터 today(마지막 날)까지 한 번에 조회 (연도별로 나누면 서버 응답이 훨씬 느림)"""
    res = post("/rtms/getRtmsPriceList.do", {
        "sggCd": sgg, "rightGbnGrp": "RTMS", "bjdong10Cd": "", "selectGubun": "1", "rnCd": "",
        "startDate": f"{y0}0101", "endDate": today.strftime("%Y%m%d"), "bldgNm": "", "bldgGbn": "AP"}, timeout=600)
    h = "".join(x.get("HTML", "") for x in (res.get("result") or []))
    out = []
    for pnu, name, built in ROW_RE.findall(h):
        name = html.unescape(re.sub(r"<[^>]+>", "", name)).strip()
        if name:
            out.append((pnu, name, built or ""))
    return out


def pick_name(cands):
    """한 필지에 이름이 여럿이면: 재건축 전 옛 단지명(준공이 10년 이상 앞선 것)은 빼고, '(임대)' 등 변형은 본 이름이 있으면 뺌"""
    years = [b for b in cands.values() if b]
    latest = max(years) if years else ""
    # 같은 필지를 나눠 쓰는 단지(준공 몇 년 차)는 모두 두고, 10년 이상 앞선 이름(재건축 전 단지)만 뺌
    keep = sorted(n for n, b in cands.items() if not latest or not b or int(b) >= int(latest) - 9)
    base = [n for n in keep if not re.search(r"\((임대|임대아파트|공공임대|국민임대)\)$", n)]
    return " / ".join(base or keep)


def jibun_of(pnu):
    bon, bu = int(pnu[11:15]), int(pnu[15:19])
    return ("산" if pnu[10] == "2" else "") + (f"{bon}-{bu}" if bu else f"{bon}")


def main():
    now = datetime.now(KST)
    today = now.date()
    full = "--full" in sys.argv or not os.path.exists(OUT)
    y0 = FROM_YEAR if full else today.year - 1
    end = today
    if "--range" in sys.argv:       # 예: --range 2006 2015 → 그 기간만 더 조회해 기존 표에 합침
        i = sys.argv.index("--range"); y0, y1 = int(sys.argv[i + 1]), int(sys.argv[i + 2])
        end = min(today, today.replace(year=y1, month=12, day=31)); full = False
    print(f"[단지DB] {now:%Y-%m-%d %H:%M} KST · {y0}-01-01~{end} 실거래 조회 · {'전체' if full else '기존 표에 추가'}", flush=True)

    names = {}   # pnu -> {name: built}
    old_years = []
    if not full:
        old = json.load(open(OUT, encoding="utf-8"))
        old_years = old.get("years") or []
        for pnu, name, built in old.get("raw", []):
            names.setdefault(pnu, {})[name] = built
    dongs, errors = {}, []
    for sgg in GU:
        dongs.update(dong_names(sgg))

    jobs = list(GU)

    def run(sgg):
        try:
            t0 = time.time()
            r = trades(sgg, y0, end)
            print(f"  {GU[sgg]}: 단지 {len({p for p, _, _ in r})}곳 ({time.time() - t0:.0f}초)", flush=True)
            return r
        except Exception as e:
            errors.append(str(e))
            print("  ! " + str(e), flush=True)
            return []

    with ThreadPoolExecutor(WORKERS) as ex:
        for rows in ex.map(run, jobs):
            for pnu, name, built in rows:
                names.setdefault(pnu, {})[name] = built
    if len(errors) > len(jobs) // 2:
        print(f"[중단] 실패가 너무 많아 기존 표를 유지합니다 ({len(errors)}/{len(jobs)})")
        sys.exit(1)

    rows, raw, unknown = [], [], 0
    for pnu in sorted(names):
        gu = GU.get(pnu[:5]); dong = dongs.get(pnu[:10])
        if not gu or not dong:
            unknown += 1
            continue
        nm = pick_name(names[pnu])
        rows.append([gu, dong, jibun_of(pnu), nm])
        for n, b in sorted(names[pnu].items()):
            raw.append([pnu, n, b])
    first = y0 if full else min(y0, (old_years[0] if old_years else y0))
    data = {"v": 1, "source": "서울부동산정보광장 아파트 실거래가 (land.seoul.go.kr)", "updatedAt": now.isoformat(timespec="minutes"),
            "years": [first, today.year], "count": len(rows), "rows": rows, "raw": raw}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{"v":1,"source":' + json.dumps(data["source"], ensure_ascii=False) + ',"updatedAt":"' + data["updatedAt"] + '","years":' + json.dumps(data["years"]) +
                ',"count":' + str(len(rows)) + ',\n"rows":[\n' + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) +
                '\n],\n"raw":[\n' + ",\n".join(json.dumps(r, ensure_ascii=False) for r in raw) + "\n]}\n")
    os.replace(tmp, OUT)
    print(f"[완료] 필지 {len(rows):,}곳 · 법정동 확인 불가 {unknown}곳 · 실패 {len(errors)}건", flush=True)


if __name__ == "__main__":
    main()
