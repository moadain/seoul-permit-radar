#!/usr/bin/env python3
"""
국토교통부 실거래 자료 → data/trades/{시군구코드}.json  (허가 → 실제 거래가격 연결용)

  - 아파트 매매 실거래가 상세 (RTMSDataSvcAptTradeDev)
  - 연립다세대 매매 실거래가 (RTMSDataSvcRHTrade2) — 활용신청이 승인돼 있으면 함께 받음

2023-01부터 이번 달까지 보관합니다(가격 흐름 그래프용, 2026-12에 2025-10 → 2023-01로 확장). 매일 최근 3개월만 다시 받아
새 신고·계약 해제를 반영하고, 그 이전 달은 지난 파일 값을 그대로 씁니다.

  DATA_GO_KR_KEY=... python3 collector/build_trades.py          # 최근 3개월 갱신
  DATA_GO_KR_KEY=... python3 collector/build_trades.py --full   # 처음부터 전부
"""
import json, os, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_apt as B  # noqa: E402

KST = timezone(timedelta(hours=9))
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "trades")
START = (2023, 1)
RECENT = 3
FIELDS = ["ymd", "dong", "jibun", "name", "area", "floor", "amount", "cancel", "direct", "built", "kind", "bdong"]
SVC = {"A": "RTMSDataSvcAptTradeDev", "R": "RTMSDataSvcRHTrade2"}   # 연립다세대는 포털 안내 주소(…RHTrade2)만 허용됨, 옛 주소는 403
calls = 0
fail_streak = 0      # 연속 실패 수: 8번 넘게 이어지면 서버 장애로 보고 이번 실행의 나머지 요청은 건너뜀(지난 값 유지)
DOWN_AFTER = 8
MINUTES = float(os.environ.get("TRADES_MINUTES", "36"))   # 이 시간이 지나면 새 구는 시작하지 않음 (단계 제한 45분)
WORKERS = 4


class NoAccess(Exception):
    pass


def months_between(a, b):
    y, m = a
    while (y, m) <= b:
        yield f"{y}{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def fetch(kind, sgg, ym):
    global calls, fail_streak
    key = os.environ["DATA_GO_KR_KEY"].strip()
    if kind == "R":
        key = os.environ.get("DATA_GO_KR_RH_KEY", "").strip() or key
    svc, out, page = SVC[kind], [], 1
    while True:
        url = (f"https://apis.data.go.kr/1613000/{svc}/get{svc}?serviceKey={urllib.parse.quote(key, safe='')}"
               f"&LAWD_CD={sgg}&DEAL_YMD={ym}&pageNo={page}&numOfRows=1000")
        last = None
        for i in range(4):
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
            fail_streak += 1
            raise RuntimeError(f"{svc} {sgg} {ym}: {last}")
        fail_streak = 0
        items = root.findall(".//item")
        for it in items:
            g = lambda t: (it.findtext(t) or "").strip()  # noqa: E731
            try:
                ymd = f"{int(g('dealYear')):04d}{int(g('dealMonth')):02d}{int(g('dealDay')):02d}"
                amount = int(g("dealAmount").replace(",", ""))
            except ValueError:
                continue
            name = g("aptNm") if kind == "A" else g("mhouseNm")
            house = "" if kind == "A" else g("houseType")
            cancel = g("cdealDay") if g("cdealType") else ""
            try:
                area = round(float(g("excluUseAr")), 2)
            except ValueError:
                area = 0
            try:
                floor = int(g("floor"))
            except ValueError:
                floor = None
            out.append([ymd, g("umdNm"), g("jibun"), name, area, floor, amount, cancel, 1 if g("dealingGbn") == "직거래" else 0,
                        g("buildYear"), "A" if kind == "A" else ("R" + (house[:1] if house else "")), g("aptDong")])
        total = int(root.findtext(".//totalCount") or 0)
        if page * 1000 >= total or not items:
            return out
        page += 1


def main():
    now = datetime.now(KST)
    today = now.date()
    full = "--full" in sys.argv
    os.makedirs(DIR, exist_ok=True)
    all_months = list(months_between(START, (today.year, today.month)))
    recent = all_months[-RECENT:]
    kinds = ["A", "R"]
    status, errors = {}, []
    print(f"[실거래] {now:%Y-%m-%d %H:%M} KST · {all_months[0]}~{all_months[-1]} · 이번에 받는 달 {'전부' if full else ', '.join(recent)}", flush=True)
    t0 = time.time()

    def do_gu(sgg, gu):
        if time.time() - t0 > MINUTES * 60:     # 시간이 모자라면 이 구는 지난 파일 그대로, 다음 실행 때 이어서
            skipped.append(gu); return
        path = os.path.join(DIR, f"{sgg}.json")
        old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"rows": [], "months": {}}
        have = set(old.get("months", {}))
        months = {}
        rows = []
        for ym in all_months:
            need = full or ym in recent or ym not in have or ("R" not in old["months"].get(ym, {}).get("kinds", []) and status.get("R") != "no-access")
            if not need:
                months[ym] = old["months"][ym]
                rows += [r for r in old["rows"] if r[0][:6] == ym]
                continue
            # 시간 한도(+4분 여유)를 넘겼거나 서버가 계속 실패하면 이 달부터는 지난 값 유지 → 다음 실행에서 이어 받음
            if time.time() - t0 > (MINUTES + 4) * 60 or fail_streak >= DOWN_AFTER:
                if gu not in partial:
                    partial.append(gu)
                if ym in have:
                    months[ym] = old["months"][ym]; rows += [r for r in old["rows"] if r[0][:6] == ym]
                continue
            got = []
            for k in kinds:
                if k in status and status[k] == "no-access":
                    continue
                try:
                    got += fetch(k, sgg, ym)
                    status.setdefault(k, "ok")
                except NoAccess as e:
                    status[k] = "no-access"; print(f"  · {e} → 이 종류는 건너뜀", flush=True)
                except Exception as e:
                    errors.append(str(e)); print("  ! " + str(e)[:160], flush=True)
                    got = None; break
            if got is None:     # 실패한 달은 지난 값 유지
                if ym in have:
                    months[ym] = old["months"][ym]; rows += [r for r in old["rows"] if r[0][:6] == ym]
                continue
            # 계약일이 다른 달인 신고도 DEAL_YMD 기준으로 들어오므로 그 달 것만
            got = [r for r in got if r[0][:6] == ym]
            months[ym] = {"count": len(got), "at": now.strftime("%Y-%m-%d"), "kinds": [k for k in kinds if status.get(k) == "ok"]}
            rows += got
        rows.sort()
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write('{"v":1,"sgg":"' + sgg + '","gu":"' + gu + '","fields":' + json.dumps(FIELDS) + ',"months":' + json.dumps(months) +
                    ',\n"rows":[\n' + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n]}\n")
        os.replace(path + ".tmp", path)
        print(f"  {gu}: {len(rows):,}건 (아파트 {sum(1 for r in rows if r[10] == 'A'):,} · 연립다세대 {sum(1 for r in rows if r[10] != 'A'):,})", flush=True)

    skipped, partial = [], []
    with ThreadPoolExecutor(WORKERS) as ex:        # 구 4곳씩 동시에
        list(ex.map(lambda kv: do_gu(*kv), B.GU.items()))
    if skipped:
        print(f"  · 시간 한도({MINUTES}분)로 다음 실행에 넘긴 구: {', '.join(skipped)}", flush=True)
    if partial:
        print(f"  · 일부 달만 받고 다음 실행에 넘긴 구{' (서버 연속 실패)' if fail_streak >= DOWN_AFTER else ''}: {', '.join(partial)}", flush=True)
    skipped = skipped + partial
    meta = {"v": 1, "updatedAt": now.isoformat(timespec="minutes"), "from": all_months[0], "to": all_months[-1],
            "kinds": {k: status.get(k, "skip") for k in kinds}, "calls": calls, "errors": errors[:20], "deferred": skipped}
    with open(os.path.join(DIR, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1); f.write("\n")
    print(f"[완료] 호출 {calls:,}회 · 종류별 {meta['kinds']} · 오류 {len(errors)}", flush=True)
    if status.get("A") != "ok":
        sys.exit(1)


if __name__ == "__main__":
    main()
