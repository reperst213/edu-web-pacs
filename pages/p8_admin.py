"""P8 관리 (FR-08·14, 계획서 9장). 담당: 팀원 1.

지금(#48): 사용자 역할 변경, 감사 로그 조회.
배정·재배정·재오픈은 팀원 4의 review.transition()(#31) 이후 #30에서 붙인다.
권한은 서비스가 확인한다(user.manage, audit.read). 메뉴를 숨기는 것은 편의일 뿐이다.
"""
from zoneinfo import ZoneInfo

import streamlit as st

from services import admin, audit
from services.permissions import ACTIONS
from services.types import ROLE_LABELS, ROLES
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
    c1, c2, c3 = st.columns(3)
    f_action = c1.selectbox("동작", (ALL, *ACTIONS), key="auth.audit_action")
    f_result = c2.selectbox("결과", (ALL, *audit.RESULTS), key="auth.audit_result",
                            format_func=lambda r: RESULT_LABELS.get(r, r))
    f_uid = c3.text_input("사용자 uid", key="auth.audit_uid").strip()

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
            actor_uid=f_uid or None, limit=PAGE_SIZE, start_after=cursors[-1])
    except Exception as e:
        show_error(e)
        rows, next_cursor = [], None

    if not rows:
        st.caption("기록이 없습니다.")
    else:
        st.dataframe(
            [{"시각(KST)": r["at"].astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
              "사용자": r["actor_uid"], "동작": r["action"], "대상": r["target"],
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
with tab_assign:
    st.info("준비 중 · 담당자 배정·재배정·재오픈은 팀원 4의 review.transition()(#31)이 나온 뒤 #30에서 붙입니다.")
