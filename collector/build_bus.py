#!/usr/bin/env python3
"""서울 버스 정류장 위치 (서울특별시_정류소정보조회 서비스, 공공데이터포털 키)

서울을 2.5km 간격 격자로 나눠 각 점에서 반경 2km(이 API의 최대) 안 정류장을 받아 합칩니다.
  data/bus.json : {"v":1,"updatedAt","count","rows":[[정류장번호(arsId), 이름, 위도, 경도], ...]}
앱은 상세 창 지도에서 근처 500m 정류장만 그립니다. 정류장 위치는 잘 안 바뀌어서 한 달에 한 번이면 충분합니다.
이 API는 http 로만 응답합니다(https 는 응답 없음) — 그래서 사이트가 직접 부르지 않고 여기서 받아 둡니다.

  DATA_GO_KR_KEY=... python3 collector/build_bus.py
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "bus.json")
URL = "http://ws.bus.go.kr/api/rest/stationinfo/getStationByPos"
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
LAT0, LAT1, LNG0, LNG1 = 37.41, 37.72, 126.76, 127.19     # 서울 경계 상자 (경계 밖 1~2km 경기 정류장도 조금 들어옴)
STEP_M, RADIUS = 2500, 2000                                # 반경 2km 원이 한 변 2.83km 사각형을 덮으므로 2.5km 간격이면 빈틈 없음


def log(*a):
    print(*a, flush=True)


def hide(s):
    return s.replace(KEY, "***").replace(urllib.parse.quote(KEY, safe=""), "***") if KEY else s


def query(lng, lat, tries=4):
    url = f"{URL}?serviceKey={urllib.parse.quote(KEY, safe='')}&tmX={lng:.6f}&tmY={lat:.6f}&radius={RADIUS}&resultType=json"
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (seoul-permit-radar bus)"}), timeout=40) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
            h = d.get("msgHeader") or {}
            cd = str(h.get("headerCd"))
            if cd == "0":
                items = (d.get("msgBody") or {}).get("itemList") or []
                return [items] if isinstance(items, dict) else items
            if cd == "4":          # 결과 없음 (한강·산)
                return []
            last = f"결과코드 {cd} {h.get('headerMsg')}"
            if cd in ("1", "2", "6", "7", "8", "22"):   # 키·권한·한도 문제는 다시 해도 같음
                break
        except Exception as e:
            last = hide(str(e))
        time.sleep(3 * (i + 1))
    raise RuntimeError(last)


def main():
    if not KEY:
        log("[버스] DATA_GO_KR_KEY 없음"); sys.exit(1)
    now = datetime.now(KST)
    dlat = STEP_M / 111320.0
    dlng = STEP_M / (111320.0 * math.cos(math.radians((LAT0 + LAT1) / 2)))
    pts = [(LNG0 + j * dlng, LAT0 + i * dlat) for i in range(int((LAT1 - LAT0) / dlat) + 2) for j in range(int((LNG1 - LNG0) / dlng) + 2)]
    log(f"[버스] {now:%Y-%m-%d %H:%M} KST · 격자 {len(pts)}점 · 반경 {RADIUS}m")
    seen, rows, fails, calls = set(), [], [], 0
    for n, (lng, lat) in enumerate(pts, 1):
        try:
            items = query(lng, lat); calls += 1
        except Exception as e:
            fails.append(str(e)); log(f"  ! {lat:.4f},{lng:.4f}: {e}")
            if len(fails) >= 5 and len(fails) > n // 3:
                break
            continue
        for it in items:
            sid, ars = str(it.get("stationId") or ""), str(it.get("arsId") or "").strip()
            if not sid or sid in seen or ars in ("", "0"):      # arsId 0 은 가상 정류장(실제 승하차 없음)
                continue
            try:
                y, x = float(it.get("gpsY")), float(it.get("gpsX"))
            except (TypeError, ValueError):
                continue
            if not (LAT0 - 0.02 <= y <= LAT1 + 0.02 and LNG0 - 0.02 <= x <= LNG1 + 0.02):
                continue
            seen.add(sid)
            rows.append([ars, str(it.get("stationNm") or "").strip(), round(y, 5), round(x, 5)])
        if n % 50 == 0:
            log(f"  … {n}/{len(pts)} · 정류장 {len(rows):,}")
    log(f"[버스] 호출 {calls} · 실패 {len(fails)} · 정류장 {len(rows):,}곳")
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else None
    if fails and len(fails) > len(pts) * 0.05 or len(rows) < 5000:
        log(f"[버스] 실패가 많거나 정류장이 너무 적음 → {'기존 파일 유지' if old else '저장 안 함'}")
        sys.exit(1 if not old else 0)
    rows.sort(key=lambda r: (r[0], r[1]))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"v": 1, "source": "서울특별시_정류소정보조회 서비스 (공공데이터포털)", "updatedAt": now.isoformat(timespec="minutes"),
                   "count": len(rows), "rows": rows}, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    log(f"[완료] {os.path.getsize(OUT) // 1024}KB")


if __name__ == "__main__":
    main()
