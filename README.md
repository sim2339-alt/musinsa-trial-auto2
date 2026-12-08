# 👟 무신사 체험단 자동화 (`musinsa-trial-auto2`)

자택 PC에서 Playwright + 로컬 웹 조종판(`http://127.0.0.1:8766`)으로 무신사 체험단 목록을 불러오고, 응모 화면 구조(DOM·API) 수집 및 자동 응모를 수행하는 도구입니다.

> `musinsa-trial-auto` 최신 `main` 기반에 **엽2님 가족 기본값**을 적용한 저장소입니다.
> `config.json` 이 기본값이므로 별도 `--profile` 없이 바로 실행하면 엽2님 기준으로 필터링됩니다.

## 빠른 시작 (Windows)
1. `run.bat` 더블클릭 (Python 3·Playwright·Chromium 자동 확인/설치 후 조종판 실행)
2. 브라우저에서 `http://127.0.0.1:8766` 이 열리면 **[무신사 로그인 창 열기]** 로 로그인
3. **[진행 중 체험단 불러오기]** 로 현재 모집 중인 체험단과 경쟁률 확인
4. (최초 1회) **[🔍 응모 화면 구조 수집]** 을 누른 뒤 열린 브라우저에서 체험단 1건을 직접 신청하면 `dumps/` 폴더에 API·DOM 기록이 저장됩니다.

## 수집한 dumps 분석

```
python inspect_parser.py
python inspect_parser.py dumps/inspect_20261208_101500.json --top 3 --out dumps/report.md
```

- `dumps/inspect_*.json`(직접 수집)과 Chrome 개발자도구의 **HAR** 내보내기를 모두 읽습니다.
- POST/PUT/PATCH 요청을 URL·메서드·주요 헤더·바디 필드·응답 상태로 표로 뽑고,
  `preuser` · `apply/entry` · `event` 키워드와 `eventId`/`optionItemNo` 같은 바디 필드로 점수를 매겨 유력 후보를 위에 보여 줍니다.
- `main.py --list --out` 으로 만든 **체험단 목록 덤프**를 넣으면, 요청 덤프가 아니라는 안내와 함께 목록 표를 보여 줍니다.
- 쿠키·인증 헤더·토큰 값은 마스킹해서 출력합니다(원문 출력 없음).

## 자동 신청 (`--apply`)

```
python main.py --apply --event 51108 --size L                 # 드라이런(요청 명세만 출력)
python main.py --apply --event 51108 --size L --fetch-detail  # 상세 API에서 옵션 자동 확정
python main.py --apply --event 51108 --size L --fetch-detail --default-address   # 기본 배송지 자동
python main.py --apply --event 51108 --size L --detail dumps/event_51108.json --address-file address.json --send
python main.py --verify-api                                   # 신청 엔드포인트 존재 확인(GET만, 405면 정상)
```

- 기본은 **드라이런**입니다. `--send` 를 붙였을 때만 실제 POST 를 보냅니다(로그인 세션 필요).
- `--event` 는 체험단 ID, `--size` 는 신청 사이즈(예: `L`, `32`, `260`, `M`, `100`)입니다.
- `--detail` 로 이벤트 상세 JSON(`/preuser/api/v1/event/events/{id}` 응답)을 주면 `products[].optionItems[]` 에서
  사이즈에 맞는 `productOptionNo`(=`optionItems[].no`)·`productOption1`(컬러)·`productOption2`(사이즈)·`productUniqueId` 를 자동으로 채웁니다.
  `--fetch-detail` 은 상세를 직접 조회합니다.
- **배송지**: 개인정보라 코드/저장소에 넣지 않습니다. `address.example.json` 을 `address.json` 으로 복사해 채우거나(자동 인식, `.gitignore` 대상),
  `--default-address` 로 무신사 기본 배송지를 불러오세요. `--address-file <경로>` 로 다른 파일도 지정할 수 있습니다.
  콘솔·로그에는 전화번호·상세주소가 마스킹되어 출력됩니다.
- 신청 API는 **실측 확정**되었습니다: `POST https://www.musinsa.com/preuser/api/v1/registration`(13개 필드).
  근거·필드 의미·응답 형식은 [`docs/apply-api.md`](docs/apply-api.md).
- `--config config.yeob2.json` 또는 `--profile yeob2` 로 엽2님 기준 설정을 명시적으로 쓸 수도 있습니다(내용은 `config.json` 기본값과 동일).
- 기본 `config.json` 은 엽2님 가족 기준입니다 — 남성 상의 L / 하의 32·33 / 신발 260, 여성 상·하의 M·FREE / 신발 230, 키즈 4세·8세. 여성·키즈 의류는 허용하고 화장품(`BEAUTY`, 립스틱·틴트·세럼 등)만 제외합니다.
- 실패해도 스크린샷을 찍지 않고 **상태코드·응답 요약·HTML/JSON 오류 문구**만 로그로 남깁니다.
  실행 기록은 `logs/apply_YYYYMMDD.jsonl` 에도 남습니다.
- `config.json` 의 `apply` 항목에 신청 URL·헤더·바디 형식을 지정합니다. 무신사가 API를 바꾸면 `--verify-api` 가 404로 알려 줍니다.
- **신청 후 취소 불가**입니다. `--send` 는 목록을 눈으로 확인한 뒤 한 건씩 쓰세요.

