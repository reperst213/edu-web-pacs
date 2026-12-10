"""P8 관리 (FR-08·14, 계획서 9장). 담당: 팀원 1.

#48: 사용자 역할 변경, 감사 로그 조회. 감사 로그의 "사용자" 칸과 사용자 필터(선택 상자)는 역할 탭에서
  읽은 users의 이메일로 보여 준다 (넘기는 값은 uid, 못 찾으면 uid 그대로, 같은 목록을 씀).
#30: 배정(T1)·재배정(T7)·재오픈(T6). admin.assign/reopen → review.transition().
  케이스 목록은 cases.search_cases()로 읽고, 그때의 version을 넘긴다. 다른 사용자가 먼저 바꿨으면
  (ConcurrentUpdate) 안내를 남기고 화면을 새로 읽는다.
권한은 서비스가 확인한다(user.manage, audit.read, case.assign, case.reopen). 메뉴를 숨기는 것은 편의일 뿐이다.
"""
from zoneinfo import ZoneInfo

import streamlit as st

from services import admin, audit, cases
from services.errors import ConcurrentUpdate
from services.permissions import ACTIONS
from services.types import ROLE_LABELS, ROLES, Status
from ui.common import require_actor, show_error

KST = ZoneInfo("Asia/Seoul")
RESULT_LABELS = {"allow": "허용", "deny": "거부", "error": "오류"}
PAGE_SIZE = 50
ALL = "(전체)"

actor = require_actor()
st.title("관리")
tab_roles, tab_audit, tab_assign = st.tabs(["사용자 역할", "감사 로그", "배정 · 재오픈"])

# ── 사용자 역할 ───────────────────────────────────────────
with tab_roles:
    try:
        users = admin.list_users(actor)
    except Exception as e:
        show_error(e)
        users = []

    if users:
        st.dataframe(
            [{"이메일": u["email"], "이름": u["display_name"],
              "역할": ROLE_LABELS.get(u["role"], u["role"] or "(없음)"),
              "사용": "예" if u["active"] else "아니요"} for u in users],
            hide_index=True, width="stretch")

        others = {u["uid"]: u for u in users if u["uid"] != actor.uid}
        if not others:
            st.caption("역할을 바꿀 다른 사용자가 없습니다. (자기 역할은 바꿀 수 없습니다)")
        else:
            with st.form("auth.role_form"):
                uid = st.selectbox("사용자", list(others),
                                   format_func=lambda u: others[u]["email"] or u)
                role = st.selectbox("새 역할", ROLES, format_func=lambda r: ROLE_LABELS[r])
                if st.form_submit_button("역할 변경"):
                    if others[uid]["role"] == role:
                        # 서비스도 같은 역할이면 저장·기록하지 않는다. 성공처럼 보이지 않게 알림만 바꾼다.
                        st.info("바뀐 것이 없습니다. 지금과 같은 역할입니다.")
                    else:
                        try:
                            admin.set_role(actor, uid, role)
                        except Exception as e:
                            show_error(e)
                        else:
                            st.toast(f"{others[uid]['email']} → {ROLE_LABELS[role]}")
                            st.rerun()
            st.caption("바뀐 역할은 그 사용자가 다음 화면을 열 때부터 적용됩니다.")

# ── 감사 로그 ─────────────────────────────────────────────
with tab_audit:
    emails = {u["uid"]: u["email"] for u in users if u.get("email")}
    c1, c2, c3 = st.columns(3)
    f_action = c1.selectbox("동작", (ALL, *ACTIONS), key="auth.audit_action")
    f_result = c2.selectbox("결과", (ALL, *audit.RESULTS), key="auth.audit_result",
                            format_func=lambda r: RESULT_LABELS.get(r, r))
    f_uid = c3.selectbox("사용자", (ALL, *(u["uid"] for u in users)), key="auth.audit_user",
                         format_func=lambda uid: uid if uid == ALL else emails.get(uid, uid))

    # 필터가 바뀌면 첫 페이지로. cursors[i] = i번째 페이지를 여는 start_after
    filters = (f_action, f_result, f_uid)
    if st.session_state.get("auth.audit_filters") != filters:
        st.session_state["auth.audit_filters"] = filters
        st.session_state["auth.audit_cursors"] = [None]
    cursors = st.session_state["auth.audit_cursors"]

    try:
        rows, next_cursor = audit.list_logs(
            actor, action=None if f_action == ALL else f_action,
            result=None if f_result == ALL else f_result,
            actor_uid=None if f_uid == ALL else f_uid, limit=PAGE_SIZE, start_after=cursors[-1])
    except Exception as e:
        show_error(e)
        rows, next_cursor = [], None

    if not rows:
        st.caption("기록이 없습니다.")
    else:
        st.dataframe(
            [{"시각(KST)": r["at"].astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
              "사용자": emails.get(r["actor_uid"], r["actor_uid"]), "동작": r["action"], "대상": r["target"],
              "결과": RESULT_LABELS.get(r["result"], r["result"]), "사유": r.get("reason", "")}
             for r in rows],
            hide_index=True, width="stretch")

    b1, b2, b3 = st.columns([1, 1, 4])
    if b1.button("이전", disabled=len(cursors) == 1):
        cursors.pop()
        st.rerun()
    if b2.button("다음", disabled=next_cursor is None):
        cursors.append(next_cursor)
        st.rerun()
    b3.caption(f"{len(cursors)}쪽 · 한 쪽에 {PAGE_SIZE}건 · 최신순")

# ── 배정 · 재오픈 ─────────────────────────────────────────
NOTICE = "admin.assign_notice"
FORM_GEN = "auth.assign_form_gen"  # 성공하면 1 올려 세 폼의 입력칸·선택 상자를 새 칸(처음 값)으로 바꾼다
SEEN = "admin.assign_seen_versions"  # 지난 화면에 보여 준 케이스별 version


def cases_in(status: Status) -> list[dict]:
    """그 상태의 케이스 전부 (최근 등록순). 각 문서의 version이 화면을 연 시점의 값이다."""
    found, cursor = [], None
    while True:
        rows, cursor = cases.search_cases(actor, {"status": status.value},
                                          page_size=cases.MAX_PAGE_SIZE, cursor=cursor)
        found += rows
        if cursor is None:
            return found


def run_transition(fn, done_message: str) -> None:
    """admin.assign/reopen 호출. 충돌이면 안내를 남기고 새로 읽는다."""
    try:
        fn()
    except ConcurrentUpdate as e:
        st.session_state[NOTICE] = e.message
        st.rerun()
    except Exception as e:
        show_error(e)
    else:
        st.session_state[FORM_GEN] = st.session_state.get(FORM_GEN, 0) + 1
        st.toast(done_message)
        st.rerun()


with tab_assign:
    gen = st.session_state.get(FORM_GEN, 0)
    if NOTICE in st.session_state:
        st.warning(st.session_state.pop(NOTICE) + " (목록을 새로 읽었습니다)")
    # 폼을 제출하면 스크립트가 처음부터 다시 돌아 케이스를 새로 읽는다. 사용자가 본 것은 지난 화면이므로
    # 제출에는 지난 화면의 version을 넘겨야 그 사이 바뀐 것을 ConcurrentUpdate로 잡을 수 있다.
    seen: dict = st.session_state.get(SEEN, {})
    try:
        reviewers = {u["uid"]: u for u in admin.list_active_reviewers(actor)}
        received, assigned, done = (cases_in(s) for s in (Status.RECEIVED, Status.ASSIGNED, Status.DONE))
    except Exception as e:
        show_error(e)
        st.stop()
    st.session_state[SEEN] = {c["case_id"]: c["version"] for c in (*received, *assigned, *done)}

    def version_seen(cid: str) -> int:
        return seen.get(cid, st.session_state[SEEN][cid])

    def reviewer_label(uid) -> str:
        u = reviewers.get(uid)
        return f"{u['display_name'] or u['email']} ({u['email']})" if u else (uid or "(없음)")

    def case_label(c: dict) -> str:
        return f"{c['case_id']} · {cases.body_site_label(c.get('body_site'))}"

    if not reviewers:
        st.warning("활성 검토자가 없습니다. 사용자 역할 탭에서 검토자를 먼저 지정하세요.")

    st.subheader("배정 (접수 → 배정)")
    if not received:
        st.caption("접수 상태인 케이스가 없습니다.")
    elif reviewers:
        with st.form("admin.assign_form"):
            by_id = {c["case_id"]: c for c in received}
            cid = st.selectbox("케이스", list(by_id), format_func=lambda i: case_label(by_id[i]),
                               key=f"auth.assign_case.{gen}")
            rid = st.selectbox("검토자", list(reviewers), format_func=reviewer_label,
                               key=f"auth.assign_reviewer.{gen}")
            reason = st.text_input("메모 (선택)", key=f"auth.assign_memo.{gen}")
            if st.form_submit_button("배정"):
                run_transition(lambda: admin.assign(actor, cid, rid, reason,
                                                    expected_version=version_seen(cid)),
                               f"{cid} → {reviewer_label(rid)} 배정")

    st.subheader("재배정 (배정 상태만)")
    if not assigned:
        st.caption("배정 상태인 케이스가 없습니다.")
    elif reviewers:
        with st.form("admin.reassign_form"):
            by_id = {c["case_id"]: c for c in assigned}
            cid = st.selectbox("케이스", list(by_id), key=f"auth.reassign_case.{gen}",
                               format_func=lambda i: f"{case_label(by_id[i])} · 지금 "
                                                     f"{reviewer_label(by_id[i].get('assignee_uid'))}")
            rid = st.selectbox("새 검토자", list(reviewers), format_func=reviewer_label,
                               key=f"auth.reassign_reviewer.{gen}")
            reason = st.text_input("재배정 사유 (필수)", key=f"auth.reassign_reason.{gen}")
            if st.form_submit_button("재배정"):
                run_transition(lambda: admin.assign(actor, cid, rid, reason,
                                                    expected_version=version_seen(cid)),
                               f"{cid} → {reviewer_label(rid)} 재배정")

    st.subheader("재오픈 (완료 → 검토 중)")
    if not done:
        st.caption("완료 상태인 케이스가 없습니다.")
    else:
        with st.form("admin.reopen_form"):
            by_id = {c["case_id"]: c for c in done}
            cid = st.selectbox("케이스", list(by_id), format_func=lambda i: case_label(by_id[i]),
                               key=f"auth.reopen_case.{gen}")
            reason = st.text_input("재오픈 사유 (필수)", key=f"auth.reopen_reason.{gen}")
            if st.form_submit_button("재오픈"):
                run_transition(lambda: admin.reopen(actor, cid, reason,
                                                    expected_version=version_seen(cid)),
                               f"{cid} 재오픈 (검토 중)")
    st.caption("사유·검토자·상태 조건은 서비스가 다시 확인합니다. 배정 이력은 케이스 이벤트와 감사 로그에 남습니다.")
