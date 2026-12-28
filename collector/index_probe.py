#!/usr/bin/env python3
"""지수 API 탐색 (KB·한국부동산원). 키 값은 출력하지 않음"""
import json, os, re, urllib.parse, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (seoul-permit-radar probe)"}
KEY = os.environ.get("REB_API_KEY", "")


def get(url, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def hide(s):
    return s.replace(KEY, "***").replace(urllib.parse.quote(KEY, safe=""), "***") if KEY else s


def kb(extra):
    q = {"월간주간구분코드": "01", "매물종별구분": "01", "매매전세코드": "01", **extra}
    try:
        d = json.loads(get("https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/priceIndex?" + urllib.parse.urlencode(q)))["dataBody"]
        data = d.get("data") or {}
        dates = data.get("날짜리스트") or []
        regs = data.get("데이터리스트") or []
        print(f"[KB {extra}] code {d.get('resultCode')} · {dates[:1]}~{dates[-1:]} ({len(dates)}) · 지역 {len(regs)} {[(r.get('지역코드'), r.get('지역명')) for r in regs[:30]]}")
        if regs:
            print("    keys", list(regs[0].keys()), "· dataList len", len(regs[0].get("dataList") or []), (regs[0].get("dataList") or [])[:3], (regs[0].get("dataList") or [])[-2:])
        if not regs:
            print("    ", json.dumps(d, ensure_ascii=False)[:300])
    except Exception as e:
        print(f"[KB {extra}] 실패 {e}")


for ex in ({"기간": "30"}, {"기간": "45"}, {"지역코드": "11", "기간": "30"}, {"지역코드": "11", "기간": "45"}, {"월간주간구분코드": "02", "지역코드": "11", "기간": "30"}):
    kb(ex)

if KEY:
    base = "https://www.reb.or.kr/r-one/openapi/"
    k = urllib.parse.quote(KEY, safe="")
    rows = []
    for p in (1, 2):
        d = json.loads(get(f"{base}SttsApiTbl.do?KEY={k}&Type=json&pIndex={p}&pSize=1000"))
        rows += next((b["row"] for b in d.get("SttsApiTbl", []) if "row" in b), [])
    for r in rows:
        nm = str(r.get("STATBL_NM"))
        if r.get("DTACYCLE_CD") in ("WK", "W") or "주간" in nm or "(주)" in nm:
            if "아파트" in nm and "가격지수" in nm:
                print("  주간표", r.get("STATBL_ID"), nm, r.get("DTACYCLE_CD"))
    cyc_set = sorted({str(r.get("DTACYCLE_CD")) for r in rows}); print("  주기 코드", cyc_set)
    d = json.loads(get(f"{base}SttsApiTblData.do?KEY={k}&Type=json&STATBL_ID=A_2024_00045&DTACYCLE_CD=MM&WRTTIME_IDTFR_ID=202611&pIndex=1&pSize=300"))
    rr = next((x["row"] for x in d.get("SttsApiTblData", []) if "row" in x), [])
    print("  서울 분류", [(x["CLS_ID"], x["CLS_FULLNM"]) for x in rr if str(x.get("CLS_FULLNM", "")).startswith("서울") or x.get("CLS_NM") in ("서울", "전국", "수도권")])
    for sid, cyc in ():
        u = f"{base}SttsApiTblData.do?KEY={k}&Type=json&STATBL_ID={sid}&DTACYCLE_CD={cyc}&pIndex=1&pSize=5"
        b = get(u); d = json.loads(b)
        blk = d.get("SttsApiTblData") or []
        print(f"[R-ONE 자료 {sid}] head", hide(json.dumps(next((x["head"] for x in blk if "head" in x), []), ensure_ascii=False))[:300])
        for r in next((x["row"] for x in blk if "row" in x), [])[:5]:
            print("    ", hide(json.dumps(r, ensure_ascii=False))[:400])
        for extra in ("&WRTTIME_IDTFR_ID=202611", "&CLS_ID=500002", "&START_WRTTIME=202601&END_WRTTIME=202611"):
            try:
                d = json.loads(get(u.replace("pSize=5", "pSize=40") + extra)); blk = d.get("SttsApiTblData") or []
                rr = next((x["row"] for x in blk if "row" in x), [])
                print(f"   [{extra}] head", hide(json.dumps(next((x["head"] for x in blk if "head" in x), []), ensure_ascii=False))[:160], "·", [(x.get("CLS_ID"), x.get("CLS_NM"), x.get("WRTTIME_IDTFR_ID"), x.get("DTA_VAL")) for x in rr[:40]])
            except Exception as e:
                print("   ", extra, "실패", hide(str(e)))
