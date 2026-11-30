"""검토 흐름 화면 부품 (FR-09·10, 계획서 9장). 담당: 팀원 4.

- worklist_tabs(actor): P1의 "처리할 업무 / 완료한 업무" 탭
- status_buttons(actor, case): P4의 상태 변경 버튼 (허용된 것만)
- event_history(actor, case_id): P4의 이벤트 이력

session_state 키는 review. 접두어만 쓴다 (계획서 17.5).
P4는 주소의 ?case_id=MC-0001 로 케이스를 받는다 (open_case()).
"""
import streamlit as st

from services import review
from services.types import STATUS_LABELS, Actor, Status
from ui.common import show_error

P4 = "pages/p4_case_detail.py"

# 버튼 문구 (도착 상태 기준). T1·T7(배정)은 P8 관리 화면에서 한다.
BUTTONS: dict[tuple[Status, Status], str] = {
    (Status.ASSIGNED, Status.IN_REVIEW): "검토 시작",
    (Status.IN_REVIEW, Status.NEEDS_REWORK): "보완 요청",
    (Status.IN_REVIEW, Status.DONE): "검토 완료",
    (Status.NEEDS_REWORK, Status.ASSIGNED): "보완 후 재제출",
    (Status.DONE, Status.IN_REVIEW): "재오픈",
}


def status_label(value: str | None) -> str:
    try:
        return STATUS_LABELS[Status(value)]
    except ValueError:
        return value or "-"


def fmt_time(value) -> str:
    if value is None:
        return "-"
    try:
        from zoneinfo import ZoneInfo
        return value.astimezone(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M")  # 화면은 KST
    except Exception:
        return str(value)


def open_case(case_id: str) -> None:
    st.switch_page(P4, query_params={"case_id": case_id})


def _case_table(cases: list[dict], key: str) -> None:
    if not cases:
        st.caption("해당하는 케이스가 없습니다.")
        return
    rows = [{"케이스": c.get("case_id") or c["_id"], "상태": status_label(c.get("status")),
             "부위": c.get("body_site") or "부위 미상", "등록일": fmt_time(c.get("registered_at")),
             "영상": c.get("image_count", "-")} for c in cases]
    event = st.dataframe(rows, hide_index=True, use_container_width=True,
                         on_select="rerun", selection_mode="single-row", key=key)
    picked = event.selection.rows if event and event.selection else []
    if picked:
        open_case(rows[picked[0]]["케이스"])
    st.caption("행을 누르면 케이스 상세로 이동합니다.")


def worklist_tabs(actor: Actor) -> None:
    try:
        lists = review.worklist(actor)
    except Exception as e:
        show_error(e)
        return
    todo, done = st.tabs([f"처리할 업무 ({len(lists['todo'])})", f"완료한 업무 ({len(lists['done'])})"])
    with todo:
        _case_table(lists["todo"], "review.todo_table")
    with done:
        _case_table(lists["done"], "review.done_table")


def status_buttons(actor: Actor, case: dict) -> None:
    """허용된 버튼만 보여 준다. 누르면 transition()이 다시 검사한다."""
    current = Status(case["status"])
    targets = [to for to in review.allowed_targets(actor, case) if (current, to) in BUTTONS]
    if not targets:
        st.caption("지금 이 케이스에서 할 수 있는 상태 변경이 없습니다.")
        return
    case_id = case.get("case_id") or case["_id"]
    for to in targets:
        t = review.TRANSITIONS[(current, to)]
        label = BUTTONS[(current, to)]
        with st.form(f"review.form_{case_id}_{t.code}", clear_on_submit=True, border=t.needs_reason):
            reason = st.text_input("사유 (필수)", key=f"review.reason_{t.code}") if t.needs_reason else ""
            if st.form_submit_button(label, type="primary" if to != Status.NEEDS_REWORK else "secondary"):
                try:
                    review.transition(actor, case_id, to, case["version"], reason)
                except Exception as e:
                    show_error(e)
                else:
                    st.session_state["review.flash"] = f"{label}: '{STATUS_LABELS[to]}' 상태가 되었습니다."
                    st.rerun()


def event_history(actor: Actor, case_id: str) -> None:
    try:
        events = review.list_events(actor, case_id)
    except Exception as e:
        show_error(e)
        return
    if not events:
        st.caption("변경 이력이 없습니다.")
        return
    st.dataframe([{
        "시각": fmt_time(e.get("at")), "전이": e.get("transition", ""),
        "변경": f"{status_label(e.get('from_status'))} → {status_label(e.get('to_status'))}",
        "실행자": e.get("actor_uid", ""), "담당자 변경": (
            f"{e.get('from_assignee') or '-'} → {e.get('to_assignee')}" if e.get("to_assignee") else ""),
        "사유": e.get("reason", ""),
    } for e in events], hide_index=True, use_container_width=True)
