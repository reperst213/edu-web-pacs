"""공통 화면 부품 (계획서 17.5). 담당: 팀원 1.

모든 페이지는 맨 위에서 actor = require_actor() 를 호출한다.
서비스 함수 호출은 try/except로 감싸고, 예외는 show_error(e)로 보여준다.

공통 테마 (디자인 캔버스 https://claude.ai/artifact/6zwAxBieky6dd7RjTwj1vp):
- 색은 .streamlit/config.toml [theme] (dark), 안내 띠·글꼴은 show_banner()가 한 번 주입한다 (app.py가 매 실행 한 번 부름).
- 본문 Noto Sans KR, ID·version·수치는 mono()로 IBM Plex Mono.
- 상태 표시는 status_chip(status). 두 함수는 HTML 문자열을 돌려주므로 st.markdown(..., unsafe_allow_html=True)로 쓴다.
  글자는 이스케이프하므로 사용자 입력을 넣어도 HTML로 해석되지 않는다.
"""
import html
import logging

import streamlit as st

from services.errors import AppError
from services.types import ROLE_LABELS, STATUS_LABELS, Actor, Status

BANNER = "교육용 모의 케이스 · 진단용 아님 · 데이터: ISIC 2020 Challenge Dataset (CC BY-NC)"
logger = logging.getLogger("dermapacs")

BANNER_BG = "#0B0D11"
BANNER_FG = "#C9A45C"
STATUS_COLORS: dict[Status, str] = {
    Status.RECEIVED: "#A3ADBB",
    Status.ASSIGNED: "#7FB0FF",
    Status.IN_REVIEW: "#F2C14E",
    Status.NEEDS_REWORK: "#F0905A",
    Status.DONE: "#5CCB9A",
}
UNKNOWN_COLOR = "#6B7380"
MONO_FONT = "'IBM Plex Mono', ui-monospace, monospace"
FONTS_CSS = (
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
    'family=Noto+Sans+KR:wght@400;500;700&family=IBM+Plex+Mono:wght@400;500&display=swap">'
    "<style>html, body, [class*='css'], .stMarkdown, .stText, button, input, textarea "
    "{font-family: 'Noto Sans KR', sans-serif;} .dp-mono {font-family: " + MONO_FONT + ";}</style>"
)


def show_banner() -> None:
    """상단 안내 띠 + 글꼴 CSS. app.py가 매 실행 한 번 부른다."""
    st.markdown(
        FONTS_CSS
        + f'<div style="background:{BANNER_BG};color:{BANNER_FG};padding:6px 12px;'
          f'border-radius:4px;font-size:0.85rem;font-weight:500;">{html.escape(BANNER)}</div>',
        unsafe_allow_html=True)


def status_chip(status: Status | str) -> str:
    """색 점 + 한국어 상태 글자 (HTML). 모르는 값은 회색 점 + 값 그대로."""
    try:
        known = Status(status)
        color, label = STATUS_COLORS[known], STATUS_LABELS[known]
    except ValueError:
        color, label = UNKNOWN_COLOR, str(status)
    return (f'<span style="display:inline-flex;align-items:center;gap:6px;">'
            f'<span style="width:8px;height:8px;border-radius:50%;background:{color};display:inline-block;">'
            f'</span>{html.escape(label)}</span>')


def mono(text) -> str:
    """고정폭 글꼴로 감싼 HTML (ID·version·수치용)."""
    return f'<span class="dp-mono" style="font-family:{MONO_FONT};">{html.escape(str(text))}</span>'



MUTED = "#8A94A3"


def field(label: str, value_html: str) -> str:
    """작은 회색 제목 + 값 (HTML). 값은 이미 안전한 HTML이어야 한다 (mono·status_chip 결과나 escape한 글자)."""
    return (f'<div style="margin-bottom:10px;"><div style="color:{MUTED};font-size:0.78rem;">'
            f'{html.escape(label)}</div><div style="font-size:0.95rem;">{value_html}</div></div>')


def require_actor() -> Actor:
    """로그인한 사용자를 돌려준다. 없으면 안내 후 페이지 실행을 멈춘다."""
    actor = st.session_state.get("auth.actor")
    if actor is None:
        st.warning("로그인이 필요합니다.")
        st.stop()
    return actor


def show_actor(actor: Actor) -> None:
    st.sidebar.caption(f"{ROLE_LABELS[actor.role]} · {actor.email or actor.uid}")


def logout_button() -> None:
    """사이드바 로그아웃 버튼 (firebase 모드). auth. 세션 키를 모두 지우고 P0로 돌아간다."""
    if st.sidebar.button("로그아웃"):
        from services import auth
        auth.sign_out()
        st.rerun()


def show_error(e: Exception) -> None:
    if isinstance(e, AppError):
        st.error(e.message)
    else:
        logger.exception("unexpected error")
        st.error("알 수 없는 오류가 발생했습니다. 다시 시도하고, 반복되면 단톡방에 알려 주세요.")
