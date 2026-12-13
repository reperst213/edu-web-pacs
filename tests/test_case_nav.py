"""ui.case_nav 테스트 (12/12 PACS형): 행 클릭으로 열기, 케이스 유지, 이전·다음 케이스. 담당: 팀원 1.

AppTest는 st.dataframe의 행 선택을 흉내 내지 못해서, 표가 돌려주는 선택 결과와 switch_page만 바꿔 끼운다.
"""
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from ui import case_nav

ROWS_SCRIPT = """
from ui.case_nav import P2, case_table
case_table([{"케이스 ID": "MC-0001"}, {"케이스 ID": "MC-0002"}, {"케이스 ID": "MC-0003"}], "t", origin=P2)
"""

CURRENT_SCRIPT = """
import streamlit as st
from ui.case_nav import current_case
st.write("case", current_case())
"""


@pytest.fixture
def switched(monkeypatch):
    calls = []
    monkeypatch.setattr("streamlit.switch_page", lambda page, query_params=None: calls.append((page, query_params)))
    return calls


def picking(monkeypatch, row):
    """st.dataframe이 row 번째 행이 눌린 것처럼 돌려주게 한다."""
    monkeypatch.setattr("streamlit.dataframe",
                        lambda *a, **k: SimpleNamespace(selection=SimpleNamespace(rows=[row] if row is not None else [])))


def test_click_row_opens_case_and_remembers_list(monkeypatch, switched):
    picking(monkeypatch, 1)
    at = AppTest.from_string(ROWS_SCRIPT).run()
    assert not at.exception
    assert switched == [(case_nav.P4, {"case_id": "MC-0002"})]
    assert at.session_state[case_nav.CURRENT] == "MC-0002"
    assert at.session_state[case_nav.CASE_LIST] == ["MC-0001", "MC-0002", "MC-0003"]
    assert at.session_state[case_nav.ORIGIN] == case_nav.P2
    assert at.session_state["auth.table_gen.t"] == 1  # 돌아왔을 때 남은 선택으로 다시 열리지 않게 표 key를 바꿈


def test_click_cell_opens_case(monkeypatch, switched):
    """행 선택 칸이 아니라 표의 칸(예: 케이스 ID)을 눌러도 그 행의 케이스가 열린다."""
    monkeypatch.setattr("streamlit.dataframe", lambda *a, **k: SimpleNamespace(
        selection=SimpleNamespace(rows=[], columns=[], cells=[(2, "케이스 ID")])))
    at = AppTest.from_string(ROWS_SCRIPT).run()
    assert not at.exception
    assert switched == [(case_nav.P4, {"case_id": "MC-0003"})]


def test_no_click_shows_hint_only(monkeypatch, switched):
    picking(monkeypatch, None)
    at = AppTest.from_string(ROWS_SCRIPT).run()
    assert not at.exception and switched == []
    assert any("행을 누르면" in c.value for c in at.caption)


def test_empty_rows():
    at = AppTest.from_string('from ui.case_nav import case_table\ncase_table([], "e")').run()
    assert [c.value for c in at.caption] == ["해당하는 케이스가 없습니다."]


def test_current_case_prefers_url_then_session():
    at = AppTest.from_string(CURRENT_SCRIPT)
    at.session_state[case_nav.CURRENT] = "MC-0001"
    at.query_params["case_id"] = "MC-0009"
    at.run()
    assert "MC-0009" in at.markdown[0].value and at.session_state[case_nav.CURRENT] == "MC-0009"

    at = AppTest.from_string(CURRENT_SCRIPT)
    at.session_state[case_nav.CURRENT] = "MC-0001"
    at.run()
    assert "MC-0001" in at.markdown[0].value and at.query_params["case_id"] == "MC-0001"


def test_current_case_without_any_case_points_to_lists():
    at = AppTest.from_string(CURRENT_SCRIPT).run()
    assert not at.exception
    assert any("열린 케이스가 없습니다" in i.value for i in at.info)
    assert [b.label for b in at.button] == ["작업 목록으로"]
    assert not at.markdown  # current_case 뒤의 코드는 돌지 않음 (st.stop)


def test_neighbors():
    at = AppTest.from_string("""
import streamlit as st
from ui.case_nav import CASE_LIST, _neighbors
st.session_state[CASE_LIST] = ["MC-0001", "MC-0002", "MC-0003"]
st.write(repr([_neighbors("MC-0001"), _neighbors("MC-0002"), _neighbors("MC-0003"), _neighbors("MC-0009")]))
""").run()
    assert at.markdown[0].value == repr([(None, "MC-0002", 1, 3), ("MC-0001", "MC-0003", 2, 3),
                                         ("MC-0002", None, 3, 3), (None, None, 0, 0)])
