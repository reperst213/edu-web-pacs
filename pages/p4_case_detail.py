"""P4 케이스 상세 (계획서 9장, 디자인 캔버스 "케이스 상세"). 담당: 팀원 4 · 12/5 → 화면 정리 팀원 1 (12/10 디자인 분담 변경).

주소 ?case_id=MC-0001 로 케이스를 받는다 (P1·P2에서 ui.review_panels.open_case()로 이동).
한 화면에: 맨 위(ID · 상태 칩 · version · 상태 변경) → 정보 → 영상 썸네일·이동 버튼 → 메모 | 변경 이력.
"""
import html

import numpy as np
import streamlit as st
from PIL import Image

from services import auth, cases, images, processing, review
from services.errors import AppError
from ui.common import field, mono, require_actor, show_error, status_chip
from ui.notes_panel import notes_panel  # 팀원 1 (#43)
from ui.review_panels import event_history, fmt_time, status_buttons

THUMB = 160        # 썸네일 긴 변(px)
MAX_THUMBS = 12    # 처리용 사본을 읽으므로 한 화면에 이만큼만 (서버 RAM 2GB)

actor = require_actor()
st.title("케이스 상세")

case_id = st.text_input("케이스 ID", value=st.query_params.get("case_id", ""),
                        placeholder="MC-0001", key="review.case_input").strip()
if not case_id:
    st.info("대시보드나 케이스 검색에서 케이스를 고르거나, 케이스 ID를 입력하세요.")
    st.stop()
st.query_params["case_id"] = case_id

flash = st.session_state.pop("review.flash", None)
if flash:
    st.success(flash)

try:
    case = review.load_case(actor, case_id)
except AppError as e:
    show_error(e)
    st.stop()

# ── 맨 위: ID · 상태 · version · 상태 변경 ─────────────────────
head, actions = st.columns([3, 2], vertical_alignment="center")
head.markdown(f'<div style="font-size:1.5rem;font-weight:700;">{mono(case_id)}</div>'
              f'<div style="margin-top:4px;">{status_chip(case.get("status"))} · {mono("v" + str(case.get("version")))}</div>',
              unsafe_allow_html=True)
with actions:
    try:
        status_buttons(actor, case)
    except Exception as e:
        show_error(e)

# ── 정보 ─────────────────────────────────────────────────────
try:
    emails = auth.user_emails([case.get("assignee_uid"), case.get("registered_by")])
except Exception:
    emails = {}
assignee = case.get("assignee_uid")
registered = case.get("registered_by")
c1, c2, c3, c4 = st.columns(4)
c1.markdown(field("검사 구분", html.escape(cases.EXAM_TYPES.get(case.get("exam_type"), case.get("exam_type") or "-"))),
            unsafe_allow_html=True)
c2.markdown(field("부위", html.escape(cases.body_site_label(case.get("body_site")))), unsafe_allow_html=True)
c3.markdown(field("담당 검토자", html.escape(emails.get(assignee, assignee) if assignee else "미배정")),
            unsafe_allow_html=True)
c4.markdown(field("등록", html.escape(f"{emails.get(registered, registered or '-')} · "
                                      f"{fmt_time(case.get('registered_at'))}")), unsafe_allow_html=True)

# ── 영상 ─────────────────────────────────────────────────────
st.subheader(f"영상 · {case.get('image_count', 0)}장")
try:
    image_docs = processing.list_case_images(actor, case_id)
except AppError as e:
    show_error(e)
    image_docs = []
if image_docs:
    cols = st.columns(6)
    for i, doc in enumerate(image_docs[:MAX_THUMBS]):
        try:
            thumb = Image.fromarray(images.load_preview(actor, doc["_id"]))
            thumb.thumbnail((THUMB, THUMB))
            cols[i % 6].image(np.asarray(thumb), caption=doc.get("source_name") or doc["_id"], width="stretch")
        except Exception:
            cols[i % 6].caption(f"{doc['_id']} (미리보기 없음)")
    if len(image_docs) > MAX_THUMBS:
        st.caption(f"외 {len(image_docs) - MAX_THUMBS}장은 뷰어에서 볼 수 있습니다.")
else:
    st.caption("등록된 영상이 없습니다.")

b1, b2, b3, _ = st.columns([1, 1, 1, 3])
if b1.button("뷰어에서 열기", type="primary", disabled=not image_docs):
    st.switch_page("pages/p5_viewer.py", query_params={"case_id": case_id})
if b2.button("리포트"):
    st.switch_page("pages/p7_report.py", query_params={"case_id": case_id})
if b3.button("유사 병변 검색", disabled=not image_docs):
    st.switch_page("pages/p6_similar_search.py", query_params={"case_id": case_id})

# ── 메모 | 변경 이력 ─────────────────────────────────────────
memo, history = st.columns([3, 2])
with memo:
    notes_panel(actor, case_id, case_status=case["status"])  # "메모" 제목은 패널이 그린다
with history:
    st.subheader("변경 이력")
    event_history(actor, case_id)
