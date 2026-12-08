import argparse
import copy
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "musinsa_state.json"
PROFILE_DIR = BASE_DIR / "musinsa_profile"
DUMPS_DIR = BASE_DIR / "dumps"
ACCOUNTS_PATH = BASE_DIR / "accounts.txt"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


try:  # 사이즈 규칙 모듈 (없어도 예전처럼 동작)
    import sizes as size_rule_mod
except Exception:  # pragma: no cover
    size_rule_mod = None


def _suggest_size(name: str, brand: str, rules: dict | None) -> dict:
    if size_rule_mod is None:
        return {"target": "", "category": "", "size": "", "assumed": False}
    try:
        return size_rule_mod.suggest(name, brand, rules)
    except Exception:
        return {"target": "", "category": "", "size": "", "assumed": False}


# 자동 신청 요청 기본값. config.json(config.yeob2.json 등)의 "apply" 항목으로 덮어쓸 수 있다.
#
# 2026-12-08 실측 확정: 무신사 체험단 웹 프런트엔드 번들에서 추출한 실제 신청 명세.
#  - POST https://www.musinsa.com/preuser/api/v1/registration   (같은 URL GET → 405, 경로 존재 확인)
#  - 근거 번들: static.msscdn.net/static/front-server/mss-frontend-preuser-web/_next/static/chunks/
#              669-*.js (postRegistrationV1, preuser baseURL) · pages/preuser/apply/[id]-*.js (요청 바디)
#  - 상세/목록도 같은 API: /preuser/api/v1/event/events[/{eventId}]
# 자세한 근거와 필드 의미는 docs/apply-api.md 참고.
DEFAULT_APPLY = {
    "method": "POST",
    "endpoint_template": "https://www.musinsa.com/preuser/api/v1/registration",
    "detail_url_template": "https://www.musinsa.com/preuser/api/v1/event/events/{event_id}",
    "list_url_template": (
        "https://www.musinsa.com/preuser/api/v1/event/events?page={page}&size={size}"
    ),
    "headers": {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": "https://www.musinsa.com",
        "Referer": "https://www.musinsa.com/preuser/apply/{event_id}",
    },
    "body_template": {
        "eventId": "{event_id}",
        "productUniqueId": "{unique_id}",
        "productName": "{product_name}",
        "productOption1": "{option1}",
        "productOption2": "{option2}",
        "productOptionNo": "{option_item_no}",
        "deliveryId": "{delivery_id}",
        "receiver": "{receiver}",
        "phoneNumber": "{phone_number}",
        "zipcode": "{zipcode}",
        "address1": "{address1}",
        "address2": "{address2}",
        "deliveryMessage": "{delivery_message}",
    },
    # 이 필드는 JSON 숫자로 보내야 한다(웹 프런트엔드도 Number()/number 로 보냄).
    "int_fields": ["eventId", "productOptionNo"],
    # 배송지는 개인정보이므로 코드에 넣지 않는다. address.json 또는 --default-address 로 채운다.
    "address": {
        "file": "address.json",
        "endpoint": (
            "https://order.musinsa.com/order-service/my/addresses/getMemberAddresses"
        ),
        "defaults": {},
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """dict 안쪽까지 합친다(설정 파일에 일부 항목만 있어도 기본값이 살아남게)."""
    merged = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def resolve_config_path(config_path: str | os.PathLike | None = None,
                        profile: str | None = None) -> Path:
    """--config 경로 또는 --profile 이름(config.<profile>.json)을 실제 경로로 바꾼다."""
    if config_path:
        return Path(config_path)
    if profile:
        return BASE_DIR / f"config.{profile}.json"
    return CONFIG_PATH


def load_config(path: str | os.PathLike | None = None) -> dict:
    defaults = {
        "deny_categories": ["BEAUTY"],
        "deny_keywords": [],
        "preferred_sizes": ["L", "XL", "100", "105", "32", "33", "34", "FREE", "F"],
        "max_ratio": 0,
        "apply": copy.deepcopy(DEFAULT_APPLY),
    }
    config_file = Path(path) if path else CONFIG_PATH
    if config_file.exists():
        try:
            data = json.loads(config_file.read_text(encoding="utf-8"))
            defaults = _deep_merge(
                defaults, {k: v for k, v in data.items() if not k.startswith("_")}
            )
        except Exception:
            pass
    return defaults


def load_accounts() -> list[str]:
    if not ACCOUNTS_PATH.exists():
        return []
    lines = []
    for raw in ACCOUNTS_PATH.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            lines.append(s)
    return lines


def get_login_status() -> dict:
    if not STATE_PATH.exists():
        return {"logged_in": False, "cookies": 0}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        cookies = data.get("cookies", [])
        musinsa_cookies = [
            c for c in cookies if "musinsa.com" in c.get("domain", "")
        ]
        has_auth = any(
            c.get("name", "").lower() in {"musinsa_uid", "atk", "rtk", "ms_login", "session"}
            or "auth" in c.get("name", "").lower()
            or "token" in c.get("name", "").lower()
            for c in musinsa_cookies
        )
        return {
            "logged_in": len(musinsa_cookies) > 0 and has_auth or len(musinsa_cookies) >= 5,
            "cookies": len(musinsa_cookies),
        }
    except Exception:
        return {"logged_in": False, "cookies": 0}


def _launch_context(p, headless: bool = False, mobile: bool = False):
    launch_kwargs = {
        "headless": headless,
        "ignore_default_args": ["--enable-automation"],
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    try:
        browser = p.chromium.launch(channel="chrome", **launch_kwargs)
    except Exception:
        browser = p.chromium.launch(**launch_kwargs)
    if mobile:
        kwargs = {
            "locale": "ko-KR",
            "timezone_id": "Asia/Seoul",
            "viewport": {"width": 412, "height": 915},
            "is_mobile": True,
            "has_touch": True,
            "user_agent": (
                "Mozilla/5.0 (Linux; Android 14; SM-S928N Build/UP1A.231005.007; wv) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
                "Chrome/131.0.0.0 Mobile Safari/537.36 MusinsaApp/5.0"
            ),
        }
    else:
        kwargs = {
            "locale": "ko-KR",
            "timezone_id": "Asia/Seoul",
            "viewport": {"width": 1280, "height": 900},
        }
    if STATE_PATH.exists():
        kwargs["storage_state"] = str(STATE_PATH)
    ctx = browser.new_context(**kwargs)
    ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
    orig_close = ctx.close

    def _close_both():
        try:
            orig_close()
        finally:
            try:
                browser.close()
            except Exception:
                pass

    ctx.close = _close_both
    return ctx


def run_login(login_id: str | None = None, timeout_sec: int = 300) -> dict:
    from playwright.sync_api import sync_playwright

    print("[로그인] 무신사 로그인 창을 엽니다...", flush=True)
    with sync_playwright() as p:
        ctx = _launch_context(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.musinsa.com/mypage", wait_until="domcontentloaded")
        time.sleep(2)
        if login_id:
            try:
                id_box = page.locator("input[type='text'], input[name*='id'], input[placeholder*='이메일'], input[placeholder*='통합계정']").first
                if id_box.is_visible(timeout=3000):
                    id_box.fill(login_id)
            except Exception:
                pass
        print("[로그인] 브라우저에서 로그인을 완료해 주세요. (로그인 완료 후 창을 닫아도 저장됩니다)", flush=True)
        start = time.time()
        logged_in = False
        while time.time() - start < timeout_sec:
            if page.is_closed():
                break
            try:
                cur_url = page.url
                if "member.one.musinsa.com" not in cur_url and "musinsa.com" in cur_url:
                    has_logout = page.evaluate(
                        """() => {
                            const t = document.body ? document.body.innerText : '';
                            return t.includes('로그아웃') || !!document.querySelector('a[href*="logout"], button[aria-label*="로그아웃"]');
                        }"""
                    )
                    if has_logout:
                        logged_in = True
                        print("[로그인] 로그인 확인됨! 2초 뒤 저장하고 닫습니다.", flush=True)
                        time.sleep(2)
                        break
            except Exception:
                pass
            time.sleep(1)
        try:
            ctx.storage_state(path=str(STATE_PATH))
        except Exception:
            pass
        ctx.close()
    print(f"[로그인] 완료 (상태: {'성공' if logged_in else '창 닫힘'})", flush=True)
    return {"logged_in": logged_in}


def _fetch_json_direct(url: str) -> dict | None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def fetch_preuser_events(max_pages: int = 5, use_browser_fallback: bool = True,
                         config_path: str | os.PathLike | None = None) -> list[dict]:
    cfg = load_config(config_path)
    deny_kw = [k.lower() for k in cfg.get("deny_keywords", [])]
    all_items: list[dict] = []

    # 1) 직접 JSON 요청 시도 (2026-12-08 실측: /preuser/api/v1/event/events)
    apply_cfg = _deep_merge(DEFAULT_APPLY, cfg.get("apply") or {})
    list_template = apply_cfg.get("list_url_template") or DEFAULT_APPLY["list_url_template"]
    direct_ok = True
    for page_idx in range(max_pages):
        url = _fill(list_template, {"page": page_idx, "size": 100})
        data = _fetch_json_direct(url)
        if data is None:
            direct_ok = False
            break
        block = data.get("data", {})
        items = block.get("content", [])
        all_items.extend(items)
        if not block.get("hasNext"):
            break

    # 2) Cloudflare 403 시 실제 Chrome으로 챌린지 통과 후 읽기
    if not direct_ok and use_browser_fallback:
        from playwright.sync_api import sync_playwright

        print("[목록] Chrome 창을 열어 무신사 체험단 목록을 불러옵니다...", flush=True)
        all_items = []
        captured_pages: dict[int, dict] = {}
        captured_api_base: list[str] = []

        with sync_playwright() as p:
            ctx = _launch_context(p, headless=False)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def _on_response(resp):
                try:
                    u = resp.url
                    ct = (resp.headers.get("content-type") or "").lower()
                    if "json" in ct and "preuser" in u and resp.status == 200:
                        data = resp.json()
                        if isinstance(data, dict) and isinstance((data.get("data") or {}).get("content"), list):
                            captured_pages[0] = data
                            if not captured_api_base:
                                captured_api_base.append(u)
                except Exception:
                    pass

            page.on("response", _on_response)
            try:
                page.bring_to_front()
            except Exception:
                pass

            print("[목록] 열린 Chrome 창에 '사람인지 확인' 체크박스가 뜨면 직접 한 번 클릭해 주세요.", flush=True)
            page.goto("https://www.musinsa.com/preuser/main?page=0&size=50&gf=A", wait_until="domcontentloaded")
            try:
                page.bring_to_front()
            except Exception:
                pass

            first_json = None
            for _ in range(45):
                if page.is_closed():
                    break
                if 0 in captured_pages:
                    first_json = captured_pages[0]
                    print("[목록] 네트워크 응답에서 체험단 JSON을 바로 수신했습니다!", flush=True)
                    break
                try:
                    title = page.title()
                    body_text = page.evaluate("() => document.body ? document.body.innerText.trim() : ''")
                except Exception:
                    time.sleep(1)
                    continue
                if body_text.startswith("{") and '"data"' in body_text:
                    try:
                        first_json = json.loads(body_text)
                        break
                    except Exception:
                        pass
                if "Just a moment" not in title and "잠시만" not in title and "보안 확인" not in body_text and "체험단" in body_text:
                    # 페이지가 정상 로드됐으면 ctx.request(쿠키 공유)로 JSON 엔드포인트 직접 호출
                    try:
                        r = ctx.request.get(
                            "https://www.musinsa.com/preuser/main?page=0&size=50&gf=A",
                            headers={"Accept": "application/json"},
                        )
                        if r.ok:
                            txt = r.text()
                            if txt.lstrip().startswith("{"):
                                first_json = json.loads(txt)
                                print("[목록] 세션 쿠키 기반 JSON API 수신 성공!", flush=True)
                                break
                    except Exception:
                        pass
                    # 그래도 HTML만 오면 DOM 카드에서 직접 추출
                    dom_items = page.evaluate(
                        """() => {
                            const cards = [];
                            const links = document.querySelectorAll('a[href*="/preuser/events/"]');
                            const seen = new Set();
                            for (const a of links) {
                                const href = a.getAttribute('href') || '';
                                const m = href.match(/\\/preuser\\/events\\/(\\d+)/);
                                if (!m) continue;
                                const id = parseInt(m[1], 10);
                                if (seen.has(id)) continue;
                                seen.add(id);
                                const text = (a.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
                                const img = a.querySelector('img');
                                const imgSrc = img ? (img.getAttribute('src') || img.getAttribute('data-src') || '') : '';
                                cards.push({ id, text, imgSrc });
                            }
                            return cards;
                        }"""
                    )
                    if dom_items and len(dom_items) > 0:
                        print(f"[목록] 화면 카드에서 {len(dom_items)}건 직접 추출 성공!", flush=True)
                        converted = []
                        for c in dom_items:
                            lines = c.get("text") or []
                            end_date = ""
                            rec_cnt = 0
                            app_cnt = 0
                            brand = ""
                            name = ""
                            import re as _re
                            rest = []
                            for ln in lines:
                                dm = _re.match(r"D-(\d+)", ln)
                                if dm:
                                    end_date = ln
                                    continue
                                if "명 신청" in ln:
                                    nums = _re.findall(r"[\d,]+", ln)
                                    if nums:
                                        app_cnt = int(nums[0].replace(",", ""))
                                    continue
                                if "명 모집" in ln:
                                    nums = _re.findall(r"[\d,]+", ln)
                                    if nums:
                                        rec_cnt = int(nums[0].replace(",", ""))
                                    continue
                                rest.append(ln)
                            if len(rest) >= 2:
                                brand = rest[0]
                                name = " ".join(rest[1:])
                            elif len(rest) == 1:
                                name = rest[0]
                            converted.append({
                                "id": c["id"],
                                "state": "OPEN",
                                "name": name,
                                "brand": {"name": brand},
                                "startDate": "",
                                "endDate": end_date,
                                "recruitmentCount": rec_cnt,
                                "applicantsCount": app_cnt,
                                "mainImage": c.get("imgSrc") or "",
                            })
                        first_json = {"data": {"content": converted, "hasNext": False}}
                        break
                time.sleep(1)

            if not first_json:
                try:
                    preview = page.evaluate("() => document.body ? document.body.innerText.slice(0, 200) : ''")
                except Exception:
                    preview = ""
                ctx.close()
                raise RuntimeError(f"Cloudflare 보안 확인 시간 초과 또는 목록 JSON 수신 실패: {preview[:120]}")

            block0 = first_json.get("data", {})
            all_items.extend(block0.get("content", []))
            has_next = bool(block0.get("hasNext"))

            for page_idx in range(1, max_pages):
                if not has_next:
                    break
                try:
                    r = ctx.request.get(
                        f"https://www.musinsa.com/preuser/main?page={page_idx}&size=50&gf=A",
                        headers={"Accept": "application/json"},
                    )
                    if not r.ok or not r.text().lstrip().startswith("{"):
                        break
                    block = (json.loads(r.text())).get("data", {})
                    all_items.extend(block.get("content", []))
                    has_next = bool(block.get("hasNext"))
                except Exception:
                    break
            try:
                ctx.storage_state(path=str(STATE_PATH))
            except Exception:
                pass
            ctx.close()

    results = []
    for item in all_items:
        if item.get("state") != "OPEN":
            continue
        name = item.get("name", "")
        brand_name = (item.get("brand") or {}).get("name", "")
        text_lower = f"{name} {brand_name}".lower()
        excluded_reason = next((kw for kw in deny_kw if kw in text_lower), None)
        rec = item.get("recruitmentCount") or 0
        app = item.get("applicantsCount") or 0
        ratio = round(app / rec, 1) if rec > 0 else 0
        size_pick = _suggest_size(name, brand_name, cfg.get("size_rules"))
        results.append(
            {
                "id": item.get("id"),
                "name": name,
                "brand": brand_name,
                "startDate": item.get("startDate"),
                "endDate": item.get("endDate"),
                "recruitmentCount": rec,
                "applicantsCount": app,
                "ratio": ratio,
                "mainImage": item.get("mainImage"),
                "excluded_reason": excluded_reason,
                "target": size_pick["target"],
                "target_category": size_pick["category"],
                "suggested_size": size_pick["size"],
                "size_assumed": size_pick["assumed"],
                "url": f"https://www.musinsa.com/preuser/events/{item.get('id')}",
            }
        )
    return results


def run_inspect(event_id: int | None = None, timeout_sec: int = 300) -> str:
    from playwright.sync_api import sync_playwright

    DUMPS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = DUMPS_DIR / f"inspect_{ts}.json"
    network_logs: list[dict] = []
    dom_snapshots: list[dict] = []

    target_url = (
        f"https://www.musinsa.com/preuser/events/{event_id}"
        if event_id
        else "https://www.musinsa.com/preuser/main"
    )
    print(f"[수집] 브라우저를 엽니다(모바일 웹뷰 모드): {target_url}", flush=True)
    print("[수집] 열린 브라우저에서 체험단 1건을 직접 클릭해 '브랜드 좋아요 -> 옵션 선택 -> 신청하기'까지 진행한 뒤 창을 닫아 주세요!", flush=True)

    with sync_playwright() as p:
        ctx = _launch_context(p, headless=False, mobile=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_request(req):
            if req.resource_type in {"xhr", "fetch"} and "musinsa.com" in req.url:
                try:
                    headers = _mask_headers(req.headers)
                except Exception:
                    headers = {}
                entry = {
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "method": req.method,
                    "url": req.url,
                    "headers": headers,
                    "post_data": req.post_data[:4000] if req.post_data else None,
                }
                network_logs.append(entry)
                if req.method != "GET":
                    print(f"[API {req.method}] {req.url}", flush=True)

        def on_response(resp):
            if resp.request.resource_type in {"xhr", "fetch"} and "musinsa.com" in resp.url:
                try:
                    ct = resp.headers.get("content-type", "")
                    if "json" in ct:
                        body = resp.text()[:2000]
                        network_logs.append(
                            {
                                "ts": datetime.now().isoformat(timespec="seconds"),
                                "type": "response",
                                "status": resp.status,
                                "url": resp.url,
                                "body": body,
                            }
                        )
                except Exception:
                    pass

        page.on("request", on_request)
        page.on("response", on_response)
        page.goto(target_url, wait_until="domcontentloaded")

        start = time.time()
        last_url = ""
        while time.time() - start < timeout_sec:
            if page.is_closed():
                break
            try:
                cur_url = page.url
                if cur_url != last_url:
                    last_url = cur_url
                    time.sleep(1.5)
                    snap = page.evaluate(
                        """() => {
                            const els = Array.from(document.querySelectorAll('button, a, input, select, textarea'));
                            return els.slice(0, 120).map(el => ({
                                tag: el.tagName.toLowerCase(),
                                type: el.getAttribute('type'),
                                id: el.id || null,
                                name: el.getAttribute('name'),
                                cls: (el.className || '').toString().slice(0, 100),
                                text: (el.innerText || el.value || '').trim().slice(0, 60),
                                aria: el.getAttribute('aria-label'),
                                href: el.getAttribute('href'),
                            }));
                        }"""
                    )
                    dom_snapshots.append({"url": cur_url, "elements": snap})
                    print(f"[DOM 캡처] {cur_url} (요소 {len(snap)}개)", flush=True)
            except Exception:
                pass
            time.sleep(1)

        try:
            ctx.storage_state(path=str(STATE_PATH))
        except Exception:
            pass
        ctx.close()

    payload = {
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "network_logs": network_logs,
        "dom_snapshots": dom_snapshots,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[수집] 저장 완료: {out_path}", flush=True)
    return str(out_path)


# ---------------------------------------------------------------------------
# 자동 신청(--apply) 뼈대
# ---------------------------------------------------------------------------
SENSITIVE_WORDS = (
    "cookie", "authorization", "token", "secret", "password", "passwd",
    "session", "otp", "csrf", "xsrf",
)

_SHOULD_KEEP_HEADERS = {
    "content-type", "accept", "origin", "referer", "user-agent", "x-requested-with",
}


def _mask_headers(headers: dict, limit: int = 80) -> dict:
    """기록·출력용 헤더. 쿠키·인증 값은 지우고, 업무에 필요한 헤더만 남긴다."""
    kept = {}
    for name, value in (headers or {}).items():
        low = str(name).lower()
        text = "" if value is None else str(value)
        if any(word in low for word in SENSITIVE_WORDS):
            kept[name] = "***"
            continue
        if low in _SHOULD_KEEP_HEADERS or low.startswith("x-"):
            kept[name] = text[:limit]
    return kept


def _norm_size(value) -> str:
    return "".join(str(value or "").split()).upper()


def _size_value(values: list[dict]) -> dict | None:
    """optionValues 에서 사이즈 축 값을 고른다(optionName 이 '사이즈').

    축 이름이 없으면 마지막 값을 쓴다(무신사 옵션은 [컬러, 사이즈] 순서로 내려온다).
    """
    if not values:
        return None
    for value in values:
        name = str(value.get("optionName") or "").lower()
        if "사이즈" in name or "size" in name:
            return value
    return values[-1]


def resolve_option(detail: dict, size: str) -> dict:
    """이벤트 상세 JSON 에서 요청 사이즈에 해당하는 옵션 항목을 찾는다.

    무신사 신청 바디는 옵션을 세 조각으로 나눠 보낸다(실제 프런트엔드 로직):
      productOption1 = 첫 번째 축 값(보통 컬러), productOption2 = 두 번째 축 값(사이즈),
      productOptionNo = optionItems[].no (managedCode == "옵션1^옵션2" 로 찾음)

    반환: {"product_id", "unique_id", "product_name", "option_item_no", "managed_code",
           "option1", "option2", "size_code", "size_name", "out_of_stock", "available"}
    없으면 ValueError(선택 가능한 사이즈 목록 포함).
    """
    data = detail.get("data", detail) if isinstance(detail, dict) else {}
    # 대표 상품(isRepresentative)을 먼저 보고, 색상별 상품이 여러 개일 때 엉뚱한 상품을 잡지 않게 한다.
    products = sorted(
        data.get("products") or [],
        key=lambda product: 0 if product.get("isRepresentative") else 1,
    )
    wanted = _norm_size(size)
    labels: list[str] = []
    exact = None
    partial = None
    for product in products:
        for item in product.get("optionItems") or []:
            values = item.get("optionValues") or []
            label = " / ".join(
                str(v.get("name") or v.get("code") or "") for v in values
            ).strip(" /")
            if label and label not in labels:
                labels.append(label)
            value = _size_value(values)
            if not value:
                continue
            code = _norm_size(value.get("code") or value.get("name"))
            if not code:
                continue
            if code == wanted and exact is None:
                exact = (product, item, value)
            elif (
                partial is None
                and wanted.startswith(code)
                and (code.isdigit() or len(code) >= 2)
            ):
                # 요청값이 더 자세할 때만 허용: "100(4세)" → "100"
                partial = (product, item, value)
    hit = exact or partial
    if not hit:
        raise ValueError(
            f"'{size}' 사이즈 옵션을 찾지 못했습니다. 선택 가능: "
            + (", ".join(labels[:40]) if labels else "없음")
        )
    product, item, value = hit
    values = item.get("optionValues") or []
    first = values[0] if values else {}
    return {
        "product_id": product.get("productId"),
        "unique_id": product.get("uniqueId"),
        "product_name": product.get("name") or data.get("productName"),
        "option_item_no": item.get("no"),
        "managed_code": item.get("managedCode"),
        "option1": first.get("name") or first.get("code") or "",
        "option2": value.get("name") or value.get("code") or "",
        "size_code": value.get("code"),
        "size_name": value.get("name"),
        "out_of_stock": bool(item.get("outOfStock")),
        "available": labels,
    }


def _fill(template: str, mapping: dict) -> str:
    text = str(template)
    for key, value in mapping.items():
        text = text.replace("{" + key + "}", str(value))
    return text


ADDRESS_KEYS = {
    "delivery_id": "deliveryId",
    "receiver": "receiver",
    "phone_number": "phoneNumber",
    "zipcode": "zipcode",
    "address1": "address1",
    "address2": "address2",
    "delivery_message": "deliveryMessage",
}


def _address_from_object(obj: dict) -> dict:
    """배송지 원본(저장 파일·주소 API 응답)을 신청 바디 키로 바꾼다.

    신청 API 가 쓰는 이름(deliveryId/receiver/phoneNumber/...)과
    주소 API 가 주는 이름(id/name/mobile/zipcode/address1/address2)을 모두 받는다.
    """
    if not isinstance(obj, dict):
        return {}
    aliases = {
        "delivery_id": ("delivery_id", "deliveryId", "id", "addressId"),
        "receiver": ("receiver", "name", "receiverName"),
        "phone_number": ("phone_number", "phoneNumber", "mobile", "phone"),
        "zipcode": ("zipcode", "zipCode", "zipNo", "postCode"),
        "address1": ("address1", "address", "addr1", "roadAddress"),
        "address2": ("address2", "addr2", "detailAddress"),
        "delivery_message": ("delivery_message", "deliveryMessage", "message"),
    }
    result = {}
    for key, names in aliases.items():
        for name in names:
            value = obj.get(name)
            if value not in (None, ""):
                result[key] = str(value)
                break
    return result


def _pick_default_address(payload) -> dict:
    """주소 API 응답에서 기본 배송지를 고른다(응답 형태가 여러 가지라 방어적으로 처리)."""
    if isinstance(payload, dict):
        for key in ("data", "addresses", "list", "content", "items"):
            inner = payload.get(key)
            if isinstance(inner, (list, dict)):
                payload = inner
                break
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return {}
    mapped = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        address = _address_from_object(item)
        if not address.get("delivery_id"):
            continue
        flag = item.get("isDefault") or item.get("default") or item.get("isDefaultAddress")
        mapped.append((bool(flag), address))
    for is_default, address in mapped:
        if is_default:
            return address
    return mapped[0][1] if mapped else {}


def load_address(cfg: dict | None = None, address_path=None, fetch_default: bool = False,
                 timeout: int = 15) -> dict:
    """신청에 쓸 배송지를 구한다. 우선순위: 파일 → 설정 기본값 → 주소 API.

    개인정보는 코드/저장소에 넣지 않는다. address.json 은 .gitignore 대상이다.
    """
    cfg = cfg or load_config()
    address_cfg = ((cfg.get("apply") or {}).get("address") or {})
    path = Path(address_path or BASE_DIR / (address_cfg.get("file") or "address.json"))
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            picked = _address_from_object(data if isinstance(data, dict) else {})
            if not picked and isinstance(data, dict):
                picked = _pick_default_address(data)
            if picked.get("delivery_id"):
                return picked
        except Exception:
            pass
    defaults = _address_from_object(address_cfg.get("defaults") or {})
    if defaults.get("delivery_id"):
        return defaults
    if fetch_default:
        return fetch_default_address(cfg, timeout=timeout)
    return {}


def fetch_default_address(cfg: dict | None = None, timeout: int = 15) -> dict:
    """로그인 세션으로 기본 배송지를 읽는다(무신사 주문서비스).

    서버 IP 에서는 Cloudflare 차단으로 실패할 수 있고, 그때는 address.json 을 쓴다.
    """
    cfg = cfg or load_config()
    endpoint = ((cfg.get("apply") or {}).get("address") or {}).get("endpoint")
    if not endpoint:
        return {}
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return {}
    if not STATE_PATH.exists():
        return {}
    with sync_playwright() as p:
        ctx = p.request.new_context(
            storage_state=str(STATE_PATH),
            user_agent=UA,
            timeout=timeout * 1000,
            extra_http_headers={"Accept": "application/json"},
        )
        try:
            resp = ctx.get(endpoint)
            if resp.status != 200:
                return {}
            return _pick_default_address(json.loads(resp.text()))
        except Exception:
            return {}
        finally:
            try:
                ctx.dispose()
            except Exception:
                pass


def build_apply_request(event_id, size: str, detail: dict | None = None,
                        cfg: dict | None = None, product_id=None,
                        address: dict | None = None) -> dict:
    """신청 요청 명세를 만든다(전송은 하지 않는다).

    반환: {"method", "url", "headers", "json", "ready"(옵션·배송지 확정 여부),
           "option", "address", "missing", "error"}
    """
    cfg = cfg or load_config()
    apply_cfg = _deep_merge(DEFAULT_APPLY, cfg.get("apply") or {})
    option = None
    error = None
    if detail:
        try:
            option = resolve_option(detail, size)
        except ValueError as exc:
            error = str(exc)
    address = address if address is not None else {}

    mapping = {
        "event_id": int(event_id),
        "size": size,
        "product_id": (option or {}).get("product_id") or product_id or "{product_id}",
        "product_name": (option or {}).get("product_name") or "{product_name}",
        "unique_id": (option or {}).get("unique_id") or "{unique_id}",
        "option1": (option or {}).get("option1") or "{option1}",
        "option2": (option or {}).get("option2") or "{option2}",
        "option_item_no": (option or {}).get("option_item_no") or "{option_item_no}",
    }
    for key, body_key in ADDRESS_KEYS.items():
        mapping[key] = (address or {}).get(key) or "{" + key + "}"

    headers = {
        name: _fill(value, mapping)
        for name, value in (apply_cfg.get("headers") or {}).items()
    }
    int_fields = set(apply_cfg.get("int_fields") or [])
    body = {}
    for key, value in (apply_cfg.get("body_template") or {}).items():
        filled = _fill(value, mapping) if isinstance(value, str) else value
        if key in int_fields and isinstance(filled, str):
            try:
                filled = int(filled)
            except ValueError:
                pass
        body[key] = filled

    missing = []
    if option is None:
        missing.append("옵션(--size + 상세 JSON)")
    if not (address or {}).get("delivery_id"):
        missing.append("배송지(address.json 또는 --default-address)")
    leftover = [key for key, value in body.items() if isinstance(value, str) and "{" in value]
    if leftover:
        missing.append("값 미확정 필드: " + ", ".join(leftover))
    ready = option is not None and bool((address or {}).get("delivery_id")) and not leftover
    return {
        "method": (apply_cfg.get("method") or "POST").upper(),
        "url": _fill(apply_cfg.get("endpoint_template") or "", mapping),
        "headers": headers,
        "json": body,
        "ready": ready,
        "option": option,
        "address": address or {},
        "missing": missing,
        "error": error,
    }


def validate_apply_args(event_id, size) -> list[str]:
    """--apply 인자 검증. 문제 메시지 목록을 돌려준다(비어 있으면 정상)."""
    errors = []
    if event_id is None or str(event_id).strip() == "":
        errors.append("--event 값이 필요합니다 (체험단 ID, 예: --event 51108)")
    else:
        try:
            value = int(str(event_id).strip())
            if value <= 0:
                errors.append(f"--event 값이 올바르지 않습니다: {event_id!r} (양의 정수)")
        except (TypeError, ValueError):
            errors.append(f"--event 값이 올바르지 않습니다: {event_id!r} (숫자 이벤트 ID)")
    if not size or not str(size).strip():
        errors.append("--size 값이 필요합니다 (예: L, 32, 260, M, 100)")
    return errors


def _slim_response(body: str, content_type: str) -> dict:
    """응답 본문을 로그로 남길 형태로 줄인다(스크린샷 없이 문자열만)."""
    text = body or ""
    ct = (content_type or "").lower()
    info = {"content_type": content_type or "", "text": "", "error_hint": ""}
    if "json" in ct or text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
            info["text"] = json.dumps(data, ensure_ascii=False)[:400]
            message = ""
            if isinstance(data, dict):
                message = str(data.get("message") or data.get("errorMessage") or data.get("msg") or "")
            if message:
                info["error_hint"] = message[:200]
            return info
        except Exception:
            pass
    if "html" in ct or "<" in text[:200]:
        plain = re.sub(r"<script.*?</script>", " ", text, flags=re.S | re.I)
        plain = re.sub(r"<[^>]+>", " ", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        info["text"] = plain[:300]
        for keyword in ("이미 신청", "마감", "레벨", "로그인", "불가", "오류", "실패", "제한"):
            idx = plain.find(keyword)
            if idx >= 0:
                info["error_hint"] = plain[max(0, idx - 40): idx + 60]
                break
        return info
    info["text"] = text.strip()[:300]
    return info


def fetch_event_detail(event_id, cfg: dict | None = None) -> dict | None:
    """이벤트 상세 JSON 을 읽는다(공개 GET). 차단되면 None."""
    cfg = cfg or load_config()
    template = (cfg.get("apply") or {}).get("detail_url_template") \
        or DEFAULT_APPLY["detail_url_template"]
    url = _fill(template, {"event_id": int(event_id)})
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://www.musinsa.com/preuser/events/{int(event_id)}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            detail = json.loads(resp.read().decode("utf-8"))
        try:
            DUMPS_DIR.mkdir(parents=True, exist_ok=True)
            (DUMPS_DIR / f"event_{int(event_id)}.json").write_text(
                json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass
        return detail
    except Exception:
        return None


def _post_with_session(request: dict, timeout: int = 20) -> dict:
    """로그인 상태(musinsa_state.json 쿠키)로 POST 를 보낸다 (Playwright request 컨텍스트)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = p.request.new_context(
            storage_state=str(STATE_PATH) if STATE_PATH.exists() else None,
            user_agent=UA,
            timeout=timeout * 1000,
        )
        try:
            resp = ctx.post(
                request["url"],
                headers=request.get("headers") or {},
                data=json.dumps(request.get("json") or {}, ensure_ascii=False),
            )
            body = ""
            try:
                body = resp.text()
            except Exception:
                body = ""
            return {
                "status": resp.status,
                "content_type": (resp.headers or {}).get("content-type", ""),
                "body": body,
            }
        finally:
            try:
                ctx.dispose()
            except Exception:
                pass


def _append_apply_log(record: dict) -> None:
    try:
        log_dir = BASE_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"apply_{datetime.now().strftime('%Y%m%d')}.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _mask_secret(value: str, keep: int = 3) -> str:
    text = str(value or "")
    if len(text) <= keep:
        return "*" * len(text)
    return text[:keep] + "*" * (len(text) - keep)


def _mask_body(body: dict) -> dict:
    """콘솔 출력용 바디. 전화번호·주소·수령인은 가려서 보여준다."""
    masked = dict(body or {})
    for key, keep in (("phoneNumber", 5), ("receiver", 1), ("address1", 6), ("address2", 4)):
        value = masked.get(key)
        # 아직 채워지지 않은 템플릿 값({...})은 가리지 않는다
        if isinstance(value, str) and value and "{" not in value:
            masked[key] = _mask_secret(value, keep)
    return masked


def _describe_address(address: dict) -> str:
    """콘솔·로그에 남길 배송지 요약. 전화번호와 상세주소는 가린다."""
    if not address:
        return "(없음)"
    return (
        f"deliveryId={address.get('delivery_id')} "
        f"수령인={_mask_secret(address.get('receiver', ''), 1)} "
        f"연락처={_mask_secret(address.get('phone_number', ''), 5)} "
        f"우편번호={address.get('zipcode') or '-'}"
    )


def run_apply(event_id, size, send: bool = False,
              config_path: str | os.PathLike | None = None,
              detail_path: str | os.PathLike | None = None,
              product_id=None, fetch_detail: bool = False,
              timeout: int = 20,
              address_path: str | os.PathLike | None = None,
              fetch_address: bool = False) -> int:
    """자동 신청 뼈대.

    기본은 드라이런(요청 명세만 출력)이고, `--send` 일 때만 실제 POST 한다.
    실패해도 스크린샷을 찍지 않고 상태코드·응답 요약·DOM/HTML 텍스트만 남긴다.
    """
    errors = validate_apply_args(event_id, size)
    if errors:
        for message in errors:
            print(f"[신청] 입력 오류: {message}", flush=True)
        return 2

    event_id = int(str(event_id).strip())
    cfg = load_config(config_path)
    if config_path and not Path(config_path).exists():
        print(f"[신청] 설정 파일이 없어 기본값을 씁니다: {config_path}", flush=True)
    elif not config_path and not CONFIG_PATH.exists():
        print("[신청] config.json 이 없어 기본값을 씁니다.", flush=True)
    detail = None
    if detail_path:
        try:
            detail = json.loads(Path(detail_path).read_text(encoding="utf-8"))
            print(f"[신청] 상세 JSON 사용: {detail_path}", flush=True)
        except Exception as exc:
            print(f"[신청] 상세 JSON 읽기 실패: {detail_path} ({exc})", flush=True)
            return 2
    elif fetch_detail:
        detail = fetch_event_detail(event_id, cfg)
        if detail is None:
            print("[신청] 상세 조회 실패(차단/네트워크). --detail 파일을 지정하거나 자택 PC에서 실행하세요.", flush=True)
        else:
            print("[신청] 상세 JSON 수신 성공", flush=True)

    request = build_apply_request(
        event_id, size, detail=detail, cfg=cfg, product_id=product_id,
        address=load_address(cfg, address_path=address_path, fetch_default=fetch_address,
                             timeout=timeout),
    )
    print(f"[신청] {request['method']} {request['url']}", flush=True)
    print(f"[신청] 헤더: {json.dumps(request['headers'], ensure_ascii=False)}", flush=True)
    print(f"[신청] 바디: {json.dumps(_mask_body(request['json']), ensure_ascii=False)}", flush=True)
    print(f"[신청] 배송지: {_describe_address(request.get('address') or {})}", flush=True)
    if request.get("option"):
        option = request["option"]
        print(
            f"[신청] 옵션 확정: {option.get('option1')} / {option.get('option2')} "
            f"(productOptionNo={option.get('option_item_no')}, "
            f"상품 {option.get('product_id')} {option.get('product_name') or ''})",
            flush=True,
        )
        if option.get("out_of_stock"):
            print("[신청] 경고: 해당 옵션이 품절로 표시되어 있습니다.", flush=True)
    if request.get("error"):
        print(f"[신청] {request['error']}", flush=True)

    if not send:
        if not request["ready"]:
            print("[신청] 미확정: " + ", ".join(request.get("missing") or []), flush=True)
        print("[드라이런] 요청만 만들었습니다. 실제 전송은 --send (자택 PC 전용).", flush=True)
        _append_apply_log({"ts": datetime.now().isoformat(timespec="seconds"),
                           "event_id": event_id, "size": size, "mode": "dry-run",
                           "url": request["url"], "body": request["json"],
                           "delivery_id": (request.get("address") or {}).get("delivery_id"),
                           "ready": request["ready"]})
        return 0

    if not request["ready"]:
        print("[신청] 확정하지 못한 값이 있어 전송을 중단했습니다: "
              + ", ".join(request.get("missing") or []), flush=True)
        return 2
    if not STATE_PATH.exists():
        print("[신청] 로그인 상태 파일(musinsa_state.json)이 없습니다. --login 으로 먼저 로그인하세요.", flush=True)
        return 2

    print("[신청] 실제 전송합니다...", flush=True)
    try:
        result = _post_with_session(request, timeout=timeout)
    except Exception as exc:
        print(f"[신청] 전송 실패: {type(exc).__name__}: {exc}", flush=True)
        _append_apply_log({"ts": datetime.now().isoformat(timespec="seconds"),
                           "event_id": event_id, "size": size, "mode": "send",
                           "url": request["url"], "error": f"{type(exc).__name__}: {exc}"})
        return 1

    info = _slim_response(result.get("body") or "", result.get("content_type") or "")
    print(f"[신청] 상태코드: {result.get('status')} ({info['content_type'] or 'unknown'})", flush=True)
    print(f"[신청] 응답 요약: {info['text'] or '(본문 없음)'}", flush=True)
    if info["error_hint"]:
        print(f"[신청] 오류 문구: {info['error_hint']}", flush=True)
    ok = isinstance(result.get("status"), int) and 200 <= result["status"] < 300
    print(f"[신청] 결과: {'접수 성공(응답 기준)' if ok else '실패'}", flush=True)
    _append_apply_log({"ts": datetime.now().isoformat(timespec="seconds"),
                       "event_id": event_id, "size": size, "mode": "send",
                       "url": request["url"], "body": request["json"],
                       "status": result.get("status"), "response": info["text"],
                       "error_hint": info["error_hint"], "ok": ok})
    return 0 if ok else 1


def verify_apply_endpoint(cfg: dict | None = None, timeout: int = 15) -> dict:
    """신청 엔드포인트가 살아 있는지 확인한다(전송 없이 GET 만).

    실제 무신사 신청 API 는 POST 전용이라 GET 에 405 Method Not Allowed 를 돌려준다.
    404 면 경로가 바뀐 것이고, 401/403 이면 차단/로그인 문제다.
    """
    cfg = cfg or load_config()
    apply_cfg = _deep_merge(DEFAULT_APPLY, cfg.get("apply") or {})
    url = apply_cfg.get("endpoint_template") or ""
    url = re.sub(r"\{[a-z_]+\}", "", url).rstrip("/")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except Exception as exc:
        return {"url": url, "status": None, "ok": False,
                "note": f"{type(exc).__name__}: {exc}"}
    ok = status == 405
    note = ""
    if status == 405:
        note = "POST 전용 경로 확인(정상)"
    elif status == 404:
        note = "경로가 바뀌었을 가능성이 큼(404)"
    elif status in (401, 403):
        note = "차단 또는 로그인 필요(자택 PC/로그인 세션에서 재시도 권장)"
    return {"url": url, "status": status, "ok": ok, "note": note}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="무신사 체험단 자동화 CLI")
    parser.add_argument("--login", action="store_true", help="무신사 로그인 창 열기")
    parser.add_argument("--login-id", type=str, default=None, help="로그인 아이디 자동 입력")
    parser.add_argument("--list", action="store_true", help="진행 중 체험단 목록 출력")
    parser.add_argument("--out", type=str, default=None, help="--list 결과를 저장할 JSON 파일 경로")
    parser.add_argument("--inspect", action="store_true", help="응모 화면 DOM/네트워크 수집기 실행")
    parser.add_argument("--event-id", type=int, default=None, help="특정 체험단 ID로 바로 이동(--inspect)")

    parser.add_argument("--apply", action="store_true", help="체험단 신청 뼈대 실행 (기본 드라이런)")
    parser.add_argument("--event", type=str, default=None, help="신청할 체험단 ID (--apply)")
    parser.add_argument("--size", type=str, default=None, help="신청 사이즈: L, 32, 260, M, 100 등")
    parser.add_argument("--send", action="store_true", help="실제 POST 전송 (자택 PC 전용)")
    parser.add_argument("--config", type=str, default=None, help="설정 파일 경로 (예: config.yeob2.json)")
    parser.add_argument("--profile", type=str, default=None, help="설정 프로필 이름 (예: yeob2 → config.yeob2.json)")
    parser.add_argument("--detail", type=str, default=None, help="이벤트 상세 JSON 파일 경로")
    parser.add_argument("--product-id", type=int, default=None, help="상품 ID 직접 지정")
    parser.add_argument("--fetch-detail", action="store_true", help="--apply 시 상세 JSON을 먼저 조회")
    parser.add_argument("--address-file", type=str, default=None,
                        help="배송지 JSON 파일 경로 (기본 address.json, .gitignore 대상)")
    parser.add_argument("--default-address", action="store_true",
                        help="로그인 세션으로 무신사 기본 배송지를 불러와 쓴다")
    parser.add_argument("--verify-api", action="store_true",
                        help="신청 엔드포인트 존재 확인 (GET 만, 전송 없음)")
    parser.add_argument("--timeout", type=int, default=20, help="전송 타임아웃(초)")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    config_path = resolve_config_path(args.config, args.profile)

    if args.apply:
        return run_apply(
            args.event,
            args.size,
            send=args.send,
            config_path=config_path,
            detail_path=args.detail,
            product_id=args.product_id,
            fetch_detail=args.fetch_detail,
            timeout=args.timeout,
            address_path=args.address_file,
            fetch_address=args.default_address,
        )
    if args.verify_api:
        result = verify_apply_endpoint(load_config(config_path), timeout=args.timeout)
        print(f"[검증] GET {result['url']}", flush=True)
        print(f"[검증] 상태코드: {result['status']} — {result['note']}", flush=True)
        return 0 if result["ok"] else 1
    if args.login:
        run_login(login_id=args.login_id)
    elif args.inspect:
        run_inspect(event_id=args.event_id)
    elif args.list:
        items = fetch_preuser_events(config_path=config_path)
        if args.out:
            out_p = Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[목록] 완료: {len(items)}건 저장됨 ({out_p.name})", flush=True)
        else:
            print(json.dumps(items, ensure_ascii=False, indent=2))
    else:
        build_parser().print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
