"""P4 케이스 개요 (계획서 9장, 디자인 캔버스 "P4 케이스 개요", 12/12 PACS형). 담당: 팀원 4 · 12/5 → 화면 팀원 1 (#110).

- 케이스는 ui.case_nav.current_case(): 주소 ?case_id= → 이번 세션에 연 케이스. 입력칸을 띄우지 않는다.
- 맨 위 케이스 바: 돌아가기·이전/다음 케이스, ID·상태·정보, 상태 변경 버튼, 개요·뷰어·유사 병변·리포트 탭.
- 본문: 왼쪽 영상(썸네일 격자)·메모, 오른쪽 처리 이력·변경 이력.
"""
import numpy as np
import streamlit as st
from PIL import Image

from services import images, processing, reports, review
from services.errors import AppError
from ui.case_nav import P5, case_bar, current_case
from ui.common import require_actor, run_text, show_error
from ui.notes_panel import notes_panel  # 팀원 1 (#43)
from ui.review_panels import fmt_time, status_label

THUMB = 160        # 썸네일 긴 변(px)
MAX_THUMBS = 12    # 처리용 사본을 읽으므로 한 화면에 이만큼만 (서버 RAM 2GB)

THUMB_COLS = 4  # 6칸이면 좁은 화면에서 파일 이름이 세 줄로 쪼개짐


def thumb_caption(doc: dict) -> str:
    """썸네일 아래 이름. ISIC 사진은 번호만 (ISIC_0245258 → 0245258) 보여 줄바꿈을 막는다."""
    name = doc.get("source_name") or doc["_id"]
    return name.removeprefix("ISIC_")


def history_list(actor, case_id: str) -> None:
    """변경 이력을 좁은 칸에 맞게 한 건에 두 줄로: '접수 → 배정' / 실행자 · 시각 · 사유."""
    from services import auth
    try:
        events = review.list_events(actor, case_id)
    except AppError as e:
        show_error(e)
        return
    if not events:
        st.caption("변경 이력이 없습니다.")
        return
    try:
        emails = auth.user_emails([e.get("actor_uid") for e in events])
    except Exception:
        emails = {}
    for e in reversed(events[-8:]):  # 최근 것부터 8건
        who = emails.get(e.get("actor_uid"), e.get("actor_uid") or "-")
        st.markdown(f"**{status_label(e.get('from_status'))} → {status_label(e.get('to_status'))}**")
        when = fmt_time(e.get("at")).replace("-", "\u2011").replace(" ", "\u00a0")  # 날짜가 줄 중간에서 쪼개지지 않게
        st.caption(" · ".join(x for x in (who, when, e.get("reason") or "") if x))


actor = require_actor()
case_id = current_case()

flash = st.session_state.pop("review.flash", None)
if flash:
    st.success(flash)

try:
    case = review.load_case(actor, case_id)
except AppError as e:
    show_error(e)
    st.stop()

case_bar(actor, case, "개요")

main, side = st.columns([3, 2], gap="large")
with main:
    with st.container(border=True):
        head, link = st.columns([3, 2], vertical_alignment="center")
        head.markdown(f"**영상** · {case.get('image_count', 0)}장")
        try:
            image_docs = sorted(processing.list_case_images(actor, case_id),
                                key=lambda d: d.get("source_name") or d["_id"])
        except AppError as e:
            show_error(e)
            image_docs = []
        if link.button("뷰어에서 열기 →", type="tertiary", disabled=not image_docs, key="auth.p4.viewer"):
            st.switch_page(P5, query_params={"case_id": case_id})
        if image_docs:
            cols = st.columns(THUMB_COLS)
            for i, doc in enumerate(image_docs[:MAX_THUMBS]):
                try:
                    thumb = Image.fromarray(images.load_preview(actor, doc["_id"]))
                    thumb.thumbnail((THUMB, THUMB))
                    cols[i % THUMB_COLS].image(np.asarray(thumb), caption=thumb_caption(doc), width="stretch")
                except Exception:
                    cols[i % THUMB_COLS].caption(f"{doc['_id']} (미리보기 없음)")
            if len(image_docs) > MAX_THUMBS:
                st.caption(f"외 {len(image_docs) - MAX_THUMBS}장은 뷰어에서 볼 수 있습니다.")
        else:
            st.caption("등록된 영상이 없습니다.")
    with st.container(border=True):
        notes_panel(actor, case_id, case_status=case["status"])  # "메모" 제목은 패널이 그린다

with side:
    with st.container(border=True):
        st.markdown("**처리 이력**")
        try:
            runs = reports.list_committed_runs(actor, case_id)
        except AppError as e:
            show_error(e)
            runs = []
        names = {d["_id"]: d.get("source_name") or d["_id"] for d in image_docs}
        if runs:
            for run in reversed(runs[-6:]):  # 최근 것부터 6개
                st.caption(run_text(run, names))
        else:
            st.caption("완료된 처리 이력이 없습니다. 뷰어에서 처리하면 여기에 남습니다.")
    with st.container(border=True):
        st.markdown("**변경 이력**")
        history_list(actor, case_id)
