# 무신사 체험단 신청 API — 실측 명세 (2026-12-08)

무신사 체험단 웹(`www.musinsa.com/preuser`)의 프런트엔드 번들에서 추출한 **실제 신청 요청** 명세입니다.
추측이 아니라 사이트가 실제로 보내는 요청 그대로이며, 아래 근거로 확인했습니다.

## 0. 확인 방법(재현 가능)

| 단계 | 내용 |
|---|---|
| 1 | 체험단 앱 매니페스트 `https://static.msscdn.net/static/front-server/mss-frontend-preuser-web/_next/static/<build>/_buildManifest.js` 에서 페이지·청크 목록 확인 |
| 2 | 신청 페이지 청크 `.../chunks/pages/preuser/apply/[id]-520ee72c9024a341.js` 에서 `onApplyComplete` 의 `mutate({...})` 바디 추출 |
| 3 | API 정의 청크 `.../chunks/669-aa101da35abd2e19.js` 에서 `postRegistrationV1 = {path:"/preuser/api/v1/registration"}`, 서비스 baseURL(prod) `preuser:"https://www.musinsa.com"` 확인 |
| 4 | 이벤트 페이지 청크 `.../chunks/pages/preuser/events/[id]-e63d7bbd88088f66.js` 에서 옵션 3조각(`productOption1/2`, `productOptionNo`) 계산 로직 확인 |
| 5 | `GET https://www.musinsa.com/preuser/api/v1/registration` → **405 Method Not Allowed** (경로는 존재, POST 전용). 404가 아님 |

## 1. 신청 (POST)

```
POST https://www.musinsa.com/preuser/api/v1/registration
Accept: application/json
Content-Type: application/json
Origin: https://www.musinsa.com
Referer: https://www.musinsa.com/preuser/apply/{eventId}
(인증: 무신사 로그인 쿠키, 브라우저와 동일한 세션)
```

### 요청 바디 (13개 필드, 실제 코드 그대로)

```json
{
  "eventId": 51108,
  "productUniqueId": "4604792",
  "productName": "(기모 or 논기모) 플레어 스웻 팬츠 [멜란지그레이]",
  "productOption1": "A. 멜란지그레이",
  "productOption2": "L",
  "productOptionNo": 27678822,
  "deliveryId": "1234567",
  "receiver": "수령인",
  "phoneNumber": "01000000000",
  "zipcode": "12345",
  "address1": "도로명주소",
  "address2": "상세주소",
  "deliveryMessage": "문 앞에 놓아주세요"
}
```

- `eventId`, `productOptionNo` 는 **숫자**(프런트엔드도 `Number()`/숫자 그대로 전송).
- 나머지는 문자열. `deliveryId` 는 주소 ID를 **문자열**로(`String(m?.id ?? "")`).
- `deliveryMessage` 는 미입력 시 빈 문자열.

### 필드가 만들어지는 규칙 (상세 JSON 기준)

상세: `GET https://www.musinsa.com/preuser/api/v1/event/events/{eventId}` → `{"data":{...}}`

| 바디 필드 | 출처 |
|---|---|
| `eventId` | 상세 `data.eventId` |
| `productUniqueId` | 선택한 상품 `data.products[i].uniqueId` |
| `productName` | 선택한 상품 `data.products[i].name` |
| `productOption1` | 옵션 1번 축 값 `optionValues[0].name` (보통 컬러) |
| `productOption2` | 옵션 2번 축 값 `optionValues[1].name` (보통 사이즈) |
| `productOptionNo` | `optionItems` 중 `managedCode` 가 `"옵션1^옵션2"`(대소문자 무시)와 같은 항목의 `no` |

예: 51108 이벤트, 컬러 `A. 멜란지그레이` + 사이즈 `L` → `managedCode "A. 멜란지그레이^L"` → `productOptionNo 27678822`.

프런트엔드는 이 값들을 `localStorage["PREUSER-EVENT-OPTION-DATA"]` 에 넣고 `/preuser/apply/{eventId}` 페이지로 이동한 뒤, 그 페이지에서 위 POST 를 보냅니다.

### 응답

- 성공: 2xx. 화면에는 `신청이 완료되었습니다` 다이얼로그 + 당첨자 발표일 안내가 뜹니다.
- 실패: 오류 응답의 `data.userMessage` 를 그대로 `alert()` 로 보여줍니다(예: 이미 신청/모집 마감/회원 레벨 부족). 이 프로그램은 `userMessage`·`message` 를 읽어 로그에 남깁니다.

## 2. 함께 쓰는 조회 API (모두 GET, 비로그인 조회 가능)

| 용도 | 요청 |
|---|---|
| 목록 | `GET /preuser/api/v1/event/events?page=0&size=100` → `{"data":{"content":[...],"hasNext":bool}}` |
| 상세 | `GET /preuser/api/v1/event/events/{eventId}` → `{"data":{..., "products":[{...,"optionItems":[...]}], "registrationPolicy":{"minimumMemberLevel":2}, "isRegistration":false, "version":2}}` |
| 신청 내역 | `GET /preuser/api/v1/activity-history` (+ `/count`, `/registrations/{registrationId}`) |
| 필터/브랜드 | `GET /preuser/api/v1/event/filters`, `/preuser/api/v1/brands` |

옵션 항목 구조:

```json
{"no": 27678822, "managedCode": "A. 멜란지그레이^L",
 "optionValues": [{"no": 21232397, "name": "A. 멜란지그레이", "code": "A. 멜란지그레이", "optionName": "컬러"},
                  {"no": 16367733, "name": "L", "code": "L", "optionName": "사이즈"}],
 "outOfStock": false, "activated": true, "isDeleted": false}
```

## 3. 배송지

신청 바디의 배송지 6개 필드는 무신사 계정의 배송지에서 옵니다. 웹은 주문서비스에서 기본/선택 배송지를 읽습니다.

```
GET https://order.musinsa.com/order-service/my/addresses/getMemberAddresses   (로그인 쿠키 필요)
```

- 기본 배송지 자동 사용: `python main.py --apply ... --default-address`
- 직접 지정: 저장소 루트에 `address.json` 을 만들어 값 입력(`address.example.json` 복사). **`address.json` 은 `.gitignore` 대상이라 커밋되지 않습니다.**

## 4. 주의사항

- **접수 후 취소 불가**: 모집 마감 전이라도 신청 취소가 되지 않습니다. `--send` 는 한 건씩 확인하며 쓰세요.
- **자격**: 이벤트마다 `registrationPolicy.minimumMemberLevel`(예: 2) 이상 회원만 신청 가능. 상세에 `isRegistration: true` 면 이미 신청한 이벤트입니다.
- **차단**: 데이터센터 IP에서는 Cloudflare가 `www.musinsa.com/preuser/*` 를 403으로 막는 경우가 있습니다(로그인한 자택 PC에서는 정상). 이때는 조회도 실패하며, 앱은 이를 "차단/네트워크" 로 안내합니다.
- 쿠키·토큰·개인정보는 절대 커밋하지 않습니다(`musinsa_state.json`, `address.json`, `accounts.txt`, `logs/`, `dumps/` 모두 제외).
