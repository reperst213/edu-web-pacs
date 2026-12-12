"""app.py + P0 로그인 화면 테스트 (Streamlit AppTest). 실제 Firebase는 부르지 않는다.

firebase 모드는 저장소(make_repo)·HTTP(requests.post)·토큰 검증(_verify)만 바꿔 끼우고
services.auth의 sign_in / get_actor / sign_out은 진짜를 쓴다.
"""
import importlib.util
from pathlib import Path

import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import auth, bootstrap
from services.types import Actor

APP = str(Path(__file__).resolve().parents[1] / "app.py")

USERS = {
    "u-rev": {"email": "rev@x.test", "role": "reviewer", "active": True},
    "u-off": {"email": "off@x.test", "role": "reviewer", "active": False},
    "u-adm": {"email": "adm@x.test", "role": "admin", "active": True},
}
PASSWORD = "right-pw"

HAS_FIRESTORE_REPO = importlib.util.find_spec("repositories.firestore_repo") is not None


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.content = status, body, b"x"

    def json(self):
        return self._body


def fake_post(url, params=None, json=None, data=None, timeout=None):
    if url == auth.SIGN_IN_URL:
        uid = next((u for u, d in USERS.items() if d["email"] == json["email"]), None)
        if uid is None or json["password"] != PASSWORD:
            return Resp(400, {"error": {"message": "INVALID_LOGIN_CREDENTIALS"}})
        return Resp(200, {"localId": uid, "email": json["email"], "idToken": f"tok-{uid}",
                          "refreshToken": "rt", "expiresIn": "3600"})
    raise AssertionError(url)


@pytest.fixture(autouse=True)
def clean():
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()
    bootstrap.configure_services(None)


@pytest.fixture
def firebase(monkeypatch):
    repo = MemoryRepository()
    for uid, doc in USERS.items():
        repo.create("users", uid, doc)
    monkeypatch.setenv("APP_MODE", "firebase")
    monkeypatch.setenv("DEPLOY", "1")
    monkeypatch.setenv("FIREBASE_WEB_API_KEY", "test-key")
    monkeypatch.setattr(bootstrap, "make_repo", lambda mode: repo)
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(auth, "_verify", lambda token: token.removeprefix("tok-"))
    return repo


def start(state: dict | None = None) -> AppTest:
    """새 AppTest로 app.py를 한 번 실행한다.

    AppTest는 pages/ 폴더가 있으면 두 번째 실행부터 app.py 대신 페이지만 다시 돌린다
    (실제 앱은 st.navigation이 pages/를 무시해서 괜찮음). 그래서 단계마다 새로 시작하고
    세션 값(state)을 넘겨 준다.
    """
    at = AppTest.from_file(APP, default_timeout=20)
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at.run()


def titles(at):
    return [t.value for t in at.title]


def log_in(at, email, password=PASSWORD):
    at.text_input[0].input(email)
    at.text_input[1].input(password)
    return at.button[0].click().run()


def next_visit(at) -> AppTest:
    """같은 브라우저 세션으로 다음 화면을 연다 (auth. 키를 넘김)."""
    keys = ("auth.session", "auth.notice", "auth.last_email")
    return start({k: at.session_state[k] for k in keys if k in at.session_state})


def buttons(at):
    return [b.label for b in at.sidebar.button]


# ── 모드 확인 ────────────────────────────────────────────

def test_local_mode_uses_role_picker(monkeypatch):
    monkeypatch.setenv("APP_MODE", "local")
    monkeypatch.setenv("DEPLOY", "0")
    at = start()
    assert not at.exception
    assert titles(at) == ["작업 목록"]  # 12/12 PACS형: 대시보드 → 작업 목록
    assert [s.label for s in at.sidebar.selectbox] == ["로컬 개발 모드 · 역할"]
    assert "로그아웃" not in buttons(at)


def test_local_mode_configures_memory_repo(monkeypatch):
    monkeypatch.setenv("APP_MODE", "local")
    monkeypatch.setenv("DEPLOY", "0")
    start()
    assert isinstance(auth._repo, MemoryRepository)


def test_deploy_refuses_local_mode(monkeypatch):
    monkeypatch.setenv("APP_MODE", "local")
    monkeypatch.setenv("DEPLOY", "1")
    at = start()
    assert [e.value for e in at.error] == [
        "배포 환경(DEPLOY=1)에서는 로컬 개발 모드로 시작할 수 없습니다. .env의 APP_MODE를 확인하세요."]
    assert titles(at) == []


def test_unknown_app_mode(monkeypatch):
    monkeypatch.setenv("APP_MODE", "fierbase")
    at = start()
    assert "APP_MODE는 local 또는 firebase" in at.error[0].value


@pytest.mark.skipif(HAS_FIRESTORE_REPO, reason="firestore_repo가 생기면 이 안내는 안 나옴")
def test_firebase_without_firestore_repo(monkeypatch):
    monkeypatch.setenv("APP_MODE", "firebase")
    monkeypatch.setenv("DEPLOY", "0")
    at = start()
    assert "firestore_repo.py)가 아직 없습니다" in at.error[0].value


# ── firebase 모드 로그인 ─────────────────────────────────

def test_only_login_page_before_sign_in(firebase):
    at = start()
    assert not at.exception
    assert titles(at) == ["로그인"]
    assert len(at.sidebar.selectbox) == 0


def test_wrong_password_shows_reason_and_stays(firebase):
    at = log_in(start(), "rev@x.test", "wrong")
    assert [e.value for e in at.error] == ["이메일 또는 비밀번호가 올바르지 않습니다."]
    assert "auth.session" not in at.session_state
    again = next_visit(at)
    assert titles(again) == ["로그인"]
    assert again.text_input[0].value == "rev@x.test"  # 이메일은 다시 안 써도 됨


def test_empty_input(firebase):
    at = log_in(start(), "", "")
    assert [e.value for e in at.error] == ["이메일과 비밀번호를 입력하세요."]


def test_sign_in_opens_role_menu(firebase):
    at = log_in(start(), "rev@x.test")
    assert not at.error
    after = next_visit(at)
    assert not after.exception
    assert titles(after) == ["작업 목록"]
    assert "로그아웃" in buttons(after)
    assert after.session_state["auth.actor"].uid == "u-rev"


def test_inactive_account_is_refused(firebase):
    at = log_in(start(), "off@x.test")
    assert [e.value for e in at.error] == ["사용할 수 없는 계정입니다. 관리자에게 문의하세요."]
    assert "auth.session" not in at.session_state
    assert titles(next_visit(at)) == ["로그인"]


def test_role_removed_after_login_sends_back_to_login(firebase):
    at = log_in(start(), "rev@x.test")
    firebase.update("users", "u-rev", {"role": "superuser"})  # 관리자가 역할을 바꿈
    after = next_visit(at)
    assert titles(after) == ["로그인"]
    assert [e.value for e in after.error] == ["역할이 지정되지 않은 계정입니다. 관리자에게 문의하세요."]
    assert "auth.session" not in after.session_state


def test_forged_session_uid_is_ignored(firebase):
    """세션에 적힌 uid가 아니라 검증된 토큰의 uid로 actor를 만든다."""
    at = log_in(start(), "rev@x.test")
    s = at.session_state["auth.session"]
    s.uid = "u-adm"
    after = start({"auth.session": s})
    assert after.session_state["auth.actor"] == Actor(uid="u-rev", role="reviewer", email="rev@x.test")


def test_local_mode_has_no_logout(monkeypatch):
    monkeypatch.setenv("APP_MODE", "local")
    monkeypatch.setenv("DEPLOY", "0")
    assert "로그아웃" not in buttons(start())


# ── 로그아웃 버튼 (ui.common.logout_button) ─────────────────

def _logout_app():
    import streamlit as st

    from ui.common import logout_button

    if "test.started" not in st.session_state:  # 처음 한 번만 로그인된 것처럼 채운다
        st.session_state["test.started"] = True
        st.session_state["auth.session"] = "s"
        st.session_state["auth.actor"] = "a"
        st.session_state["case.keep"] = 1
    logout_button()


def test_logout_clears_only_auth_keys():
    at = AppTest.from_function(_logout_app).run()
    assert "auth.session" in at.session_state
    at.sidebar.button[0].click().run()
    assert "auth.session" not in at.session_state
    assert "auth.actor" not in at.session_state
    assert at.session_state["case.keep"] == 1
