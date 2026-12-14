"""DermaPACS-Edu 진입점 (계획서 9장, 17.4, 17.5). 담당: 팀원 1.

실행: uv run streamlit run app.py  →  http://localhost:8080
- APP_MODE=local    : 로그인 없이 사이드바에서 역할을 골라 개발한다 (메모리 저장소).
- APP_MODE=firebase : 로그인(P0)해야 메뉴가 열린다. actor는 auth.get_actor()로만 만든다.
- DEPLOY=1 이면 local 모드로 시작할 수 없다.
"""
import os

import streamlit as st
from dotenv import load_dotenv

from services import auth, bootstrap
from services.errors import AppError
from services.types import ROLE_LABELS, ROLES, Actor
from ui.common import logout_button, show_actor, show_banner, show_brand

load_dotenv()
APP_MODE = os.getenv("APP_MODE", "local")
DEPLOY = os.getenv("DEPLOY", "0") == "1"

st.set_page_config(page_title="DermaPACS-Edu", layout="wide")


@st.cache_resource
def shared_repo(app_mode: str):
    """저장소는 앱 전체에서 하나 (새로고침·다른 사용자도 같은 것을 쓴다)."""
    return bootstrap.make_repo(app_mode)


try:
    bootstrap.check_mode(APP_MODE, DEPLOY)
    bootstrap.configure_services(shared_repo(APP_MODE))
except bootstrap.SetupError as e:
    st.error(e.message)
    st.stop()


def local_actor() -> Actor:
    """로컬 개발 모드: 로그인만 건너뛴다. 권한 검사(require)는 그대로 거친다."""
    default = os.getenv("DEV_ROLE", "reviewer")
    role = st.sidebar.selectbox(
        "로컬 개발 모드 · 역할",
        ROLES,
        index=ROLES.index(default) if default in ROLES else 1,
        format_func=lambda r: ROLE_LABELS[r],
        key="auth.dev_role",
    )
    return Actor(uid=f"dev-{role}", role=role)


def firebase_actor() -> Actor | None:
    """검증된 ID 토큰 + users 문서의 역할. 쓸 수 없는 계정이면 사유를 P0에 넘기고 None."""
    try:
        return auth.get_actor()
    except AppError as e:  # 비활성 계정·역할 없음 (세션은 이미 지워짐)
        st.session_state["auth.notice"] = e.message
        return None


actor = local_actor() if APP_MODE == "local" else firebase_actor()
st.session_state["auth.actor"] = actor  # 페이지는 ui.common.require_actor()로 읽는다
show_banner()

login = st.Page("pages/p0_login.py", title="로그인")
dashboard = st.Page("pages/p1_dashboard.py", title="작업 목록", icon=":material/list:", default=True)
case_search = st.Page("pages/p2_case_search.py", title="케이스 검색", icon=":material/search:")
case_register = st.Page("pages/p3_case_register.py", title="케이스 등록", icon=":material/add:")
case_detail = st.Page("pages/p4_case_detail.py", title="케이스 개요")
viewer = st.Page("pages/p5_viewer.py", title="뷰어 · 처리")
ai_seg = st.Page("pages/p9_ai_segmentation.py", title="AI 병변 분할")
similar = st.Page("pages/p6_similar_search.py", title="유사 병변 검색")
report = st.Page("pages/p7_report.py", title="리포트")
admin = st.Page("pages/p8_admin.py", title="관리", icon=":material/bar_chart:")

if actor is None:
    nav = st.navigation([login])
else:
    # 사이드바에는 목록 화면만 둔다. 케이스 화면(P4~P7)은 케이스 바의 탭으로만 오간다 (ui/case_nav.py).
    menu = [dashboard, case_search]
    if actor.role in ("registrar", "admin"):
        menu.append(case_register)
    if actor.role == "admin":
        menu.append(admin)
    case_pages = [case_detail, viewer, ai_seg, report]
    if actor.role in ("reviewer", "admin"):
        case_pages.append(similar)
    nav = st.navigation(menu + case_pages, position="hidden")
    with st.sidebar:
        show_brand()
        st.caption("업무")
        for page in menu:
            st.page_link(page)
        st.divider()
        show_actor(actor)
        if APP_MODE == "firebase":
            logout_button()

nav.run()
