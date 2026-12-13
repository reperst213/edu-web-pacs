"""P5 뷰어 · 처리: 케이스 ID 입력칸 대신 current_case + 케이스 바 (12/12 PACS형, 팀장 적용 #110).

처리·ROI·태그 등 본문은 그대로라 여기서는 케이스를 고르는 부분만 본다.
"""
from test_worklist import REV, add, page, repo  # noqa: F401  (repo는 fixture)

from services.types import Status

P5 = "pages/p5_viewer.py"


def test_no_case_points_to_lists_instead_of_input(repo):
    at = page(P5, REV)
    assert not at.exception
    assert not any(t.label == "케이스 ID" for t in at.text_input)
    assert any("열린 케이스가 없습니다" in i.value for i in at.info)


def test_case_from_url_shows_case_bar(repo):
    add(repo, "MC-0001", Status.IN_REVIEW)
    at = page(P5, REV, case_id="MC-0001")
    assert not at.exception
    labels = {b.label for b in at.button}
    assert {"개요", "뷰어 · 처리", "리포트"} <= labels  # 케이스 바 탭
    assert any("등록된 영상이 없습니다" in i.value for i in at.info)


def test_remembered_case_is_used_without_url(repo):
    add(repo, "MC-0001", Status.IN_REVIEW)
    from streamlit.testing.v1 import AppTest
    from test_worklist import ROOT
    at = AppTest.from_file(str(ROOT / P5), default_timeout=10)
    at.session_state["auth.actor"] = REV
    at.session_state["auth.case.current"] = "MC-0001"
    at.run()
    assert not at.exception
    assert at.query_params["case_id"] == "MC-0001"
