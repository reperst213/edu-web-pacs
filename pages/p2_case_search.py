"""P2 케이스 검색 (FR-03, 계획서 9장). 담당: 팀원 2.

- 조회는 services.cases.search_cases 한 곳에서 한다. 누가 무엇을 보는지는 서비스가 정한다
  (등록 담당자 = 내가 등록한 것, 검토자 = 나에게 배정된 것, 관리자 = 전부).
- 고른 케이스는 주소의 ?case_id=로 P4에 넘긴다 (계획서 17.5, #63 P4가 이 값을 읽음, #76 리뷰).
- 페이지: 지금까지 지나온 페이지의 cursor를 쌓아 두고 이전/다음으로 오간다.
"""
from zoneinfo import ZoneInfo

import streamlit as st

from services import admin, cases
from services.types import STATUS_LABELS, Status
from ui.common import require_actor, show_error

KST = ZoneInfo("Asia/Seoul")
PAGE_SIZE = 20
ALL = "(전체)"

actor = require_actor()
st.title("케이스 검색")

# ── 담당자 이름 (관리자만 사용자 목록을 볼 수 있다) ─────────────────
reviewers: dict[str, str] = {}
if actor.role == "admin":
    try:
        reviewers = {u["uid"]: u.get("display_name") or u.get("email") or u["uid"]
                     for u in admin.list_users(actor) if u.get("role") == "reviewer"}
    except Exception as e:
        show_error(e)


def assignee_label(uid: str | None) -> str:
    if not uid:
        return "—"
    if actor.role == "admin":
        return reviewers.get(uid, uid)
    return "나" if uid == actor.uid else "배정됨"


# ── 검색 조건 ──────────────────────────────────────────────
with st.form("p2.form"):
    c1, c2, c3 = st.columns(3)
    case_id = c1.text_input("케이스 ID", placeholder="MC-0001")
    status = c2.selectbox("상태", [ALL, *[s.value for s in Status]],
                          format_func=lambda v: v if v == ALL else STATUS_LABELS[Status(v)])
    body_site = c3.selectbox("부위", [ALL, *cases.BODY_SITES],
                             format_func=lambda v: v if v == ALL else cases.BODY_SITES[v])
    if reviewers:  # 담당자 필터는 관리자만 → 없으면 등록일 칸이 한 줄을 다 쓴다
        c4, c5 = st.columns(2)
        assignee = c4.selectbox("담당자", [ALL, *reviewers],
                                format_func=lambda v: v if v == ALL else reviewers[v])
    else:
        c5, assignee = st.container(), ALL
    days = c5.date_input("등록일 범위 (한국 날짜)", value=(), format="YYYY-MM-DD")
    submitted = st.form_submit_button("검색", type="primary")

if submitted or "p2.filters" not in st.session_state:
    filters = {
        "case_id": case_id.strip() or None,
        "status": None if status == ALL else status,
        "body_site": None if body_site == ALL else body_site,
        "assignee_uid": None if assignee == ALL else assignee,
    }
    if len(days) >= 1:
        filters["date_from"] = days[0]
    if len(days) == 2:
        filters["date_to"] = days[1]
    st.session_state["p2.filters"] = filters
    st.session_state["p2.cursors"] = [None]  # 1쪽은 cursor 없음

cursors: list = st.session_state["p2.cursors"]
try:
    found, next_cursor = cases.search_cases(actor, st.session_state["p2.filters"],
                                            page_size=PAGE_SIZE, cursor=cursors[-1])
except Exception as e:
    show_error(e)
    st.stop()

# ── 결과 표 ───────────────────────────────────────────────
if not found:
    st.info("조건에 맞는 케이스가 없습니다.")
else:
    st.dataframe(
        [{"케이스 ID": c["case_id"],
          "상태": STATUS_LABELS.get(Status(c["status"]), c["status"]),
          "검사 구분": cases.EXAM_TYPES.get(c.get("exam_type"), c.get("exam_type") or ""),
          "부위": cases.body_site_label(c.get("body_site", "")),
          "담당자": assignee_label(c.get("assignee_uid")),
          "영상": c.get("image_count", 0),
          "등록일": c["registered_at"].astimezone(KST).strftime("%Y-%m-%d %H:%M")}
         for c in found],
        hide_index=True, width="stretch")

# ── 페이지 이동 ────────────────────────────────────────────
left, middle, right = st.columns([1, 2, 1])
if left.button("◀ 이전", disabled=len(cursors) == 1):
    cursors.pop()
    st.rerun()
middle.caption(f"{len(cursors)}쪽 · 한 쪽에 {PAGE_SIZE}개 · 최근 등록순")
if right.button("다음 ▶", disabled=next_cursor is None):
    cursors.append(next_cursor)
    st.rerun()

# ── 케이스 열기 (P4) ───────────────────────────────────────
if found:
    chosen = st.selectbox("열어 볼 케이스", [c["case_id"] for c in found])
    if st.button("케이스 상세 열기"):
        st.switch_page("pages/p4_case_detail.py", query_params={"case_id": chosen})
