"""ui/notes_panel.py 화면 테스트 (Streamlit AppTest). 서비스는 가짜로 바꿔 끼운다."""
from streamlit.testing.v1 import AppTest


def _app(role: str, status: str | None, fail: str = ""):
    """AppTest는 함수 본문만 따로 실행하므로 필요한 것은 안에서 import한다."""
    from datetime import datetime, timezone

    import streamlit as st

    from services import notes
    from services.errors import ValidationError
    from services.types import Actor
    from ui.notes_panel import notes_panel

    saved = st.session_state.setdefault("test.saved", [])

    def list_notes(actor, case_id):
        return [{"note_id": f"n{i}", "body": b, "author_uid": "u-rev",
                 "created_at": datetime(2026, 11, 29, 3, 0, tzinfo=timezone.utc)}
                for i, b in enumerate(saved)]

    def add_note(actor, case_id, body, image_id=None, run_id=None):
        if fail:
            raise ValidationError(fail)
        saved.append(body)
        return "new"

    notes.list_notes, notes.add_note = list_notes, add_note
    notes_panel(Actor(uid="u-1", role=role), "MC-0001", case_status=status)


def run(role, status=None, fail=""):
    at = AppTest.from_function(_app, kwargs={"role": role, "status": status, "fail": fail})
    return at.run()


def test_empty_list_and_form_for_reviewer_in_review():
    at = run("reviewer", "IN_REVIEW")
    assert not at.exception
    assert "아직 메모가 없습니다." in [c.value for c in at.caption]
    assert len(at.text_area) == 1


def test_save_shows_note_with_kst_time():
    at = run("reviewer", "IN_REVIEW")
    at.text_area[0].input("경계가 불규칙함")
    at.button[0].click().run()
    assert not at.exception
    assert [t.value for t in at.text] == ["경계가 불규칙함"]
    assert any("2026-11-29 12:00" in c.value for c in at.caption)  # UTC 03:00 → KST 12:00


def test_service_error_message_is_shown():
    at = run("reviewer", "IN_REVIEW", fail="메모 내용을 입력하세요.")
    at.button[0].click().run()
    assert [e.value for e in at.error] == ["메모 내용을 입력하세요."]


def test_no_form_for_registrar_or_admin():
    for role in ("registrar", "admin"):
        at = run(role, "IN_REVIEW")
        assert len(at.text_area) == 0


def test_no_form_when_not_in_review():
    at = run("reviewer", "DONE")
    assert len(at.text_area) == 0
