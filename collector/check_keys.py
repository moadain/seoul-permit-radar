#!/usr/bin/env python3
"""API 키·외부 자료 연결 점검 (GitHub Actions 에서 실행, 키 값은 출력하지 않음)"""
import json, os, re, sys, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

UA = {"User-Agent": "Mozilla/5.0 (seoul-permit-radar check)"}


def get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def hide(s):
    for k in ("REB_API_KEY", "DATA_GO_KR_KEY", "DATA_GO_KR_RH_KEY"):
        v = os.environ.get(k)
        if v:
            s = s.replace(v, "***").replace(urllib.parse.quote(v, safe=""), "***")
    return s


def molit(name, svc, key, op=None, ym="202611"):
    url = (f"https://apis.data.go.kr/1613000/{svc}/{op or 'get' + svc}?serviceKey={urllib.parse.quote(key, safe='')}"
           f"&LAWD_CD=11680&DEAL_YMD={ym}&pageNo=1&numOfRows=3")
    try:
        st, body = get(url)
    except Exception as e:
        print(f"[{name}] 요청 실패: {hide(str(e))}"); return False
    try:
        root = ET.fromstring(body)
    except Exception:
        print(f"[{name}] XML 아님 (HTTP {st}): {hide(body[:300])}"); return False
    code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
    msg = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg")
    items = root.findall(".//item")
    print(f"[{name}] HTTP {st} · 결과코드 {code} {msg} · 전체 {root.findtext('.//totalCount')}건 (강남구 {ym})")
    if items:
        print(f"   필드: {[c.tag for c in items[0]]}")
        for it in items[:3]:
            d = {c.tag: (c.text or '').strip() for c in it}
            print("   예시:", {k: d.get(k) for k in ("aptNm", "mhouseNm", "umdNm", "jibun", "dealAmount", "deposit", "monthlyRent", "excluUseAr", "floor", "dealYear", "dealMonth", "dealDay", "cdealType", "dealingGbn", "contractType", "contractTerm", "useRRRight", "preDeposit", "preMonthlyRent")})
    return code in ("00", "000") and bool(items)


def reb(key):
    ok = False
    try:
        st, body = get(f"https://www.reb.or.kr/r-one/openapi/SttsApiTbl.do?KEY={urllib.parse.quote(key, safe='')}&Type=json&pIndex=1&pSize=1000")
        d = json.loads(body)
        blocks = d.get("SttsApiTbl") or []
        head = next((b["head"] for b in blocks if "head" in b), [])
        rows = next((b["row"] for b in blocks if "row" in b), [])
        print(f"[R-ONE 통계표 목록] HTTP {st} · {hide(json.dumps(head, ensure_ascii=False))[:300]} · {len(rows)}개")
        hit = [r for r in rows if "아파트" in str(r.get("STATBL_NM")) and re.search("매매가격지수|실거래가격지수", str(r.get("STATBL_NM")))]
        for r in hit[:40]:
            print("   ", {k: r.get(k) for k in ("STATBL_ID", "STATBL_NM", "DTACYCLE_CD", "DTACYCLE_NM", "LOAD_PERIOD", "STATBL_CMMT")})
        if not rows:
            print("   응답 앞부분:", hide(body[:400]))
        ok = bool(rows)
    except Exception as e:
        print(f"[R-ONE] 실패: {hide(str(e))}")
    return ok


def kb():
    ok = True
    for nm, q in (("KB 월간 아파트 매매가격지수", {"월간주간구분코드": "01", "매물종별구분": "01", "매매전세코드": "01"}),
                  ("KB 주간 아파트 매매가격지수", {"월간주간구분코드": "02", "매물종별구분": "01", "매매전세코드": "01"})):
        try:
            st, body = get("https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/priceIndex?" + urllib.parse.urlencode(q))
            d = json.loads(body)["dataBody"]
            data = d["data"]
            dates = data.get("날짜리스트", [])
            regs = data.get("데이터리스트", [])
            seoul = [r["지역명"] for r in regs if str(r.get("지역코드", "")).startswith("11")]
            print(f"[{nm}] HTTP {st} · 결과코드 {d.get('resultCode')} · 기간 {dates[:1]}~{dates[-1:]} ({len(dates)}개) · 지역 {len(regs)}곳 · 서울 {len(seoul)}곳 {seoul[:6]}")
            if regs:
                print("   예시:", regs[0].get("지역명"), regs[0].get("dataList", [])[-3:])
        except Exception as e:
            ok = False
            print(f"[{nm}] 실패: {e}")
    return ok


def bld(key):
    """건축물대장(건축HUB): 허가 필지가 어느 단지 소속인지 확인용"""
    ok = False
    tests = [("getBrTitleInfo", "11350", "10500", "0692", "0000", "상계동 692 표제부"),
             ("getBrTitleInfo", "11380", "10600", "0088", "0000", "대조동 88 표제부"),
             ("getBrAtchJibunInfo", "11350", "10500", "0691", "0000", "상계동 691(상계주공7) 부속지번"),
             ("getBrAtchJibunInfo", "11650", "10700", "0001", "0001", "반포동 1-1(래미안원베일리) 부속지번"),
             ("getBrRecapTitleInfo", "11350", "10500", "0692", "0000", "상계동 692 총괄표제부")]
    for op, sg, bj, bun, ji, nm in tests:
        url = (f"https://apis.data.go.kr/1613000/BldRgstHubService/{op}?serviceKey={urllib.parse.quote(key, safe='')}"
               f"&sigunguCd={sg}&bjdongCd={bj}&platGbCd=0&bun={bun}&ji={ji}&numOfRows=100&pageNo=1&_type=json")
        try:
            st, body = get(url)
            d = json.loads(body)
            hdr = d.get("response", {}).get("header", {})
            bd = d.get("response", {}).get("body", {})
            items = (bd.get("items") or {}).get("item") or []
            if isinstance(items, dict):
                items = [items]
            print(f"[건축물대장 {nm}] HTTP {st} · {hdr.get('resultCode')} {hdr.get('resultMsg')} · {bd.get('totalCount')}건")
            for it in items[:12]:
                print("   ", {k: it.get(k) for k in ("platPlc", "bldNm", "dongNm", "mainPurpsCdNm", "hhldCnt", "atchBun", "atchJi", "atchPlatGbCd", "regstrKindCdNm", "useAprDay") if it.get(k) not in (None, "", " ")})
            ok = ok or hdr.get("resultCode") == "00"
        except Exception as e:
            print(f"[건축물대장 {nm}] 실패: {hide(str(e))[:200]}")
    return ok


res = {}
dk = os.environ.get("DATA_GO_KR_KEY", "").strip()
if "trade" in sys.argv:   # 매매 실거래 달별 응답 시간 점검: check_keys.py trade 202301 202611 ...
    import time as _t
    for ym in [a for a in sys.argv if a.isdigit()]:
        for nm, svc in (("아파트 매매 상세", "RTMSDataSvcAptTradeDev"), ("연립다세대 매매", "RTMSDataSvcRHTrade2"), ("아파트 매매(상세 아님)", "RTMSDataSvcAptTrade")):
            t0 = _t.time(); ok = molit(f"{nm} {ym}", svc, dk, None, ym); print(f"   → {_t.time() - t0:.1f}초 {'성공' if ok else '실패'}")
    sys.exit(0)
if "rent" in sys.argv:   # 전월세 주소만 빠르게 점검
    for nm, svc, op in (("아파트 전월세", "RTMSDataSvcAptRent", None), ("아파트 전월세(2)", "RTMSDataSvcAptRent2", None),
                        ("연립다세대 전월세", "RTMSDataSvcRHRent", None), ("연립다세대 전월세(2)", "RTMSDataSvcRHRent2", None),
                        ("연립다세대 전월세(2·옛 이름)", "RTMSDataSvcRHRent2", "getRTMSDataSvcRHRent")):
        molit(nm, svc, dk, op)
    sys.exit(0)
if "bus" in sys.argv:   # 서울특별시_정류소정보조회 서비스 점검: 좌표 반경 검색·이름 검색, http/https, 반경별 개수
    import time as _t
    q = urllib.parse.quote(dk, safe="")
    tests = [("좌표 500m 장안동", "getStationByPos", "tmX=127.0670&tmY=37.5700&radius=500"),
             ("좌표 1500m 장안동", "getStationByPos", "tmX=127.0670&tmY=37.5700&radius=1500"),
             ("좌표 3000m 잠실", "getStationByPos", "tmX=127.1000&tmY=37.5133&radius=3000"),
             ("이름 '장안'", "getStationByName", "stSrch=" + urllib.parse.quote("장안"))]
    for scheme in ("http", "https"):
        for nm, op, qs in tests:
            url = f"{scheme}://ws.bus.go.kr/api/rest/stationinfo/{op}?serviceKey={q}&{qs}&resultType=json"
            t0 = _t.time()
            try:
                st, body = get(url, 30)
            except Exception as e:
                print(f"[{scheme} {nm}] 요청 실패: {hide(str(e))[:200]}"); continue
            try:
                d = json.loads(body)
            except Exception:
                print(f"[{scheme} {nm}] HTTP {st} · JSON 아님: {hide(body[:300])}"); continue
            h = d.get("msgHeader", {}); items = (d.get("msgBody") or {}).get("itemList") or []
            if isinstance(items, dict): items = [items]
            print(f"[{scheme} {nm}] HTTP {st} · {_t.time() - t0:.1f}초 · 결과코드 {h.get('headerCd')} {h.get('headerMsg')} · {len(items)}곳")
            if items:
                print("   항목:", sorted(items[0].keys()))
                for it in items[:3]:
                    print("   예:", {k: it.get(k) for k in ("stationId", "arsId", "stationNm", "stNm", "gpsX", "gpsY", "tmX", "tmY", "posX", "posY", "dist", "stationTp")})
                xs = [float(it.get("gpsX") or it.get("tmX") or 0) for it in items]; ys = [float(it.get("gpsY") or it.get("tmY") or 0) for it in items]
                print(f"   좌표 범위 x {min(xs):.4f}~{max(xs):.4f} · y {min(ys):.4f}~{max(ys):.4f}")
    sys.exit(0)
rk = os.environ.get("DATA_GO_KR_RH_KEY", "").strip() or dk
print("== 공공데이터포털 ==" if dk else "== 공공데이터포털: DATA_GO_KR_KEY 비어 있음 ==")
if dk:
    res["아파트 매매 실거래 상세"] = molit("아파트 매매 실거래 상세", "RTMSDataSvcAptTradeDev", dk)
    res["연립다세대 매매 실거래"] = molit("연립다세대 매매 실거래", "RTMSDataSvcRHTrade2", rk)
    # 전월세: 포털 안내 주소가 이름과 다를 수 있어 몇 가지를 시험 (매매 연립다세대는 …RHTrade2만 허용됐음)
    for nm, svc, op in (("아파트 전월세", "RTMSDataSvcAptRent", None), ("아파트 전월세(2)", "RTMSDataSvcAptRent2", None),
                        ("연립다세대 전월세", "RTMSDataSvcRHRent", None), ("연립다세대 전월세(2)", "RTMSDataSvcRHRent2", None),
                        ("연립다세대 전월세(2·옛 이름)", "RTMSDataSvcRHRent2", "getRTMSDataSvcRHRent")):
        res[nm] = molit(nm, svc, dk, op)
    res["건축물대장"] = bld(dk)
k = os.environ.get("REB_API_KEY", "").strip()
print("== 한국부동산원 R-ONE ==" if k else "== R-ONE: REB_API_KEY 비어 있음 ==")
if k:
    res["한국부동산원 R-ONE"] = reb(k)
print("== KB (키 없음) ==")
res["KB 가격지수"] = kb()
print("\n결과:", json.dumps(res, ensure_ascii=False))
