#!/usr/bin/env python3
"""서울 토허제 레이더 수집기

서울부동산정보광장 '토지거래허가 내역 조회'(land.seoul.go.kr)에서 25개 자치구 자료를 받아
data/ 폴더에 월별 JSON으로 쌓습니다. 표준 라이브러리만 사용합니다.

  python3 collector/collect.py            # 최근 14일(새벽 4시대 실행은 60일) 다시 조회해 반영
  python3 collector/collect.py --backfill # START_DATE부터 오늘까지 전부 채우기 (첫 실행 시 자동)

같은 허가는 '자치구코드-접수연도-접수번호-대상순번'으로 식별합니다.
처리구분(허가→취소 등)이 바뀌면 덮어쓰고, 사이트에서 사라진 건도 지우지 않습니다.
"""
import hashlib, json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://land.seoul.go.kr/land/wsklis/getContractList.do"
START_DATE = os.environ.get("START_DATE", "2025-10-20")   # 서울 전역 토지거래허가구역 효력 발생일
MAX_SPAN = 60            # 사이트 한도 62일 — 넘으면 빈 결과가 오므로 여유 있게
KST = timezone(timedelta(hours=9))
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
FIELDS = ["HNDL_YMD", "SGG_CD", "ADDRESS", "JIMOK", "USE_PURP", "JOB_GBN_NM", "ACC_YEAR", "ACC_NO", "OBJ_SEQNO", "DEAL_END_YMD", "SEEN"]
GU = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구", "11230": "동대문구",
    "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구", "11530": "구로구", "11545": "금천구",
    "11560": "영등포구", "11590": "동작구", "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}


def log(*a):
    print(*a, flush=True)


def fetch(sgg, begin, end, tries=4):
    body = urllib.parse.urlencode({"sggCd": sgg, "beginDate": begin.strftime("%Y%m%d"), "endDate": end.strftime("%Y%m%d")}).encode()
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(URL, data=body, headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "User-Agent": "Mozilla/5.0 (seoul-permit-radar collector)",
                "Referer": "https://land.seoul.go.kr/land/other/contractStatus.do",
            })
            with urllib.request.urlopen(req, timeout=40) as r:
                data = json.loads(r.read().decode("utf-8"))
            rows = data.get("result")
            if not isinstance(rows, list):
                raise ValueError("응답에 result 배열이 없음")
            return rows
        except Exception as e:  # 네트워크·서버 오류는 잠시 후 재시도
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"{GU[sgg]} {begin:%Y-%m-%d}~{end:%Y-%m-%d} 조회 실패: {last}")


def chunks(begin, end):
    cur = begin
    while cur <= end:
        nxt = min(end, cur + timedelta(days=MAX_SPAN - 1))
        yield cur, nxt
        cur = nxt + timedelta(days=1)


def key_of(r):
    return f'{r["SGG_CD"]}-{r["ACC_YEAR"]}-{r["ACC_NO"]}-{r.get("OBJ_SEQNO") or "1"}'


def clean(raw, seen):
    r = {f: str(raw.get(f, "") or "").strip() for f in FIELDS if f != "SEEN"}
    r["SEEN"] = seen
    return r


def load_all():
    recs = {}
    if not os.path.isdir(ROOT):
        return recs
    for name in sorted(os.listdir(ROOT)):
        if name.startswith("permits-") and name.endswith(".json"):
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                d = json.load(f)
            fl = d["fields"]
            for row in d["rows"]:
                r = dict(zip(fl, row))
                for f2 in FIELDS:
                    r.setdefault(f2, "")
                recs[key_of(r)] = r
    return recs


def write_month(month, rows):
    rows = sorted(rows, key=lambda r: (r["HNDL_YMD"], r["SGG_CD"], r["ACC_YEAR"], r["ACC_NO"], r["OBJ_SEQNO"]))
    lines = [json.dumps([r[f] for f in FIELDS], ensure_ascii=False, separators=(",", ":")) for r in rows]
    text = '{"v":1,"fields":' + json.dumps(FIELDS) + ',"rows":[\n' + ",\n".join(lines) + "\n]}\n"
    path = os.path.join(ROOT, f"permits-{month}.json")
    old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
    if old != text:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return hashlib.sha1(text.encode()).hexdigest()[:12], len(rows), old != text


def collect_issues(now):
    """다른 수집 작업(실거래·건축물대장·지수·시장 지표)의 마지막 실행에서 실패한 것 → 앱 상단에 '일부 자료 갱신 지연'으로 표시"""
    out = []

    def rd(*p):
        try:
            return json.load(open(os.path.join(ROOT, *p), encoding="utf-8"))
        except Exception:
            return None

    def old(iso, hours):
        try:
            return (now - datetime.fromisoformat(iso)).total_seconds() > hours * 3600
        except Exception:
            return False
    tm = rd("trades", "meta.json")
    if tm:
        if tm.get("errors"):
            out.append({"src": "실거래", "msg": f"일부 {len(tm['errors'])}건(구·월) 받지 못함 → 지난 값 유지, 다음 실행 때 다시 받음", "at": tm.get("updatedAt", "")})
        if tm.get("deferred"):
            out.append({"src": "실거래", "msg": f"시간 한도로 {len(tm['deferred'])}개 구는 다음 실행에", "at": tm.get("updatedAt", "")})
        if old(tm.get("updatedAt", ""), 50):
            out.append({"src": "실거래", "msg": "이틀 넘게 갱신 안 됨", "at": tm.get("updatedAt", "")})
    rm = rd("rents", "meta.json")
    if rm:
        if rm.get("errors"):
            out.append({"src": "전월세", "msg": f"일부 {len(rm['errors'])}건(구·월) 받지 못함 → 지난 값 유지, 다음 실행 때 다시 받음", "at": rm.get("updatedAt", "")})
        if rm.get("deferred"):
            out.append({"src": "전월세", "msg": f"시간 한도로 {len(rm['deferred'])}개 구는 다음 실행에", "at": rm.get("updatedAt", "")})
        if old(rm.get("updatedAt", ""), 50):
            out.append({"src": "전월세", "msg": "이틀 넘게 갱신 안 됨", "at": rm.get("updatedAt", "")})
    ix = rd("indices.json")
    if ix:
        for e in ix.get("errors", [])[:3]:
            nm = "KB" if str(e).startswith("KB") else "부동산원" if "부동산원" in str(e) else "지수"
            kind = "월간" if "Monthly" in str(e) else "주간" if "Weekly" in str(e) else ""
            out.append({"src": f"{nm} {kind}".strip(), "msg": "이번 갱신 실패 → 지난 값 유지", "at": ix.get("updatedAt", "")})
        if old(ix.get("updatedAt", ""), 50):
            out.append({"src": "KB·부동산원 지수", "msg": "이틀 넘게 갱신 안 됨", "at": ix.get("updatedAt", "")})
    mk = rd("market.json")
    if mk:
        for k in list((mk.get("errors") or {}))[:3]:
            out.append({"src": "시장 지표", "msg": f"{k} 갱신 실패 → 지난 값 유지", "at": mk.get("updatedAt", "")})
    return out


def main():
    os.makedirs(ROOT, exist_ok=True)
    now = datetime.now(KST)
    today = now.date()
    recs = load_all()
    idx_path = os.path.join(ROOT, "index.json")
    prev = json.load(open(idx_path, encoding="utf-8")) if os.path.exists(idx_path) else {}
    backfill = "--backfill" in sys.argv or not recs
    if backfill:
        begin = datetime.strptime(START_DATE, "%Y-%m-%d").date()
    else:
        begin = today - timedelta(days=(MAX_SPAN - 1) if now.hour == 4 else 13)
    seen = "" if backfill else now.strftime("%Y%m%d%H%M")
    log(f"[수집] {now:%Y-%m-%d %H:%M} KST · 기간 {begin} ~ {today} · {'전체 채우기' if backfill else '정기 갱신'} · 기존 {len(recs):,}건")

    added = updated = 0
    gu_state = {}
    errors = []
    for sgg, name in GU.items():
        n = 0
        try:
            for b, e in chunks(begin, today):
                rows = fetch(sgg, b, e)
                n += len(rows)
                for raw in rows:
                    if not raw.get("ACC_NO") or not raw.get("HNDL_YMD"):
                        continue
                    k = key_of(raw)
                    old = recs.get(k)
                    if old is None:
                        recs[k] = clean(raw, seen)
                        added += 1
                    else:
                        new = clean(raw, old.get("SEEN", ""))
                        if any(new[f] != old.get(f, "") for f in FIELDS):
                            recs[k] = new
                            updated += 1
                time.sleep(0.4)
            gu_state[sgg] = {"name": name, "ok": True, "rows": n, "lastOkAt": now.isoformat(timespec="minutes")}
        except Exception as ex:
            errors.append(str(ex))
            p = (prev.get("gu") or {}).get(sgg, {})
            gu_state[sgg] = {"name": name, "ok": False, "rows": 0, "lastOkAt": p.get("lastOkAt", ""), "error": str(ex)[:200]}
            log("  ! " + str(ex))

    by_month = {}
    for r in recs.values():
        by_month.setdefault(f'{r["HNDL_YMD"][:4]}-{r["HNDL_YMD"][4:6]}', []).append(r)
    months, changed = {}, False
    for m in sorted(by_month):
        sha, cnt, ch = write_month(m, by_month[m])
        months[m] = {"count": cnt, "sha": sha}
        changed = changed or ch
    for name in os.listdir(ROOT):   # 레코드가 모두 다른 달로 옮겨진 월 파일 정리
        if name.startswith("permits-") and name[8:15] not in months:
            os.remove(os.path.join(ROOT, name)); changed = True

    apt = None   # 단지명 DB(build_apt.py가 만든 data/apt.json) 정보 — 앱이 바뀐 경우에만 다시 받도록 sha 기록
    apt_path = os.path.join(ROOT, "apt.json")
    if os.path.exists(apt_path):
        raw = open(apt_path, "rb").read()
        head = json.loads(raw.decode("utf-8"))
        apt = {"updatedAt": head.get("updatedAt", ""), "count": head.get("count", 0), "sha": hashlib.sha1(raw).hexdigest()[:12]}
    bld = None   # 건축물대장 이름 보강(build_bld.py → data/bld.json)
    bld_path = os.path.join(ROOT, "bld.json")
    if os.path.exists(bld_path):
        raw = open(bld_path, "rb").read()
        head = json.loads(raw.decode("utf-8"))
        bld = {"updatedAt": head.get("updatedAt", ""), "count": head.get("count", 0), "sha": hashlib.sha1(raw).hexdigest()[:12]}
    kinds = None    # 허가 필지 주택 종류(build_kinds.py → data/kinds.json) — 새 허가 필지가 생기면 바뀜
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import build_kinds
        build_kinds.build(quiet=True)
        raw = open(os.path.join(ROOT, "kinds.json"), "rb").read()
        head = json.loads(raw.decode("utf-8"))
        kinds = {"count": head.get("count", 0), "lots": head.get("lots", 0), "tally": head.get("tally", {}), "sha": hashlib.sha1(raw).hexdigest()[:12]}
    except Exception as e:   # 종류 판별이 실패해도 허가 수집은 계속
        log(f"  ! 주택 종류 판별 실패: {e}")
    trades = None   # 국토부 실거래(build_trades.py → data/trades/{시군구}.json) — 구별 sha
    tdir = os.path.join(ROOT, "trades")
    if os.path.isdir(tdir):
        files = {n[:5]: hashlib.sha1(open(os.path.join(tdir, n), "rb").read()).hexdigest()[:12] for n in sorted(os.listdir(tdir)) if re.fullmatch(r"\d{5}\.json", n)}
        try:
            tm = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        except Exception:
            tm = {}
        trades = {"updatedAt": tm.get("updatedAt", ""), "from": tm.get("from", ""), "to": tm.get("to", ""), "kinds": tm.get("kinds", {}), "files": files} if files else None

    rents = None    # 국토부 전월세(build_rents.py → data/rents/{시군구}-{연도}.json, summary.json) — 파일별 sha
    rdir = os.path.join(ROOT, "rents")
    if os.path.isdir(rdir):
        files = {n[:-5]: hashlib.sha1(open(os.path.join(rdir, n), "rb").read()).hexdigest()[:12] for n in sorted(os.listdir(rdir)) if re.fullmatch(r"\d{5}-\d{4}\.json", n)}
        try:
            rmeta = json.load(open(os.path.join(rdir, "meta.json"), encoding="utf-8"))
        except Exception:
            rmeta = {}
        sp = os.path.join(rdir, "summary.json")
        summ = hashlib.sha1(open(sp, "rb").read()).hexdigest()[:12] if os.path.exists(sp) else ""
        rents = {"updatedAt": rmeta.get("updatedAt", ""), "from": rmeta.get("from", ""), "to": rmeta.get("to", ""), "kinds": rmeta.get("kinds", {}), "files": files, "summary": summ} if files else None

    bus = None      # 버스 정류장 위치(build_bus.py → data/bus.json)
    bp = os.path.join(ROOT, "bus.json")
    if os.path.exists(bp):
        braw = open(bp, "rb").read()
        try:
            bh = json.loads(braw)
            bus = {"updatedAt": bh.get("updatedAt", ""), "count": bh.get("count", 0), "sha": hashlib.sha1(braw).hexdigest()[:12]}
        except Exception as e:
            log(f"  ! 버스 정류장 파일 읽기 실패: {e}")
    # 카카오 지도 JavaScript 키: 등록한 사이트 주소에서만 작동하는 공개용 키라 사이트 설정(index.json)에 넣음
    kjs = os.environ.get("KAKAO_JS_KEY", "").strip()
    kakao = {"jsKey": kjs} if re.fullmatch(r"[0-9a-fA-F]{32}", kjs) else prev.get("kakao")
    if kjs and not kakao:
        log("  ! KAKAO_JS_KEY 형식이 이상함(32자리 영문·숫자가 아님) — 지도 꺼둠")

    index = {
        "v": 1,
        "source": "서울부동산정보광장 토지거래허가 내역 조회 (land.seoul.go.kr)",
        "start": START_DATE,
        "lastRunAt": now.isoformat(timespec="minutes"),
        "lastChangeAt": now.isoformat(timespec="minutes") if (changed or added or updated) else prev.get("lastChangeAt", now.isoformat(timespec="minutes")),
        "window": [begin.isoformat(), today.isoformat()],
        "total": len(recs),
        "lastRun": {"added": added, "updated": updated, "errors": len(errors)},
        "months": months,
        "gu": gu_state,
        "apt": apt,
        "bld": bld,
        "trades": trades,
        "rents": rents,
        "bus": bus,
        "kakao": kakao,
        "kinds": kinds,
        "issues": collect_issues(now),
    }
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
        f.write("\n")
    log(f"[완료] 신규 {added:,}건 · 변경 {updated:,}건 · 전체 {len(recs):,}건 · 실패한 구 {len(errors)}개")
    if len(errors) == len(GU):
        sys.exit(1)   # 전부 실패하면 GitHub Actions에 실패로 표시 (메일 알림)


if __name__ == "__main__":
    main()
