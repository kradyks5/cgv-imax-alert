"""CGV 용산아이파크몰 IMAX '어벤져스: 둠스데이' 회차 감시 → 텔레그램 알림.

예매·로그인·결제는 하지 않아요. 새 회차가 생기거나 매진 회차에 취소표가 나오면 알림만 보내요.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

KST = timezone(timedelta(hours=9))
BASE = "https://cgv.co.kr/api/v1"
CO_CD = "A420"
SITE_NO = "0013"  # CGV 용산아이파크몰
MOVIE_KEYWORD = "둠스데이"
SCREEN_KEYWORD = "IMAX"
END_DATE = "20261231"  # 이 날짜가 지나면 감시를 멈춰요
ACCESSIBLE_SEATS = 6  # 잔여석 숫자에 항상 포함되는 장애인석 수
BOOK_URL = "https://cgv.co.kr/cnm/movieBook/cinema"
STATE_FILE = "state/state.json"
FAIL_ALERT_AFTER = 6  # 연속 실패가 이만큼 쌓이면(약 30분) 한 번 알려요

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://cgv.co.kr/cnm/movieBook/cinema",
    "Accept": "application/json",
}

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID_ENV = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
TEST_MODE = os.environ.get("TEST_MODE", "") == "true"


def api_get(path, params):
    url = f"{BASE}/{path}?{urlencode(params)}"
    with urlopen(Request(url, headers=HEADERS), timeout=20) as r:
        body = json.loads(r.read().decode("utf-8"))
    if body.get("statusCode") != 0:
        raise RuntimeError(f"API error {body.get('statusCode')}: {body.get('statusMessage')}")
    return body.get("data") or []


def tg(method, payload):
    req = Request(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def find_chat_id(state):
    if CHAT_ID_ENV:
        return CHAT_ID_ENV
    if state.get("chat_id"):
        return state["chat_id"]
    res = tg("getUpdates", {"limit": 100})
    for upd in reversed(res.get("result", [])):
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private" and chat.get("id"):
            state["chat_id"] = str(chat["id"])
            return state["chat_id"]
    return None


def send(state, text):
    chat_id = find_chat_id(state)
    if not chat_id:
        print("채팅방을 찾지 못했어요. 텔레그램에서 봇에게 아무 메시지나 보내 주세요.")
        return False
    tg("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
    return True


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def fmt_date(ymd):
    d = datetime.strptime(ymd, "%Y%m%d")
    return f"{d.month}/{d.day}({'월화수목금토일'[d.weekday()]})"


def fmt_time(hhmm):
    hhmm = str(hhmm).zfill(4)
    return f"{hhmm[:2]}:{hhmm[2:]}"


def collect():
    """열린 모든 날짜의 용산 IMAX 회차를 모아요. (전체 IMAX, 둠스데이) 두 목록을 돌려줘요."""
    dates = [d.get("scnYmd") for d in api_get(
        "booking/searchSiteScnscYmdListBySite", {"coCd": CO_CD, "siteNo": SITE_NO}) if d.get("scnYmd")]
    imax, target = [], []
    for ymd in dates:
        rows = api_get("booking/searchMovScnInfo", {
            "coCd": CO_CD, "siteNo": SITE_NO, "scnYmd": ymd, "rtctlScopCd": "08"})
        for s in rows:
            title = s.get("expoProdNm") or s.get("prodNm") or ""
            screen = " ".join(str(s.get(k) or "") for k in ("expoScnsNm", "scnsNm", "movkndDsplNm"))
            if SCREEN_KEYWORD.lower() not in screen.lower():
                continue
            item = {
                "key": f"{s.get('scnYmd', ymd)}-{s.get('scnsNo')}-{s.get('scnSseq', '')}-{s.get('scnsrtTm')}",
                "date": s.get("scnYmd", ymd),
                "time": s.get("scnsrtTm", ""),
                "title": title,
                "free": int(s.get("frSeatCnt") or 0),
                "total": int(s.get("stcnt") or 0),
            }
            imax.append(item)
            if MOVIE_KEYWORD in title:
                target.append(item)
        time.sleep(0.5)
    return dates, imax, target


def main():
    if not TOKEN:
        sys.exit("TELEGRAM_TOKEN 비밀값이 없어요.")
    state = load_state()
    now = datetime.now(KST)

    if now.strftime("%Y%m%d") > END_DATE and not TEST_MODE:
        if not state.get("ended"):
            send(state, "둠스데이 용아맥 감시 기간(12/31)이 끝나서 멈췄어요. GitHub 저장소 Actions에서 꺼 주셔도 돼요.")
            state["ended"] = True
            save_state(state)
        return

    try:
        dates, imax, target = collect()
    except Exception as e:  # noqa: BLE001
        state["fails"] = state.get("fails", 0) + 1
        print(f"조회 실패({state['fails']}회 연속): {e}")
        if TEST_MODE:
            send(state, f"[테스트] CGV 조회에 실패했어요: {e}")
        elif state["fails"] == FAIL_ALERT_AFTER:
            send(state, f"CGV 조회가 30분째 실패하고 있어요({e}). 계속 시도할게요.")
        save_state(state)
        return

    if state.get("fails", 0) >= FAIL_ALERT_AFTER:
        send(state, "CGV 조회가 다시 정상으로 돌아왔어요.")
    state["fails"] = 0

    seen = state.get("seen", {})
    first_run = "seen" not in state

    if TEST_MODE:
        lines = [f"[테스트] 연결 성공! 지금 열린 날짜 {len(dates)}일, 용산 IMAX 회차 {len(imax)}개를 확인했어요."]
        if imax:
            sample = imax[0]
            lines.append(f"예: {fmt_date(sample['date'])} {fmt_time(sample['time'])} {sample['title']}")
        lines.append(f"둠스데이 IMAX 회차: {len(target)}개" + (" — 열리면 바로 알려 드릴게요." if not target else ""))
        send(state, "\n".join(lines))

    new_items, cancel_items = [], []
    for it in target:
        prev = seen.get(it["key"])
        if prev is None:
            new_items.append(it)
        elif prev <= ACCESSIBLE_SEATS < it["free"]:
            cancel_items.append(it)
        seen[it["key"]] = it["free"]

    if new_items and not TEST_MODE:
        new_items.sort(key=lambda x: (x["date"], x["time"]))
        lines = ["🎬 용아맥 둠스데이 IMAX 열렸어요!" if first_run or not state.get("announced") else "🎬 용아맥 둠스데이 IMAX 회차가 추가됐어요!"]
        for it in new_items[:15]:
            left = max(it["free"] - ACCESSIBLE_SEATS, 0)
            lines.append(f"• {fmt_date(it['date'])} {fmt_time(it['time'])} — 남은 좌석 약 {left}석")
        if len(new_items) > 15:
            lines.append(f"외 {len(new_items) - 15}회차")
        lines.append(f"바로 예매: {BOOK_URL} (용산아이파크몰 선택)")
        send(state, "\n".join(lines))
        state["announced"] = True

    if cancel_items and not TEST_MODE:
        lines = ["💺 용아맥 둠스데이 IMAX 취소표 나왔어요!"]
        for it in cancel_items[:10]:
            lines.append(f"• {fmt_date(it['date'])} {fmt_time(it['time'])} — 약 {it['free'] - ACCESSIBLE_SEATS}석")
        lines.append(f"바로 예매: {BOOK_URL}")
        send(state, "\n".join(lines))

    # 지난 날짜 기록은 정리해요
    today = now.strftime("%Y%m%d")
    state["seen"] = {k: v for k, v in seen.items() if k[:8] >= today}
    state["last_ok"] = now.isoformat(timespec="minutes")
    save_state(state)
    print(f"확인 완료: 날짜 {len(dates)}일, IMAX {len(imax)}회차, 둠스데이 IMAX {len(target)}회차, "
          f"새 회차 {len(new_items)}, 취소표 {len(cancel_items)}")


if __name__ == "__main__":
    main()
