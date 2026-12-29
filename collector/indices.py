#!/usr/bin/env python3
"""주택가격지수 수집: KB부동산(키 불필요) · 한국부동산원 R-ONE(REB_API_KEY)

서울과 25개 자치구 아파트
  - KB 월간 매매가격지수 (1986-01~), KB 월간 전세가격지수, KB 주간 매매가격지수 (최근 5년)
  - 한국부동산원 월간 매매가격지수 (2003-11~), 주간 매매가격지수(표가 있으면, 최근 5년)
를 data/indices.json 에 저장합니다. 한쪽이 실패하면 그쪽은 이전 값을 유지합니다.

  python3 collector/indices.py
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "indices.json")
UA = {"User-Agent": "Mozilla/5.0 (seoul-permit-radar indices)"}
KEY = os.environ.get("REB_API_KEY", "").strip()
GU = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구", "11230": "동대문구",
    "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구", "11530": "구로구", "11545": "금천구",
    "11560": "영등포구", "11590": "동작구", "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}
CODE_BY_NAME = {v: k for k, v in GU.items()}
WEEKS = 262   # 주간은 최근 약 5년만 저장


def hide(s):
    return s.replace(KEY, "***").replace(urllib.parse.quote(KEY, safe=""), "***") if KEY else s


def get_json(url, tries=4, timeout=60):
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(hide(f"{url.split('?')[0]}: {last}"))


def rnd(v, nd=3):
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


# ---------- KB ----------
def kb_series(weekly, jeonse, years):
    q = {"월간주간구분코드": "02" if weekly else "01", "매물종별구분": "01", "매매전세코드": "02" if jeonse else "01", "지역코드": "11", "기간": str(years)}
    d = get_json("https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/priceIndex?" + urllib.parse.urlencode(q))["dataBody"]
    if str(d.get("resultCode")) != "11000":
        raise RuntimeError(f"KB 결과코드 {d.get('resultCode')}")
    data = d["data"]
    dates = [str(x) for x in data["날짜리스트"]]
    areas = {}
    for r in data["데이터리스트"]:
        code = str(r.get("지역코드", ""))
        cd = "11000" if code == "1100000000" else code[:5] if code[:5] in GU else None
        if not cd:
            continue
        vals = [rnd(v) for v in (r.get("dataList") or [])[:len(dates)]]   # 뒤쪽 여분 값(증감률 등)은 버림
        areas[cd] = vals
    if "11000" not in areas or len(areas) < 20:
        raise RuntimeError(f"KB 지역 수 부족 {len(areas)}")
    if weekly and len(dates) > WEEKS:
        dates = dates[-WEEKS:]
        areas = {k: v[-WEEKS:] for k, v in areas.items()}
    return {"dates": dates, "areas": areas}


# ---------- 한국부동산원 R-ONE ----------
RONE = "https://www.reb.or.kr/r-one/openapi/"


def rone_rows(path, params):
    out, p = [], 1
    while True:
        q = {"KEY": KEY, "Type": "json", "pIndex": p, "pSize": 1000, **params}
        d = get_json(RONE + path + "?" + urllib.parse.urlencode(q))
        blk = d.get(path.replace(".do", "")) or []
        head = next((b["head"] for b in blk if "head" in b), None)
        rows = next((b["row"] for b in blk if "row" in b), [])
        if head is None:
            raise RuntimeError(hide(json.dumps(d, ensure_ascii=False)[:200]))
        total = next((h["list_total_count"] for h in head if "list_total_count" in h), 0)
        out += rows
        if len(out) >= total or not rows:
            return out
        p += 1


def rone_latest(stat_id, cyc):
    """표의 가장 최근 시점 (자료는 시점 오름차순이므로 마지막 쪽을 받음)"""
    d = get_json(RONE + "SttsApiTblData.do?" + urllib.parse.urlencode({"KEY": KEY, "Type": "json", "pIndex": 1, "pSize": 1, "STATBL_ID": stat_id, "DTACYCLE_CD": cyc}))
    blk = d.get("SttsApiTblData") or []
    head = next((b["head"] for b in blk if "head" in b), None)
    if head is None:
        raise RuntimeError(hide(json.dumps(d, ensure_ascii=False)[:200]))
    total = next((h["list_total_count"] for h in head if "list_total_count" in h), 0)
    d = get_json(RONE + "SttsApiTblData.do?" + urllib.parse.urlencode({"KEY": KEY, "Type": "json", "pIndex": max(1, -(-total // 1000)), "pSize": 1000, "STATBL_ID": stat_id, "DTACYCLE_CD": cyc}))
    rows = next((b["row"] for b in d.get("SttsApiTblData", []) if "row" in b), [])
    return max(str(r["WRTTIME_IDTFR_ID"]) for r in rows)


def rone_series(stat_id, cyc, latest_param, weekly=False):
    """서울·자치구 분류(CLS_ID)를 최신 시점 자료에서 찾고, 분류별 전체 기간을 받음"""
    snap = rone_rows("SttsApiTblData.do", {"STATBL_ID": stat_id, "DTACYCLE_CD": cyc, **latest_param})
    cls = {}
    itms = {r.get("ITM_ID") for r in snap}
    if len(itms) > 1:   # 항목이 여럿이면 '지수' 항목만
        snap = [r for r in snap if "지수" in str(r.get("ITM_NM"))] or snap
    itm = snap[0].get("ITM_ID") if snap else None
    for r in snap:
        full = str(r.get("CLS_FULLNM") or "")
        if full == "서울":
            cls["11000"] = r["CLS_ID"]
        elif full.startswith("서울>") and full.split(">")[-1] in CODE_BY_NAME:
            cls[CODE_BY_NAME[full.split(">")[-1]]] = r["CLS_ID"]
    if "11000" not in cls or len(cls) < 20:
        raise RuntimeError(f"R-ONE {stat_id} 서울 분류 부족 {len(cls)}")
    series, alld = {}, set()
    for cd, cid in cls.items():
        rows = rone_rows("SttsApiTblData.do", {"STATBL_ID": stat_id, "DTACYCLE_CD": cyc, "CLS_ID": cid})
        rows = [r for r in rows if itm is None or r.get("ITM_ID") == itm]
        s = {str(r["WRTTIME_IDTFR_ID"]): rnd(r.get("DTA_VAL")) for r in rows if r.get("WRTTIME_IDTFR_ID")}
        series[cd] = s
        alld |= set(s)
    dates = sorted(alld)
    if weekly and len(dates) > WEEKS:
        dates = dates[-WEEKS:]
    return {"dates": dates, "areas": {cd: [s.get(t) for t in dates] for cd, s in series.items()}}


def rone_find_tables():
    rows = rone_rows("SttsApiTbl.do", {})
    monthly = weekly = None
    for r in rows:
        nm = str(r.get("STATBL_NM") or "")
        cyc = str(r.get("DTACYCLE_CD") or "")
        if "아파트" not in nm or "매매가격지수" not in nm or re.search("계절|규모|연령|실거래", nm):
            continue
        if "MM" in cyc.split(",") and not monthly:
            monthly = (r["STATBL_ID"], nm)
        if "WK" in cyc.split(",") and not weekly:
            weekly = (r["STATBL_ID"], nm)
    # 부동산원 주간 조사는 아파트만 대상이라 표 이름에 '아파트'가 없음: "(주) 매매가격지수"
    weekly = weekly or next(((r["STATBL_ID"], r["STATBL_NM"]) for r in rows if "WK" in str(r.get("DTACYCLE_CD")) and str(r.get("STATBL_NM")).strip() == "(주) 매매가격지수"), None)
    wk_names = [(r["STATBL_ID"], r["STATBL_NM"]) for r in rows if "WK" in str(r.get("DTACYCLE_CD")) and "매매" in str(r.get("STATBL_NM"))]
    print(f"  R-ONE 표: 월간 {monthly} · 주간 {weekly} · 주간 매매 관련 {wk_names[:8]}", flush=True)
    return monthly, weekly


def main():
    now = datetime.now(KST)
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    res = {"v": 1, "updatedAt": now.isoformat(timespec="minutes"), "kb": old.get("kb", {}), "reb": old.get("reb", {}), "errors": []}
    print(f"[지수] {now:%Y-%m-%d %H:%M} KST", flush=True)

    for key, weekly, jeonse, years in (("saleMonthly", False, False, 45), ("jeonseMonthly", False, True, 45), ("saleWeekly", True, False, 6)):
        try:
            s = kb_series(weekly, jeonse, years)
            res["kb"][key] = s
            print(f"  KB {key}: {s['dates'][0]}~{s['dates'][-1]} ({len(s['dates'])}) · 지역 {len(s['areas'])} · 서울 최근 {s['areas']['11000'][-3:]}", flush=True)
        except Exception as e:
            res["errors"].append(f"KB {key}: {e}")
            print(f"  ! KB {key}: {e}", flush=True)
    res["kb"]["source"] = "KB부동산 주택가격동향조사 (아파트, data-api.kbland.kr)"

    if KEY:
        try:
            monthly, weekly = rone_find_tables()
            todo = [(key, tb, cyc, wk) for key, tb, cyc, wk in (("saleMonthly", monthly, "MM", False), ("saleWeekly", weekly, "WK", True)) if tb]
            for rnd_ in (1, 2):   # 부동산원 서버가 잠깐 연결을 끊는 일이 있어, 실패한 표는 1분 뒤 한 번 더
                if rnd_ == 2:
                    if not todo:
                        break
                    print(f"  … 부동산원 {[t[0] for t in todo]} 60초 뒤 다시 시도", flush=True)
                    time.sleep(60)
                failed = []
                for key, tb, cyc, wk in todo:
                    try:
                        last = rone_latest(tb[0], cyc)
                        s = rone_series(tb[0], cyc, {"WRTTIME_IDTFR_ID": last}, weekly=wk)
                        s["table"] = tb[1]
                        res["reb"][key] = s
                        print(f"  부동산원 {key}: {s['dates'][0]}~{s['dates'][-1]} ({len(s['dates'])}) · 지역 {len(s['areas'])} · 서울 최근 {s['areas']['11000'][-3:]}", flush=True)
                    except Exception as e:
                        failed.append((key, tb, cyc, wk))
                        print(f"  ! 부동산원 {key}: {hide(str(e))}", flush=True)
                        if rnd_ == 2:
                            res["errors"].append(f"부동산원 {key}: {hide(str(e))}")
                todo = failed
        except Exception as e:
            res["errors"].append(f"부동산원: {hide(str(e))}")
            print(f"  ! 부동산원: {hide(str(e))}", flush=True)
    else:
        res["errors"].append("부동산원: REB_API_KEY 없음")
    res["reb"]["source"] = "한국부동산원 전국주택가격동향조사 (R-ONE Open API)"

    if not res["kb"].get("saleMonthly") and not res["reb"].get("saleMonthly"):
        print("[실패] 지수를 하나도 받지 못함", flush=True)
        sys.exit(1)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print(f"[완료] {os.path.getsize(OUT) / 1024:.0f}KB · 오류 {len(res['errors'])}", flush=True)


if __name__ == "__main__":
    main()
