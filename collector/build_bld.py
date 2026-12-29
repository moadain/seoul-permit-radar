#!/usr/bin/env python3
"""
건축물대장으로 허가 필지의 단지·건물 이름 보강 → data/bld.json

서울시 실거래 단지DB(apt.json)는 단지마다 실거래 신고에 쓰인 대표 지번 하나만 갖고 있어서,
여러 필지로 이뤄진 큰 단지의 다른 필지나 매매 기록이 없는 신축 단지는 이름이 비어 있었습니다.
허가가 난 필지를 국토교통부 건축HUB 건축물대장(공공데이터포털)으로 직접 조회해 이름을 채웁니다.

  1) 표제부(getBrTitleInfo): 그 필지에 있는 건물(동)들의 이름·용도·세대수
  2) 총괄표제부(getBrRecapTitleInfo): 표제부 이름이 비었을 때 단지 이름
  3) 부속지번(getBrAtchJibunInfo): 건물이 없는 필지는 같은 본번의 단지 대표필지가 이 필지를 부속지번으로 갖는지 확인

  DATA_GO_KR_KEY=... python3 collector/build_bld.py           # 아직 조회하지 않은 필지만 (하루 호출 한도 안에서)
  BLD_BUDGET=4000 으로 한 번에 쓸 호출 수를 정합니다. 남은 필지는 다음 실행 때 이어서 조회합니다.
"""
import glob, json, os, re, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_apt as B  # noqa: E402  (구 코드·법정동 목록 재사용)

KST = timezone(timedelta(hours=9))
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
OUT = os.path.join(DATA, "bld.json")
API = "https://apis.data.go.kr/1613000/BldRgstHubService/"
BUDGET = int(os.environ.get("BLD_BUDGET", "4000"))
MINUTES = float(os.environ.get("BLD_MINUTES", "40"))     # 이 시간이 지나면 저장하고 멈춤 (남은 필지는 다음 실행)
WORKERS = 4
T0 = time.time()
PHASE_END = [MINUTES * 0.8]   # 필지 조회는 80% 시점까지, 남은 시간은 부속지번 확인에
LOCK = threading.Lock()
RECHECK_DAYS = 30          # 이름을 못 찾은 필지는 30일 뒤 다시 조회 (신축 사용승인 등)
NAME2SGG = {v: k for k, v in B.GU.items()}
JIBUN_RE = re.compile(r"^(산)?(\d+)(?:-(\d+))?$")
calls = 0


class Budget(Exception):
    pass


def api(op, sg, bj, gb, bun, ji):
    global calls
    if calls >= BUDGET or time.time() - T0 > PHASE_END[0] * 60:
        raise Budget()
    key = os.environ["DATA_GO_KR_KEY"].strip()
    url = (f"{API}{op}?serviceKey={urllib.parse.quote(key, safe='')}&sigunguCd={sg}&bjdongCd={bj}&platGbCd={gb}"
           f"&bun={bun:04d}&ji={ji:04d}&numOfRows=300&pageNo=1&_type=json")
    last = None
    for i in range(5):
        with LOCK:
            calls += 1
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "seoul-permit-radar"}), timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
            hdr = d.get("response", {}).get("header", {})
            if hdr.get("resultCode") not in ("00", None):
                raise RuntimeError(f"{hdr.get('resultCode')} {hdr.get('resultMsg')}")
            it = ((d.get("response", {}).get("body", {}) or {}).get("items") or {}).get("item") or []
            return it if isinstance(it, list) else [it]
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise SystemExit(f"[중단] 건축물대장 API 권한 오류 HTTP {e.code} (활용신청 확인)")
            last = e
        except Exception as e:  # 서버가 연결을 끊는 일이 잦음 → 잠시 쉬고 재시도
            last = e
        time.sleep(1.0 * (i + 1))
    raise RuntimeError(f"{op} {sg}{bj} {bun}-{ji}: {last}")


def clean(n):
    n = re.sub(r"\s+", " ", str(n or "")).strip()
    return "" if n in ("-", ".", "0") else n


def kind_of(items):
    purps = " ".join(f"{x.get('mainPurpsCdNm', '')} {x.get('etcPurps', '')}" for x in items)
    for k in ("아파트", "연립", "다세대", "오피스텔", "도시형"):
        if k in purps:
            return {"도시형": "도시형생활주택"}.get(k, k)
    if "단독" in purps or "다가구" in purps:
        return "단독·다가구"
    m = Counter(clean(x.get("mainPurpsCdNm")) for x in items if clean(x.get("mainPurpsCdNm")))
    return m.most_common(1)[0][0] if m else ""


def name_from_titles(items):
    """주거용 동(세대수 많은 쪽)의 이름을 우선, 없으면 가장 흔한 이름"""
    w = Counter()
    for x in items:
        n = clean(x.get("bldNm"))
        if n:
            w[n] += 1 + int(x.get("hhldCnt") or 0)
    return w.most_common(1)[0][0] if w else ""


def lookup(sg, bj, gb, bun, ji):
    """(이름, 종류, 세대수, 사용승인연도, 출처) 또는 None"""
    titles = api("getBrTitleInfo", sg, bj, gb, bun, ji)
    if titles:
        name, kind = name_from_titles(titles), kind_of(titles)
        hh = sum(int(x.get("hhldCnt") or 0) for x in titles)
        yr = min((str(x.get("useAprDay") or "")[:4] for x in titles if str(x.get("useAprDay") or "")[:4].isdigit()), default="")
        if not name or len(titles) > 1:
            recap = api("getBrRecapTitleInfo", sg, bj, gb, bun, ji)
            if recap:
                rn = clean(recap[0].get("bldNm"))
                if rn:
                    name = rn
                hh = int(recap[0].get("hhldCnt") or 0) or hh
        return (name, kind, hh, yr, "title") if (name or kind) else None
    return None


def save(old, miss, now):
    rows = sorted(old.values())
    data = {"v": 1, "source": "국토교통부 건축HUB 건축물대장 (공공데이터포털)", "updatedAt": now.isoformat(timespec="minutes"),
            "fields": ["gu", "dong", "jibun", "name", "kind", "households", "useYear", "via"], "count": len(rows),
            "rows": rows, "miss": {"|".join(k): v for k, v in sorted(miss.items())}}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{"v":1,"source":' + json.dumps(data["source"], ensure_ascii=False) + ',"updatedAt":"' + data["updatedAt"] + '","fields":' +
                json.dumps(data["fields"]) + ',"count":' + str(len(rows)) + ',\n"rows":[\n' +
                ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n],\n"miss":' + json.dumps(data["miss"], ensure_ascii=False) + "}\n")
    os.replace(tmp, OUT)
    return rows


def main():
    now = datetime.now(KST)
    old = {}
    if os.path.exists(OUT):
        o = json.load(open(OUT, encoding="utf-8"))
        old = {tuple(r[:3]): r for r in o.get("rows", [])}
        miss = {tuple(k.split("|")): v for k, v in o.get("miss", {}).items()}
    else:
        miss = {}
    apt = set()
    if os.path.exists(os.path.join(DATA, "apt.json")):
        apt = {tuple(r[:3]) for r in json.load(open(os.path.join(DATA, "apt.json"), encoding="utf-8"))["rows"]}

    # 허가 필지 목록 (건수 많은 순)
    cnt = Counter()
    for f in glob.glob(os.path.join(DATA, "permits-*.json")):
        d = json.load(open(f, encoding="utf-8")); i = d["fields"].index("ADDRESS")
        for r in d["rows"]:
            p = str(r[i]).split()
            if len(p) < 3 or p[0] not in NAME2SGG:
                continue
            m = JIBUN_RE.match("".join(p[2:]))
            if not m:
                continue
            jb = (m.group(1) or "") + str(int(m.group(2))) + (f"-{int(m.group(3))}" if m.group(3) and int(m.group(3)) else "")
            cnt[(p[0], p[1], jb)] += 1
    cutoff = (now - timedelta(days=RECHECK_DAYS)).strftime("%Y-%m-%d")
    todo = [k for k, _ in cnt.most_common() if k not in apt and k not in old and not (k in miss and miss[k] >= cutoff)]
    try:   # 주택 종류를 아직 모르는 필지(실거래로도 판별 안 된 곳)를 먼저 조회
        known = {tuple(r[:3]) for r in json.load(open(os.path.join(DATA, "kinds.json"), encoding="utf-8"))["rows"]}
        todo.sort(key=lambda k: k in known)
    except (OSError, ValueError, KeyError):
        pass
    print(f"[건축물대장] {now:%Y-%m-%d %H:%M} KST · 허가 필지 {len(cnt):,}곳 · 실거래DB 일치 {sum(1 for k in cnt if k in apt):,} · "
          f"이미 조회 {len(old):,} · 이번 대상 {len(todo):,} (호출 한도 {BUDGET:,})", flush=True)

    dongs = {}
    for sg in {NAME2SGG[k[0]] for k in todo}:
        dongs[sg] = {v: k[5:] for k, v in B.dong_names(sg).items()}
    found, nomatch, errors = 0, [], 0
    stop = threading.Event()

    def one(k):
        gu, dong, jb = k
        if stop.is_set():
            return k, "skip", None
        sg = NAME2SGG[gu]; bj = dongs[sg].get(dong)
        if not bj:
            return k, "nodong", None
        gb = "1" if jb.startswith("산") else "0"
        bun, ji = (list(map(int, jb.lstrip("산").split("-"))) + [0])[:2]
        try:
            return k, "ok", (lookup(sg, bj, gb, bun, ji), (sg, bj, gb, bun, ji))
        except Budget:
            stop.set(); return k, "skip", None
        except Exception as e:
            return k, "err", str(e)

    try:
        done = 0
        with ThreadPoolExecutor(WORKERS) as ex:
            for k, st, val in ex.map(one, todo):
                if st == "nodong":
                    miss[k] = now.strftime("%Y-%m-%d")
                elif st == "err":
                    errors += 1
                    if errors <= 30:
                        print("  ! " + val[:150], flush=True)
                elif st == "ok":
                    hit, args = val
                    if hit:
                        old[k] = [*k, *hit]; found += 1; miss.pop(k, None)
                    else:
                        nomatch.append((*k, *args))
                done += 1
                if done % 500 == 0:
                    save(old, miss, now)
                    print(f"  … {done:,}/{len(todo):,} · 찾음 {found:,} · 호출 {calls:,} · {(time.time() - T0) / 60:.0f}분", flush=True)
        PHASE_END[0] = MINUTES
        if stop.is_set():
            print(f"  (필지 조회 시간 끝: {done:,}곳 중 일부는 다음 실행 때)", flush=True)
        # 건물 없는 필지: 같은 동·같은 본번의 다른 필지(단지 대표필지 후보)의 부속지번 목록에 있는지 확인
        groups = defaultdict(list)
        for k in list(old) + list(apt):
            groups[(k[0], k[1], k[2].split("-")[0])].append(k)
        atch_cache = {}
        for gu, dong, jb, sg, bj, gb, bun, ji in nomatch:
            got = None
            for cand in groups.get((gu, dong, jb.split("-")[0]), [])[:6]:
                cb, cj = (list(map(int, cand[2].lstrip("산").split("-"))) + [0])[:2]
                ck = (sg, bj, gb, cb, cj)
                if ck not in atch_cache:
                    try:
                        atch_cache[ck] = api("getBrAtchJibunInfo", sg, bj, gb, cb, cj)
                    except Budget:
                        raise
                    except Exception:
                        atch_cache[ck] = []
                for a in atch_cache[ck]:
                    if int(a.get("atchBun") or -1) == bun and int(a.get("atchJi") or -1) == ji:
                        base = old.get(cand)
                        nm = clean(a.get("bldNm")) or (base[3] if base else "")
                        if nm:
                            got = [gu, dong, jb, nm, base[4] if base else "", base[5] if base else 0, base[6] if base else "", "atch"]
                        break
                if got:
                    break
            if got:
                old[(gu, dong, jb)] = got; found += 1; miss.pop((gu, dong, jb), None)
            else:
                miss[(gu, dong, jb)] = now.strftime("%Y-%m-%d")
    except Budget:
        print(f"[한도] 호출 {calls:,}회·{(time.time() - T0) / 60:.0f}분에서 멈춤 — 남은 필지는 다음 실행 때 이어서 조회", flush=True)

    rows = save(old, miss, now)
    print(f"[완료] 이번에 이름 찾음 {found:,} · 못 찾음(건물 없음 등) {len(miss):,} · 오류 {errors} · 호출 {calls:,} · 전체 {len(rows):,}곳", flush=True)


if __name__ == "__main__":
    main()
