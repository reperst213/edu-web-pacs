"""P0 로그인 (FR-13, 계획서 9장). 담당: 팀원 1.

APP_MODE=firebase에서 로그인 전에만 보이는 페이지. 로그아웃은 로그인 뒤 사이드바 버튼(app.py).
비밀번호는 제출하면 입력 칸에서 지워지고(clear_on_submit), 세션에 남기지 않는다.
"""
import streamlit as st

from services import auth
from ui.common import show_error

st.title("로그인")

notice = st.session_state.pop("auth.notice", None)  # app.py가 넘긴 사유 (비활성 계정 등)
if notice:
    st.error(notice)

with st.form("auth.login_form", clear_on_submit=True):
    email = st.text_input("이메일", value=st.session_state.get("auth.last_email", ""))
    password = st.text_input("비밀번호", type="password")
    submitted = st.form_submit_button("로그인")

if submitted:
    st.session_state["auth.last_email"] = email.strip()  # 실패해도 이메일은 다시 쓰지 않게
    try:
        auth.sign_in(email, password)
        actor = auth.get_actor()  # 토큰 검증 + 활성·역할 확인까지 여기서 한 번에
    except Exception as e:
        show_error(e)
    else:
        if actor is None:
            st.error("로그인을 확인하지 못했습니다. 다시 시도하세요.")
        else:
            st.rerun()  # app.py가 역할별 메뉴로 다시 그린다
