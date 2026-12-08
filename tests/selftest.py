import io
import json
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import inspect_parser  # noqa: E402
import main as m  # noqa: E402
import web_ui  # noqa: E402


EVENT_DETAIL = {
    "data": {
        "eventId": 51108,
        "name": "놈브레 플레어 스웻 팬츠 체험단 5명 모집",
        "state": "OPEN",
        "registrationPolicy": {"minimumMemberLevel": 2},
        "products": [
            {
                "productId": 79160,
                "uniqueId": "4604792",
                "name": "(기모 or 논기모) 플레어 스웻 팬츠 [멜란지그레이]",
                "isRepresentative": True,
                "optionItems": [
                    {
                        "no": 27678820,
                        "managedCode": "A. 멜란지그레이^S",
                        "optionValues": [
                            {"name": "A. 멜란지그레이", "code": "A. 멜란지그레이", "optionName": "컬러"},
                            {"name": "S", "code": "S", "optionName": "사이즈"},
                        ],
                        "outOfStock": False,
                    },
                    {
                        "no": 27678822,
                        "managedCode": "A. 멜란지그레이^L",
                        "optionValues": [
                            {"name": "A. 멜란지그레이", "code": "A. 멜란지그레이", "optionName": "컬러"},
                            {"name": "L", "code": "L", "optionName": "사이즈"},
                        ],
                        "outOfStock": False,
                    },
                    {
                        "no": 27678823,
                        "managedCode": "A. 멜란지그레이^XL",
                        "optionValues": [
                            {"name": "A. 멜란지그레이", "code": "A. 멜란지그레이", "optionName": "컬러"},
                            {"name": "XL", "code": "XL", "optionName": "사이즈"},
                        ],
                        "outOfStock": True,
                    },
                    {
                        "no": 27700001,
                        "managedCode": "아동^100",
                        "optionValues": [
                            {"name": "아동", "code": "아동", "optionName": "컬러"},
                            {"name": "100", "code": "100", "optionName": "사이즈"},
                        ],
                        "outOfStock": False,
                    },
                ],
            }
        ],
    }
}


def _write_dump(directory: Path) -> Path:
    payload = {
        "captured_at": "2026-12-08T10:00:00",
        "network_logs": [
            {"ts": "t", "method": "GET", "url": "https://www.musinsa.com/preuser/events/51108"},
            {
                "ts": "t",
                "method": "POST",
                "url": "https://www.musinsa.com/preuser/events/51108/apply",
                "headers": {
                    "Content-Type": "application/json",
                    "Cookie": "ms_login=SECRETCOOKIEVALUE",
                    "Origin": "https://www.musinsa.com",
                },
                "post_data": json.dumps(
                    {"eventId": 51108, "productId": 79160, "optionItemNo": 27678822},
                    ensure_ascii=False,
                ),
            },
            {
                "ts": "t",
                "method": "POST",
                "url": "https://analytics.google.com/collect",
                "post_data": "v=1&tid=G-XXXX",
            },
            {
                "ts": "t",
                "type": "response",
                "status": 200,
                "url": "https://www.musinsa.com/preuser/events/51108/apply",
                "body": '{"data":{"result":"OK"}}',
            },
        ],
        "dom_snapshots": [
            {
                "url": "https://www.musinsa.com/preuser/events/51108",
                "elements": [
                    {"tag": "button", "text": "신청하기"},
                    {"tag": "select", "text": "사이즈 선택"},
                ],
            }
        ],
    }
    path = directory / "inspect_20261208_100000.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class Selftest(unittest.TestCase):
    def test_config_loads(self):
        cfg = m.load_config()
        self.assertIn("preferred_sizes", cfg)
        self.assertIn("deny_keywords", cfg)

    def test_default_config_is_yeob2_profile(self):
        """기본 config.json 이 엽2님 가족 기준인지 확인한다."""
        cfg = m.load_config()
        self.assertEqual(cfg["size_rules"]["men"]["shoes"], ["260"])
        self.assertEqual(cfg["size_rules"]["men"]["top"], ["L"])
        # 여성·키즈 의류는 허용, 화장품만 제외
        for allowed in ("여성", "우먼즈", "키즈"):
            self.assertNotIn(allowed, cfg["deny_keywords"])
        self.assertIn("립스틱", cfg["deny_keywords"])
        self.assertEqual(cfg["deny_categories"], ["BEAUTY"])
        # apply 명세는 실측 확정값(POST /preuser/api/v1/registration)
        self.assertEqual(
            cfg["apply"]["endpoint_template"],
            "https://www.musinsa.com/preuser/api/v1/registration",
        )
        self.assertEqual(cfg["apply"]["method"], "POST")
        self.assertIn("productOptionNo", cfg["apply"]["body_template"])
        self.assertEqual(cfg["apply"]["int_fields"], ["eventId", "productOptionNo"])

    def test_fetch_events_filtering(self):
        fake_page = {
            "data": {
                "hasNext": False,
                "content": [
                    {
                        "id": 1001,
                        "state": "OPEN",
                        "name": "남성 울 니트 체험단 5명 모집",
                        "brand": {"name": "무신사 스탠다드"},
                        "startDate": "2026-12-01",
                        "endDate": "2026-12-07",
                        "recruitmentCount": 5,
                        "applicantsCount": 50,
                        "mainImage": "https://example.com/a.jpg",
                    },
                    {
                        "id": 1002,
                        "state": "OPEN",
                        "name": "립스틱 틴트 체험단 5명 모집",
                        "brand": {"name": "효지"},
                        "startDate": "2026-12-01",
                        "endDate": "2026-12-07",
                        "recruitmentCount": 5,
                        "applicantsCount": 100,
                        "mainImage": "https://example.com/b.jpg",
                    },
                ],
            }
        }
        with patch.object(m, "_fetch_json_direct", return_value=fake_page):
            items = m.fetch_preuser_events(max_pages=1, use_browser_fallback=False)
        self.assertEqual(len(items), 2)
        self.assertIsNone(items[0]["excluded_reason"])
        self.assertEqual(items[1]["excluded_reason"], "립스틱")
        self.assertEqual(items[0]["ratio"], 10.0)
        # 기본 config.json 은 엽2님 가족 기준(남성 상의 L)으로 동작한다
        self.assertEqual(items[0]["suggested_size"], "L")

    def test_size_rules(self):
        import sizes

        cfg = m.load_config()
        rules = cfg.get("size_rules")
        self.assertTrue(rules)  # config.json 에 사이즈 규칙이 있어야 함

        men = sizes.suggest("남성 오버핏 맨투맨", "무신사 스탠다드", rules)
        self.assertEqual((men["target"], men["size"]), ("men", "L"))
        men_shoes = sizes.suggest("남성 스니커즈", "아키클래식", rules)
        self.assertEqual(men_shoes["size"], "260")
        men_bottom = sizes.suggest("남성 와이드 데님 팬츠", "디키즈", rules)
        self.assertEqual(men_bottom["size"], "32 / 33")

        women = sizes.suggest("우먼즈 크롭 니트", "효지", rules)
        self.assertEqual((women["target"], women["size"]), ("women", "M / FREE"))
        women_shoes = sizes.suggest("여성 스트랩 부츠", "무신사 스탠다드", rules)
        self.assertEqual(women_shoes["size"], "230")

        kids = sizes.suggest("아동운동화 [블랙]", "지프 슈즈", rules)
        self.assertEqual(kids["target"], "kids")
        self.assertIn("4세", kids["size"])
        kids_top = sizes.suggest("키즈 기모 맨투맨", "피아네르 키즈", rules)
        self.assertEqual(kids_top["size"], "100(4세) / 120(8세)")

        false_friend = sizes.suggest("디키즈 카고 팬츠", "", rules)
        self.assertNotEqual(false_friend["target"], "kids")

        unknown = sizes.suggest("코지 플리스 집업 니트", "더니트컴퍼니", rules)
        self.assertTrue(unknown["assumed"])
        self.assertEqual(unknown["target"], "men")

    def test_web_ui_html_present(self):
        self.assertIn("무신사 체험단 조종판", web_ui.HTML_PAGE)
        self.assertIn("/api/inspect", web_ui.HTML_PAGE)

    # ------------------------------------------------------------------
    # inspect_parser (dumps 분석)
    # ------------------------------------------------------------------
    def test_inspect_parser_ranks_apply_request_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_dump(Path(tmp))
            candidates, warnings = inspect_parser.collect_candidates([path])
            self.assertEqual(warnings, [])
            self.assertTrue(candidates)
            top = candidates[0]
            self.assertTrue(top["url"].endswith("/preuser/events/51108/apply"))
            self.assertEqual(top["status"], 200)
            self.assertIn("optionItemNo", json.dumps(top["fields"], ensure_ascii=False))
            # 분석 모니터링 요청은 감점되어 뒤로 밀린다
            self.assertIn("analytics", candidates[-1]["url"])
            self.assertLess(candidates[-1]["score"], top["score"])

            markdown = inspect_parser.render_markdown(candidates, [path], warnings, top=2)
            self.assertIn("유력 후보 Top", markdown)
            self.assertIn("preuser/events/51108/apply", markdown)
            self.assertIn("Content-Type", markdown)
            self.assertIn("DOM 힌트", markdown)
            self.assertIn("신청하기", markdown)
            # 민감한 값은 마스킹되어 표에 남지 않는다
            self.assertNotIn("SECRETCOOKIEVALUE", markdown)
            self.assertIn("***", markdown)

    def test_inspect_parser_reads_har_and_form_body(self):
        har = {
            "log": {
                "entries": [
                    {
                        "request": {
                            "method": "POST",
                            "url": "https://www.musinsa.com/preuser/events/50377/entry",
                            "headers": [{"name": "Content-Type", "value": "application/x-www-form-urlencoded"}],
                            "postData": {"mimeType": "application/x-www-form-urlencoded", "text": "eventId=50377&optionItemNo=33490569"},
                        },
                        "response": {"status": 201, "content": {"text": "{\"ok\":true}"}},
                    }
                ]
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "har.json"
            path.write_text(json.dumps(har), encoding="utf-8")
            candidates, _ = inspect_parser.collect_candidates([path])
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["status"], 201)
        self.assertEqual(candidates[0]["fields"]["optionItemNo"], "33490569")
        self.assertIn("optionItemNo", json.dumps(candidates[0]["fields"]))

    def test_inspect_parser_without_files_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(inspect_parser.main(["--dir", tmp]), 2)
        self.assertIn("덤프 파일이 없습니다", err.getvalue())

    # ------------------------------------------------------------------
    # --apply 뼈대
    # ------------------------------------------------------------------
    def test_apply_arg_validation(self):
        self.assertEqual(m.validate_apply_args(51108, "L"), [])
        self.assertTrue(m.validate_apply_args("abc", "L"))
        self.assertTrue(m.validate_apply_args(None, "L"))
        self.assertTrue(m.validate_apply_args(0, "L"))
        self.assertTrue(m.validate_apply_args(51108, ""))
        self.assertTrue(m.validate_apply_args(51108, None))

        args = m.build_parser().parse_args(["--apply", "--event", "51108", "--size", "L"])
        self.assertTrue(args.apply)
        self.assertEqual(args.event, "51108")
        self.assertFalse(args.send)  # 기본은 드라이런

    def test_resolve_option_picks_size(self):
        option = m.resolve_option(EVENT_DETAIL, "L")
        self.assertEqual(option["option_item_no"], 27678822)
        self.assertEqual(option["product_id"], 79160)
        self.assertEqual(option["unique_id"], "4604792")
        # 신청 바디는 옵션을 3조각으로 나눠 보낸다
        self.assertEqual(option["option1"], "A. 멜란지그레이")
        self.assertEqual(option["option2"], "L")
        self.assertEqual(option["managed_code"], "A. 멜란지그레이^L")
        self.assertIn("플레어 스웻 팬츠", option["product_name"])
        self.assertEqual(m.resolve_option(EVENT_DETAIL, " xl ")["option_item_no"], 27678823)
        self.assertTrue(m.resolve_option(EVENT_DETAIL, "XL")["out_of_stock"])
        # 요청값이 더 자세할 때만 부분 일치 (100(4세) → 100)
        self.assertEqual(m.resolve_option(EVENT_DETAIL, "100(4세)")["option_item_no"], 27700001)
        with self.assertRaises(ValueError) as ctx:
            m.resolve_option(EVENT_DETAIL, "XXXL")
        self.assertIn("선택 가능", str(ctx.exception))

    def test_resolve_option_prefers_representative_product(self):
        detail = {
            "data": {
                "products": [
                    {
                        "productId": 2002,
                        "isRepresentative": False,
                        "optionItems": [
                            {"no": 111, "optionValues": [{"name": "L", "code": "L", "optionName": "사이즈"}]}
                        ],
                    },
                    {
                        "productId": 1001,
                        "isRepresentative": True,
                        "optionItems": [
                            {"no": 222, "optionValues": [{"name": "L", "code": "L", "optionName": "사이즈"}]}
                        ],
                    },
                ]
            }
        }
        option = m.resolve_option(detail, "L")
        self.assertEqual((option["product_id"], option["option_item_no"]), (1001, 222))

    def test_build_apply_request(self):
        address = {
            "delivery_id": "1234567",
            "receiver": "홍길동",
            "phone_number": "01000000000",
            "zipcode": "12345",
            "address1": "서울시 어딘가",
            "address2": "101동 1001호",
            "delivery_message": "문 앞",
        }
        req = m.build_apply_request(51108, "L", detail=EVENT_DETAIL, address=address)
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["url"], "https://www.musinsa.com/preuser/api/v1/registration")
        self.assertTrue(req["ready"])
        self.assertIsNone(req["error"])
        body = req["json"]
        # 13개 필드가 실제 명세 그대로 채워진다
        self.assertEqual(
            set(body),
            {"eventId", "productUniqueId", "productName", "productOption1", "productOption2",
             "productOptionNo", "deliveryId", "receiver", "phoneNumber", "zipcode",
             "address1", "address2", "deliveryMessage"},
        )
        self.assertEqual(body["eventId"], 51108)  # 숫자여야 함
        self.assertIsInstance(body["eventId"], int)
        self.assertEqual(body["productOptionNo"], 27678822)
        self.assertIsInstance(body["productOptionNo"], int)
        self.assertEqual(body["productOption1"], "A. 멜란지그레이")
        self.assertEqual(body["productOption2"], "L")
        self.assertEqual(body["productUniqueId"], "4604792")
        self.assertEqual(body["deliveryId"], "1234567")
        self.assertEqual(req["headers"]["Referer"], "https://www.musinsa.com/preuser/apply/51108")

        # 배송지가 없으면 ready 가 아니고 무엇이 빠졌는지 알려준다
        partial = m.build_apply_request(51108, "L", detail=EVENT_DETAIL)
        self.assertFalse(partial["ready"])
        self.assertIn("deliveryId", json.dumps(partial["json"]))
        self.assertTrue(any("배송지" in item for item in partial["missing"]))

        no_detail = m.build_apply_request(51108, "L", address=address)
        self.assertFalse(no_detail["ready"])
        self.assertTrue(any("옵션" in item for item in no_detail["missing"]))

        wrong = m.build_apply_request(51108, "XXXL", detail=EVENT_DETAIL, address=address)
        self.assertFalse(wrong["ready"])
        self.assertIn("선택 가능", wrong["error"])

    def test_apply_dry_run_sends_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            detail_path = Path(tmp) / "event_51108.json"
            detail_path.write_text(json.dumps(EVENT_DETAIL, ensure_ascii=False), encoding="utf-8")
            address_path = Path(tmp) / "address.json"
            address_path.write_text(
                json.dumps({"deliveryId": "1234567", "receiver": "홍길동",
                            "phoneNumber": "01000000000", "zipcode": "12345",
                            "address1": "서울시 어딘가", "address2": "101동"}, ensure_ascii=False),
                encoding="utf-8",
            )
            buffer = io.StringIO()
            with patch.object(m, "_append_apply_log", lambda record: None), \
                    patch.object(m, "_post_with_session", side_effect=AssertionError("전송 금지")), \
                    redirect_stdout(buffer):
                code = m.main(["--apply", "--event", "51108", "--size", "L",
                               "--detail", str(detail_path),
                               "--address-file", str(address_path)])
        output = buffer.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("드라이런", output)
        self.assertIn("productOptionNo", output)
        self.assertIn("27678822", output)
        self.assertIn("/preuser/api/v1/registration", output)
        # 개인정보는 로그·콘솔에 그대로 남기지 않는다
        self.assertNotIn("01000000000", output)

    def test_apply_bad_inputs_return_2(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(m.main(["--apply", "--event", "abc", "--size", "L"]), 2)
            self.assertEqual(m.main(["--apply", "--event", "51108"]), 2)
            self.assertEqual(m.main(["--apply"]), 2)
        self.assertIn("입력 오류", buffer.getvalue())
        self.assertIn("--event 값이 필요합니다", buffer.getvalue())

    def test_apply_refuses_unresolved_size_on_send(self):
        buffer = io.StringIO()
        with patch.object(m, "_append_apply_log", lambda record: None), \
                patch.object(m, "_post_with_session", side_effect=AssertionError("전송 금지")), \
                redirect_stdout(buffer):
            code = m.run_apply(51108, "L", send=True, config_path=None)
        self.assertEqual(code, 2)
        self.assertIn("전송을 중단", buffer.getvalue())

    def test_apply_profile_config_loading(self):
        cfg = m.load_config(m.resolve_config_path(None, "yeob2"))
        self.assertEqual(cfg["size_rules"]["men"]["shoes"], ["260"])
        # 프로필 파일에도 실측 신청 명세가 들어 있어야 한다
        self.assertEqual(
            cfg["apply"]["endpoint_template"],
            "https://www.musinsa.com/preuser/api/v1/registration",
        )
        self.assertIn("productOption1", cfg["apply"]["body_template"])

    # ------------------------------------------------------------------
    # 배송지·엔드포인트 검증·목록 덤프 식별
    # ------------------------------------------------------------------
    def test_address_aliases_from_api_response(self):
        payload = {
            "data": [
                {"id": 9001, "name": "집", "mobile": "01011112222", "zipcode": "12345",
                 "address1": "서울시", "address2": "101동", "isDefault": False},
                {"id": 9002, "name": "회사", "mobile": "01033334444", "zipcode": "54321",
                 "address1": "부산시", "address2": "2층", "isDefault": True},
            ]
        }
        picked = m._pick_default_address(payload)
        self.assertEqual(picked["delivery_id"], "9002")  # 기본 배송지 우선
        self.assertEqual(picked["receiver"], "회사")
        self.assertEqual(picked["phone_number"], "01033334444")
        self.assertEqual(m._pick_default_address({"data": []}), {})
        self.assertEqual(m._pick_default_address(None), {})

    def test_load_address_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "address.json"
            path.write_text(json.dumps({"deliveryId": "777", "receiver": "홍길동",
                                        "phoneNumber": "01000000000", "zipcode": "00000",
                                        "address1": "a", "address2": "b"}, ensure_ascii=False),
                            encoding="utf-8")
            address = m.load_address({}, address_path=path)
        self.assertEqual(address["delivery_id"], "777")
        self.assertEqual(address["receiver"], "홍길동")

    def test_mask_body_hides_personal_data(self):
        body = {"phoneNumber": "01000000000", "receiver": "홍길동", "address1": "서울시 강남구",
                "address2": "101동 1001호", "eventId": 51108}
        masked = m._mask_body(body)
        self.assertNotIn("01000000000", json.dumps(masked, ensure_ascii=False))
        self.assertNotIn("101동 1001호", json.dumps(masked, ensure_ascii=False))
        self.assertEqual(masked["eventId"], 51108)

    def test_verify_endpoint_detects_post_only_route(self):
        class FakeResponse:
            def __init__(self, status):
                self.status = status

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with patch.object(m.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(
                "u", 405, "Method Not Allowed", {}, None)):
            result = m.verify_apply_endpoint({})
        self.assertEqual(result["status"], 405)
        self.assertTrue(result["ok"])
        self.assertEqual(result["url"], "https://www.musinsa.com/preuser/api/v1/registration")

        with patch.object(m.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(
                "u", 404, "Not Found", {}, None)):
            self.assertFalse(m.verify_apply_endpoint({})["ok"])

    def test_inspect_parser_flags_campaign_list_dump(self):
        campaigns = [
            {"id": 51108, "name": "놈브레 팬츠 체험단 5명 모집", "brand": "놈브레",
             "startDate": "2026-12-08", "recruitmentCount": 5, "applicantsCount": 744,
             "target": "men", "suggested_size": "32 / 33"},
            {"id": 51106, "name": "네거티브쓰리 슈 체험단 5명 모집", "brand": "네거티브쓰리",
             "startDate": "2026-12-08", "recruitmentCount": 5, "applicantsCount": 1899},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "musinsa_dump.json"
            path.write_text(json.dumps(campaigns, ensure_ascii=False), encoding="utf-8")
            detected = inspect_parser.detect_campaign_dump(path)
            self.assertEqual(len(detected), 2)
            candidates, warnings = inspect_parser.collect_candidates([path])
            self.assertEqual(candidates, [])
            markdown = inspect_parser.render_markdown(
                candidates, [path], warnings, campaigns=[(path, detected)]
            )
        self.assertIn("신청 요청 덤프가 아닙니다", markdown)
        self.assertIn("51108", markdown)
        self.assertIn("/preuser/api/v1/registration", markdown)

    def test_slim_response_reports_error_text(self):
        info = m._slim_response(
            "<html><body><p>이미 신청한 체험단입니다.</p></body></html>", "text/html"
        )
        self.assertIn("이미 신청", info["error_hint"])
        self.assertNotIn("<p>", info["text"])

        info_json = m._slim_response('{"message":"모집이 마감되었습니다"}', "application/json")
        self.assertIn("마감", info_json["error_hint"])


if __name__ == "__main__":
    unittest.main()
