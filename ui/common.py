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

BANNER_BG = "#111315"   # 바탕과 같게: 안내 띠는 눈에 띄지 않는 한 줄
BANNER_FG = "#7D838A"
STATUS_COLORS: dict[Status, str] = {
    # 채도를 낮춘 색 (상태 점에만 쓴다)
    Status.RECEIVED: "#8E949B",
    Status.ASSIGNED: "#7D9CC4",
    Status.IN_REVIEW: "#C4A66A",
    Status.NEEDS_REWORK: "#C48A73",
    Status.DONE: "#7FA58C",
}
UNKNOWN_COLOR = "#5F656C"
LINE = "#25282C"        # 선·패널 테두리
CHIP_TEXT = "#C9CDD2"
MONO_FONT = "'IBM Plex Mono', ui-monospace, monospace"
FONTS_CSS = (
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
    'family=Noto+Sans+KR:wght@400;500;700&family=IBM+Plex+Mono:wght@400;500&display=swap">'
    "<style>html, body, [class*='css'], .stMarkdown, .stText, button, input, textarea "
    "{font-family: 'Noto Sans KR', sans-serif;} .dp-mono {font-family: " + MONO_FONT + ";}"
    # PACS형 화면 (디자인 캔버스 12/12): 제목을 작게, 본문을 촘촘하게, 선·패널 색을 캔버스에 맞춘다
    "h1 {font-size: 1.35rem !important; font-weight: 700 !important; padding-top: 0.25rem !important;}"
    "h2 {font-size: 1.05rem !important;} h3 {font-size: 0.95rem !important;}"
    ".block-container {padding-top: 4.25rem !important; max-width: 100% !important;}"  # 위 머리줄(stHeader)에 가리지 않게
    "[data-testid='stSidebar'] {background: #111315; border-right: 1px solid #25282C;}"
    "[data-testid='stVerticalBlockBorderWrapper'] {border-color: #25282C !important;}"
    "hr {border-color: #25282C !important; margin: 0.5rem 0 1rem !important;}"
    "h1, h2, h3 {font-weight: 600 !important;}"
    # 알림(st.success·info·warning): 색 상자 대신 회색 바탕 + 왼쪽 가는 선 (12/12 미니멀)
    "[data-testid='stAlert'] > div {background: #181A1D !important; color: #C9CDD2 !important;"
    " border: 0 !important; border-left: 2px solid #3A3F45 !important; border-radius: 4px !important;}"
    "[data-testid='stAlert'] svg {display: none;}"
    "[data-testid='stAlertContentError'], [data-testid='stAlertContentError'] p {color: #D9A08C !important;}"
    # 케이스 바 탭: 상자 버튼 대신 밑줄 탭 (선택 탭 = primary)
    ".st-key-auth_bar_tabs button {background: transparent !important; border: 0 !important;"
    " border-bottom: 2px solid transparent !important; border-radius: 0 !important; color: #8E949B !important;"
    " box-shadow: none !important; padding: 6px 2px !important; min-height: 0 !important;}"
    ".st-key-auth_bar_tabs button[data-testid='stBaseButton-primary'] {color: #E4E6E9 !important;"
    " border-bottom-color: #E4E6E9 !important; font-weight: 600 !important;}"
    ".st-key-auth_bar_tabs button:hover {color: #E4E6E9 !important;}"
    # 케이스 바 상태 칸: 사유 입력 폼을 상자 없이
    ".st-key-auth_bar_actions [data-testid='stForm'] {border: 0 !important; padding: 0 !important;}"
    "</style>"
)


def show_banner() -> None:
    """상단 안내 띠 + 글꼴 CSS. app.py가 매 실행 한 번 부른다."""
    st.markdown(
        FONTS_CSS
        + f'<div style="background:{BANNER_BG};color:{BANNER_FG};padding:4px 0;'
          f'border-bottom:1px solid {LINE};font-size:0.78rem;">{html.escape(BANNER)}</div>',
        unsafe_allow_html=True)


def show_brand() -> None:
    """사이드바 맨 위 이름 (로고 대신 글자)."""
    st.markdown('<div style="font-weight:700;font-size:1rem;padding:0 0 8px;">DermaPACS'
                '<span style="color:#7D838A;font-weight:500;">-Edu</span></div>', unsafe_allow_html=True)


def status_chip(status: Status | str) -> str:
    """색 점 + 한국어 상태 글자 (HTML). 모르는 값은 회색 점 + 값 그대로."""
    try:
        known = Status(status)
        color, label = STATUS_COLORS[known], STATUS_LABELS[known]
    except ValueError:
        color, label = UNKNOWN_COLOR, str(status)
    return (f'<span style="display:inline-flex;align-items:center;gap:6px;padding:1px 8px;border-radius:999px;'
            f'border:1px solid #2E3237;color:{CHIP_TEXT};font-size:0.8rem;white-space:nowrap;">'
            f'<span style="width:6px;height:6px;border-radius:50%;background:{color};display:inline-block;">'
            f'</span>{html.escape(label)}</span>')


ALGO_LABELS = {"A1": "A1 색 보정", "A2": "A2 털 제거", "A3": "A3 병변 분할", "PIPELINE": "A1→A2→A3"}


def run_text(run: dict, names: dict[str, str] | None = None) -> str:
    """처리 이력 한 줄 (화면용): 'A1 색 보정 · 0404568 · 2026-12-12 13:07'. 내부 ID 대신 사람이 읽는 이름.

    알고리즘·시각이 둘 다 없으면 구별할 수 있게 처리 ID 앞 8자리를 앞에 둔다.
    """
    from services import reports
    algo = ALGO_LABELS.get(run.get("algorithm"), run.get("algorithm") or "")
    image_id = run.get("image_id") or ""
    image = (names or {}).get(image_id, image_id).removeprefix("ISIC_")
    when = reports.format_kst(run.get("created_at")) if run.get("created_at") else ""
    parts = [algo, image, when]
    if not algo and not when:
        parts.insert(0, (run.get("_id") or "")[:8])
    return " · ".join(p for p in parts if p)


def mono(text) -> str:
    """고정폭 글꼴로 감싼 HTML (ID·version·수치용)."""
    return f'<span class="dp-mono" style="font-family:{MONO_FONT};white-space:nowrap;">{html.escape(str(text))}</span>'



MUTED = "#8E949B"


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
