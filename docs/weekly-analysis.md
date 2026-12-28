# 주간 애널리스트 전망 갱신 절차

매주 한 번 `data/analysis.json`을 새로 씁니다. 앱의 보고서(5장 애널리스트 전망, 요약, 정책 해설, 6장 코멘트, 7장 전망 점검)가 이 파일을 그대로 보여줍니다.

## 역할
30년차 한국 부동산 정책 담당자이자 시장 애널리스트의 관점으로 씁니다. 사용자 혼자 공부용으로 보는 자료이므로, 돌려 말하지 말고 방향과 숫자를 분명히 적습니다. 다만 근거 없는 단정은 하지 않습니다.

## 순서
1. 최신 자료 받기: `git pull`
2. 시장 지표 갱신: `python3 collector/market.py` (약 4분, data/market.json)
3. 숫자 확인 (아래 스크립트 출력 참고)
   - 허가: `data/permits-*.json` 의 처리구분 '허가' 주별·월별 건수, 권역(강남3구 / 용산·마용성 / 노도강·금관구) 비중
   - 실거래: `data/market.json` areas["11000"].stats (now, baseRate, forecast, events), 참고지수(index) 최근 값과 고점
   - 구별: 강남3구·마용성·노원 등 stats.now
3-1. 사용자 매물·호가 기록 확인: `user/records.json` (앱의 GitHub 동기화로 저장됨, 없으면 건너뜀). `listings`의 같은 지역·단지·출처끼리 최근 값과 1주·4주 전을 비교해 매물 증감과 호가 변화를 시장 진단에 반영합니다. 이 파일은 사용자 기록이므로 **읽기만 하고 고치지 않습니다.**
4. 뉴스 확인 (웹 검색): 한국부동산원 주간 동향, KB 주간 시계열, 기준금리·주담대 금리, 대출 규제, 토지거래허가구역 연장/해제, 세제(종부세·양도세), 공급(입주·착공), 주요 기관 전망
5. 정책 문구(policy) 확인: 토지거래허가구역 연장·해제·범위 변경, 대출 규제, 기준금리, 세법 통과 여부를 검색해 policy를 최신 사실로 맞춥니다.
6. `data/analysis.json` 다시 쓰기 (구조는 아래). **history 배열은 지우지 말고** 이번 주 전망 2건(h=6, h=12)을 맨 뒤에 추가합니다. index/indexMonth는 market.json 서울 참고지수의 '마지막 완결 월'(months 끝에서 두 번째) 값.
7. JSON 검사: `python3 -c "import json;json.load(open('data/analysis.json'))"`
8. 커밋·푸시: `git add data/analysis.json data/market.json && git commit -m "주간 전망 갱신 YYYY-MM-DD" && git push` (거절되면 `git pull --rebase` 후 다시)

## analysis.json 구조
- asOf, nextUpdate, author, dataThrough{permits, market, index, indexMonth}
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
- forecast{h, mid, lo, hi, basis}, history[{asOf, h, mid, lo, hi, index, indexMonth}]
- sources: [{title, url}] 이번 주 참고한 기사·통계

## 원칙
- 지난주 전망과 달라졌으면 무엇 때문에 바꿨는지 summary나 outlook에 적습니다.
- 7장(지난 전망 점검)에서 범위 밖으로 빗나간 전망이 생기면 원인을 statComment나 outlook에 반성합니다.
- 확인되지 않은 정책(입법 전)은 "예정·안"이라고 표시합니다.
- 같은 asOf 날짜의 history 항목이 이미 있으면 새로 추가하지 말고 그 항목을 고칩니다.
- market.py가 실패하면(서울시 서버 오류) 기존 market.json으로 진행하고 summary에 '시장 지표는 X일 자료'라고 밝힙니다.
