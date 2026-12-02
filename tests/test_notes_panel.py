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


# ── 수정 버튼 (#33 2단계) ────────────────────────────────

def _edit_app(role: str, status: str | None, uid: str = "u-1", fail: str = ""):
    from datetime import datetime, timezone

    import streamlit as st

    from services import notes
    from services.errors import ValidationError
    from services.types import Actor
    from ui.notes_panel import notes_panel

    t0 = datetime(2026, 11, 29, 3, 0, tzinfo=timezone.utc)
    store = st.session_state.setdefault("test.notes", {
        "mine": {"body": "내 메모", "author_uid": "u-1", "updated_at": t0},
        "other": {"body": "남의 메모", "author_uid": "u-2", "updated_at": t0},
    })

    def list_notes(actor, case_id):
        return [{"note_id": k, "created_at": t0, **v} for k, v in store.items()]

    def edit_note(actor, note_id, body):
        if fail:
            raise ValidationError(fail)
        store[note_id] = {**store[note_id], "body": body,
                          "updated_at": datetime(2026, 11, 29, 4, 0, tzinfo=timezone.utc)}

    notes.list_notes, notes.edit_note = list_notes, edit_note
    notes_panel(Actor(uid=uid, role=role), "MC-0001", case_status=status)


def run_edit(role, status="IN_REVIEW", uid="u-1", fail=""):
    return AppTest.from_function(_edit_app, kwargs={"role": role, "status": status, "uid": uid,
                                                    "fail": fail}).run()


def test_edit_button_only_on_my_note():
    at = run_edit("reviewer")
    assert not at.exception
    assert [e.label for e in at.expander] == ["수정"]           # 내 메모 하나에만
    assert [b.label for b in at.button] == ["수정 저장", "메모 저장"]


def test_edit_saves_and_shows_edited_mark():
    at = run_edit("reviewer")
    [t for t in at.text_area if t.label == "메모 고치기"][0].input("고친 메모")
    [b for b in at.button if b.label == "수정 저장"][0].click().run()
    assert not at.exception
    assert "고친 메모" in [t.value for t in at.text]
    assert any("수정됨 2026-11-29 13:00" in c.value for c in at.caption)  # UTC 04:00 → KST


def test_edit_error_message_is_shown():
    at = run_edit("reviewer", fail="완료된 케이스의 메모는 고칠 수 없습니다.")
    [b for b in at.button if b.label == "수정 저장"][0].click().run()
    assert [e.value for e in at.error] == ["완료된 케이스의 메모는 고칠 수 없습니다."]


def test_no_edit_button_when_not_in_review_or_not_reviewer():
    assert len(run_edit("reviewer", status="DONE").expander) == 0
    assert len(run_edit("admin", uid="u-1").expander) == 0
    assert len(run_edit("reviewer", uid="u-3").expander) == 0   # 내 메모가 없음
