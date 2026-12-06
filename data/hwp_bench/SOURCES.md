# HWP 벤치마크 문서 (정책브리핑 korea.kr 보도자료, 2026-12-06 내려받음)

HWP 파서 정확도 측정용 HWP·HWPX 쌍입니다. **RAG 색인에는 넣지 않습니다**(`src.ingest`는 `data/docs/`만 읽음). 결과는 `eval/outputs/hwp_bench.md`.

| 뉴스ID | 원문 페이지 | HWP fileId | HWPX fileId | 원본 파일명 |
|---|---|---|---|---|
| 156759501 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156759501 | 198448691 | 198448692 | 27-1_데이터기반농업기술보급확산현장대응력높인다(지원국).hwp |
| 156759513 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156759513 | 198448727 | 198448728 | 27-7_(즉시보도_통전지)국립원예특작과학원경국대스마트케이사과대학운영업무협약(원예원).hwp |
| 156759409 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156759409 | 198448053 | 198448054 | 260430 새만금 글로벌 푸드 테크 허브 구축 본격화.hwp |
| 156759104 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156759104 | 198446239 | 198446237 | 국가데이터 민관협의체 2차 회의 개최 데이터 거버넌스의 제도와 실행방안 논의.hwp |
| 156737547 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737547 | 198314950 | 198314948 | (방역정책국-조류인플루엔자방역과) 충남 천안 산란계, 충북 진천 종오리 고병원성 조류인플루엔자 확진에 따라 방역관리 강화 중, 보도자료(12.30. 배포 시).hwp |
| 156737912 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737912 | 198326001 | 198326002 | 30-3_(즉시보도_전매체)농업인_안전보건_전담부서농업인안전과_공식_출범(기획조정관실,지원국).hwp |
| 156737512 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737512 | 198325989 | 198325990 | 30-1_농촌진흥청2026년연구개발사업신규과제공모(연정국).hwp |
| 156737447 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737447 | 198314572 | 198314576 | 251231(조간) 데이터와 경쟁 정책보고서 발간.hwp |
| 156737404 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737404 | 198314113 | 198314112 | (농산업혁신정책관-과학기술정책과) 차세대 농생명 R&D 전략로드맵 수립  보도자료(12.31. 조간).hwp |
| 156737343 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737343 | 198313962 | 198313960 | 251230 (보도자료) 당정, 「보이스피싱 근절 종합대책」 추진상황 점검.hwp |
| 156737456 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737456 | 198320796 | 198320797 | 251230. 새해부터 달라지는 금융제도_FN.hwp |
| 156737379 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156737379 | 198314040 | 198314041 | 251230(보도자료) 당정, 「보이스피싱 근절 종합대책」 추진상황 점검.hwp |
| 156791393 | https://www.korea.kr/briefing/pressReleaseView.do?newsId=156791393 | 198599109 | (data/docs의 18번 HWPX) | (261127)보도자료-직원의_아이디어가_국민_불편_해소로···산림청_AI_혁신_가속화.hwp |

파일은 `{뉴스ID}.hwp` / `{뉴스ID}.hwpx`로 저장했고 원본 파일명은 `original_filenames.json`에 있습니다. 156737343·156737379는 제목·숫자가 같은 사실상 같은 보도자료입니다.
