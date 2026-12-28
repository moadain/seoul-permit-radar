#!/usr/bin/env python3
"""건축물대장 조회 방식 시험 (키 값은 출력하지 않음)"""
import json, os, sys, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_apt as B
KEY = os.environ["DATA_GO_KR_KEY"].strip()
NAME2SGG = {v: k for k, v in B.GU.items()}
def call(op, sg, bj, gb, bun, ji, extra=""):
    url = (f"https://apis.data.go.kr/1613000/BldRgstHubService/{op}?serviceKey={urllib.parse.quote(KEY, safe='')}"
           f"&sigunguCd={sg}&bjdongCd={bj}&platGbCd={gb}&bun={bun:04d}&ji={ji:04d}&numOfRows=50&pageNo=1&_type=json{extra}")
    with urllib.request.urlopen(url, timeout=60) as r:
        d = json.loads(r.read().decode())
    bd = d["response"]["body"]; it = (bd.get("items") or {}).get("item") or []
    return bd.get("totalCount"), it if isinstance(it, list) else [it]
dongs = {}
for addr in sys.argv[1:]:
    gu, dong, jb = addr.split()
    sg = NAME2SGG[gu]
    if sg not in dongs: dongs[sg] = {v: k[5:] for k, v in B.dong_names(sg).items()}
    bj = dongs[sg][dong]; gb = "1" if jb.startswith("산") else "0"; jb = jb.lstrip("산")
    bun, ji = (list(map(int, jb.split("-"))) + [0])[:2]
    print(f"\n### {addr}")
    for op in ("getBrRecapTitleInfo", "getBrTitleInfo", "getBrAtchJibunInfo", "getBrBasisOulnInfo"):
        try:
            n, it = call(op, sg, bj, gb, bun, ji)
            print(f"  {op}: {n}건")
            for x in it[:4]:
                print("    ", {k: x.get(k) for k in ("platPlc", "bldNm", "dongNm", "mainPurpsCdNm", "etcPurps", "hhldCnt", "useAprDay", "atchPlatPlc", "atchBun", "atchJi", "regstrKindCdNm", "mgmBldrgstPk", "mgmUpBldrgstPk") if x.get(k) not in (None, "", " ")})
        except Exception as e:
            print(f"  {op}: 실패 {str(e)[:100]}")
