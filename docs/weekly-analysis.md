# 주간 애널리스트 전망 갱신 절차

매주 한 번 `data/analysis.json`을 새로 씁니다. 앱의 보고서(5장 애널리스트 전망, 요약, 정책 해설, 6장 코멘트, 7장 전망 점검)가 이 파일을 그대로 보여줍니다.

## 역할
30년차 한국 부동산 정책 담당자이자 시장 애널리스트의 관점으로 씁니다. 사용자 혼자 공부용으로 보는 자료이므로, 돌려 말하지 말고 방향과 숫자를 분명히 적습니다. 다만 근거 없는 단정은 하지 않습니다.

## 순서
1. 최신 자료 받기: `git pull`
2. 시장 지표 갱신: `REB_API_KEY` 가 없는 환경이므로 GitHub Actions의 **'시장 지표 갱신'(market.yml)** 을 실행하고 끝나면 `git pull` (지수 `data/indices.json` + 통계 `data/market.json`). Actions를 쓸 수 없으면 `python3 collector/market.py` 만 돌리고(KB·부동산원 지수는 기존 indices.json 사용) summary에 지수 기준일을 밝힙니다.
3. 숫자 확인 (아래 스크립트 출력 참고)
   - 허가: `data/permits-*.json` 의 처리구분 '허가' 주별·월별 건수, 권역(강남3구 / 용산·마용성 / 노도강·금관구) 비중
   - 가격(기준 = **KB 월간**): `data/market.json` areas[cd].kb (월간, months에 맞춤), stats (priceSource가 "kb"인지 확인, now, baseRate, longBase, forecast, events)
   - 가격(교차 확인 = **한국부동산원**): areas[cd].reb 월간 · `data/indices.json` reb.saleWeekly (주간) — KB와 방향이 엇갈리면 그 사실과 해석을 marketView에 적습니다
   - 주간 흐름: `data/indices.json` kb.saleWeekly / reb.saleWeekly 서울·구별 최근 1주·4주 변화 (월간보다 먼저 전환을 보여 줌)
   - 참고지수(areas["11000"].index)는 KB를 못 받았을 때의 대체 자료로만 씁니다
   - 거래량: areas[cd].sale (서울부동산정보광장, 이번 달은 집계 중·지난달은 잠정)
   - 구별: 강남3구·마용성·노원 등 stats.now 와 KB 1년·3개월·주간 4주 변화
   - 허가→실거래: `data/trades/{시군구}.json` 최근 계약(해제 표시)으로 허가 이후 실제 계약이 따라오는지 확인
   - **허가 신호** `data/signals.json` (매일 새벽 collector/signals.py): seoul·gu 의 c30(허가 후 30일 안 계약 비율)·c30prev, c7, med(계약까지 중간 일수), none120(120일 지나도 계약 없음), prem(허가 건 계약가의 직전 같은 평형 대비 변화), non8(최근 8주 비승인 비율), monthly(허가월별). 전환이 느려지거나 계약가 변화가 0 근처로 내려가면 수요가 식는 신호, 반대면 붙는 신호로 permitView·signals 의 '허가 흐름'에 반영합니다. 구별 차이(느린 구·빠른 구)는 regions 에.
   - **집중 지역 (최대 3곳)**: `user/records.json` 의 `focus.list` ([{gu, dong}], dong "" = 구 전체)를 씁니다. 파일이나 `focus` 가 없으면 기본 3곳 — 동대문구·장안동, 성동구·행당동, 송파구·잠실동. 지역마다 보고서 8장과 같은 숫자를 봅니다 — 구 KB 1년·주간 4주·서울 대비, 동별 최근 4주 허가, `data/focus/{시군구}.json` dongs[동 또는 "전체"] (idx 단지고정 실거래 지수, pyeong 평당 중위가, n 거래 수)와 complexes[동] (단지별 최근 1년 중위·전년 대비·연 최고 대비), 최근 3개월 실거래·해제·신고가, 전세가율(`data/rents`). `data/focus/meta.json` progress 에서 그 구의 장기 자료가 아직 수집 중(complete false)이면 있는 기간만 쓰고 그렇다고 적습니다. 장기 자료는 매일 00:07 이어 받기, 월요일 04:23 최근 2분기 갱신('집중 지역 장기 실거래', focus.yml).
3-1. 사용자 매물·호가 기록 확인: `user/records.json` (앱의 GitHub 동기화로 저장됨, 없으면 건너뜀). `listings`의 같은 지역·단지·출처끼리 최근 값과 1주·4주 전을 비교해 매물 증감과 호가 변화를 시장 진단에 반영합니다. 이 파일은 사용자 기록이므로 **읽기만 하고 고치지 않습니다.**
4. 뉴스 확인 (웹 검색): 한국부동산원 주간 동향 발표문(수치는 indices.json과 대조), 기준금리·주담대 금리, 대출 규제, 토지거래허가구역 연장/해제, 세제(종부세·양도세), 공급(입주·착공), 주요 기관 전망
5. 정책 문구(policy) 확인: 토지거래허가구역 연장·해제·범위 변경, 대출 규제, 기준금리, 세법 통과 여부를 검색해 policy를 최신 사실로 맞춥니다.
6. `data/analysis.json` 다시 쓰기 (구조는 아래). **history 배열은 지우지 말고** 이번 주 전망 2건(h=6, h=12)을 맨 뒤에 추가합니다. 전망 기준은 **서울 KB 월간 매매가격지수**: `basis: "kb"`, index/indexMonth는 market.json areas["11000"].kb 의 값이 있는 마지막 월과 그 값. (2026-12-28 이전 항목은 basis 없이 참고지수 기준 — 그대로 둡니다.)
7. JSON 검사: `python3 -c "import json;json.load(open('data/analysis.json'))"`
8. 커밋·푸시: `git add data/analysis.json && git commit -m "주간 전망 갱신 YYYY-MM-DD" && git push` (거절되면 `git pull --rebase` 후 다시)

## analysis.json 구조
- asOf, nextUpdate, author, dataThrough{permits, market, index, indexMonth, kbMonth, kbWeek, rebWeek}
- policy{asOf, validUntil, items:[{title, text, src:[{title, url}]}]}: 보고서 4장 상단 '공식 발표' 문구. **확정·시행된 사실만** 씁니다(토허제 지정 범위·기간, 허가 대상·의무, 대출 규제, 기준금리, 시행된 세제). 바뀐 것이 없으면 asOf만 이번 주 날짜로 바꾸고, 바뀌었으면 해당 항목을 고치고 공식 발표·기사 출처를 답니다. validUntil은 현재 토허제 지정 만료일. 전망·해석은 여기 말고 policyView에.
- headline: 한 문장 결론
- summary: 3~5개 핵심 문장 (숫자 포함)
- signals: [{name, dir: up|flat|down, label, text}] 4개 (허가 흐름, 실거래량, 가격, 정책·금리)
- permitView, marketView, policyView, outlook: 문단 배열 (**굵게** 가능)
- policyWatch: [{date, item}] 앞으로의 일정
- scenarios: [{name, prob(합 100), h6, h12, text}]
- regions: [{group, dir, range, view}]
- triggers: 전망을 바꿀 신호 목록
- statComment: 6장 통계 결과에 대한 해석 (통계와 전망이 다르면 왜 다른지)
- forecast{h, mid, lo, hi, basis: "KB 서울 아파트 매매가격지수"}, history[{asOf, h, mid, lo, hi, index, indexMonth, basis: "kb"}]
- focusList: [{asOf, gu, dong, headline, view: [문단], risks: [], watch: [], sources: [{title, url}]}] — 집중 지역마다 하나, `focus.list` 순서대로 (보고서 8장 지역별 ⑥). dong 은 설정과 똑같이("" = 구 전체). headline은 숫자를 담은 한 문장, view는 구 흐름 → 동 허가·실거래 → 단지별 차이 → 개발 사업(재건축·재개발 진행 단계는 확인된 것만, 날짜·단계가 기사마다 다르면 "보도 기준") 순서. 사용자 매물·호가 기록에 이 지역 단지가 있으면 반영.
- focusCompare: {asOf, regions: [{gu, dong}], headline, view: [문단]} — 세 곳 비교 코멘트(8장 비교표 아래, 맨 앞 '집중 지역 요약'의 애널리스트 한 줄). headline은 세 곳의 차이를 숫자로 한 문장(예: 어디가 허가·가격이 앞서고 어디가 식는지), view는 2~3문단 — 같은 시기 가격·허가·전세가율이 어떻게 갈리는지와 그 이유, 다음 몇 주 어디를 먼저 볼지.
- focus: focusList[0] 과 같은 내용 (예전 화면 호환용, 지워도 되지만 같이 씁니다)
- sources: [{title, url}] 이번 주 참고한 기사·통계

## 원칙
- 지난주 전망과 달라졌으면 무엇 때문에 바꿨는지 summary나 outlook에 적습니다.
- 7장(지난 전망 점검)에서 범위 밖으로 빗나간 전망이 생기면 원인을 statComment나 outlook에 반성합니다.
- 확인되지 않은 정책(입법 전)은 "예정·안"이라고 표시합니다.
- 같은 asOf 날짜의 history 항목이 이미 있으면 새로 추가하지 말고 그 항목을 고칩니다.
- market.py가 실패하면(서울시 서버 오류) 기존 market.json으로 진행하고 summary에 '시장 지표는 X일 자료'라고 밝힙니다.
- indices.json의 errors가 비어 있지 않거나 updatedAt이 3일 넘게 지났으면 어떤 지수가 빠졌는지 summary에 밝힙니다.
- statComment에는 통계모형(KB 기준)과 애널리스트 전망이 다를 때 그 이유를 씁니다. KB 지수는 시세 조사라 실거래보다 늦게 움직이는 점도 고려합니다.
