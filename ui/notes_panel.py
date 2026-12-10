"""메모 패널 (FR-11). 담당: 팀원 1 (11/29 #33 재배정). P4 케이스 상세에서 불러 쓴다.
본인 메모에는 「수정」이 있다 (검토자 + 검토 중일 때만, 고치기 전 내용은 서비스가 revisions에 남김).

    from ui.notes_panel import notes_panel
    notes_panel(actor, case_id)                      # 케이스 메모
    notes_panel(actor, case_id, image_id=..., run_id=...)  # 영상·처리 이력에 연결

권한은 서비스(services.notes)가 확인한다. 입력창을 숨기는 것은 화면 편의일 뿐이다.
session_state에는 입력 중인 글만 두고, 메모 목록은 매번 서비스에서 다시 읽는다.
"""
from zoneinfo import ZoneInfo

import streamlit as st

from services import notes
from services.types import Actor, Status
from ui.common import show_error

KST = ZoneInfo("Asia/Seoul")


def _when(dt) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M") if dt else ""


def _link(note: dict) -> str:
    parts = []
    if note.get("image_id"):
        parts.append(f"영상 {note['image_id']}")
    if note.get("run_id"):
        parts.append(f"처리 {note['run_id'][:8]}")
    return " · ".join(parts)


def _edit_form(actor: Actor, note: dict) -> None:
    """본인 메모 수정. 고치기 전 내용은 서비스가 revisions에 남긴다."""
    note_id = note["note_id"]
    with st.expander("수정"):
        with st.form(key=f"case.note_edit.{note_id}.form"):
            body = st.text_area("메모 고치기", value=note["body"], key=f"case.note_edit.{note_id}",
                                max_chars=notes.MAX_LENGTH)
            if st.form_submit_button("수정 저장"):
                try:
                    notes.edit_note(actor, note_id, body)
                except Exception as e:
                    show_error(e)
                else:
                    st.toast("메모를 고쳤습니다. 이전 내용은 이력에 남았습니다.")
                    st.rerun()


def notes_panel(actor: Actor, case_id: str, *, case_status: str | None = None,
                image_id: str | None = None, run_id: str | None = None) -> None:
    """메모 목록과 입력 칸을 그린다.

    case_status를 넘기면 검토 중이 아닐 때 입력 칸을 숨긴다 (안 넘기면 검토자에게 항상 보임).
    """
    st.subheader("메모")

    try:
        items = notes.list_notes(actor, case_id)
    except Exception as e:
        show_error(e)
        return

    can_write = actor.role == "reviewer" and case_status in (None, Status.IN_REVIEW.value)

    if not items:
        st.caption("아직 메모가 없습니다.")
    for n in items:
        with st.container(border=True):
            edited = n.get("updated_at") and n.get("updated_at") != n.get("created_at")
            meta = " · ".join(x for x in (_when(n.get("created_at")), n.get("author_uid", ""),
                                          _link(n), f"수정됨 {_when(n['updated_at'])}" if edited else "")
                              if x)
            st.caption(meta)
            st.text(n["body"])  # 사용자가 쓴 글은 Markdown으로 해석하지 않는다
            if can_write and n.get("author_uid") == actor.uid:  # 본인 글에만 (최종 검사는 서비스)
                _edit_form(actor, n)

    if not can_write:
        return

    key = f"case.note_input.{case_id}.{image_id or ''}.{run_id or ''}"
    with st.form(key=f"{key}.form", clear_on_submit=True):
        body = st.text_area("새 메모", key=key, max_chars=notes.MAX_LENGTH,
                            placeholder="관찰 소견, 처리 결과에 대한 의견 등")
        if st.form_submit_button("메모 저장"):
            try:
                notes.add_note(actor, case_id, body, image_id=image_id, run_id=run_id)
            except Exception as e:
                show_error(e)
            else:
                st.toast("메모를 저장했습니다.")
                st.rerun()
