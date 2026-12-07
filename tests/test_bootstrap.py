"""services.bootstrap 테스트: 모드 확인과 저장소 주입 자리."""
import importlib.util

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, auth, bootstrap

HAS_FIRESTORE_REPO = importlib.util.find_spec("repositories.firestore_repo") is not None


@pytest.fixture(autouse=True)
def reset():
    yield
    bootstrap.configure_services(None)


@pytest.mark.parametrize("mode,deploy", [("local", False), ("firebase", False), ("firebase", True)])
def test_allowed_modes(mode, deploy):
    bootstrap.check_mode(mode, deploy)


def test_deploy_refuses_local():
    with pytest.raises(bootstrap.SetupError, match="DEPLOY=1"):
        bootstrap.check_mode("local", True)


@pytest.mark.parametrize("mode", ["", "Local", "prod"])
def test_unknown_mode(mode):
    with pytest.raises(bootstrap.SetupError, match="APP_MODE는"):
        bootstrap.check_mode(mode, False)


def test_local_repo_is_memory():
    assert isinstance(bootstrap.make_repo("local"), MemoryRepository)


@pytest.mark.skipif(HAS_FIRESTORE_REPO, reason="firestore_repo가 생기면 이 안내는 안 나옴")
def test_firebase_repo_missing_is_explained():
    with pytest.raises(bootstrap.SetupError, match="APP_MODE=local로 실행"):
        bootstrap.make_repo("firebase")


def test_configure_services_sets_same_repo():
    repo = MemoryRepository()
    done = bootstrap.configure_services(repo)
    assert {"services.audit", "services.auth"} <= set(done)
    assert audit._repo is repo and auth._repo is repo
    bootstrap.configure_services(None)
    assert audit._repo is None and auth._repo is None


# ── #55: 키 경로가 틀리면 traceback 대신 SetupError 안내 ──────────────

@pytest.fixture
def fake_firestore(monkeypatch):
    """FirestoreRepository()를 바꿔 끼운다. calls로 실제로 만들려 했는지 본다."""
    from repositories import firestore_repo
    calls = []

    def make(behavior):
        def ctor(*a, **k):
            calls.append(1)
            if isinstance(behavior, Exception):
                raise behavior
            return behavior
        monkeypatch.setattr(firestore_repo, "FirestoreRepository", ctor)
        return calls
    return make


@pytest.mark.skipif(not HAS_FIRESTORE_REPO, reason="firestore_repo 필요")
def test_firebase_key_path_missing_is_explained(monkeypatch, tmp_path, fake_firestore):
    calls = fake_firestore(object())
    missing = tmp_path / "nope" / "sa.json"
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(missing))
    with pytest.raises(bootstrap.SetupError, match="키 파일을 찾을 수 없습니다") as e:
        bootstrap.make_repo("firebase")
    assert str(missing) in e.value.message and "서버 `.env`" in e.value.message
    assert calls == []  # 연결을 시도하지 않음


@pytest.mark.skipif(not HAS_FIRESTORE_REPO, reason="firestore_repo 필요")
@pytest.mark.parametrize("value", [None, "", "  "])
def test_firebase_key_path_unset_is_explained(monkeypatch, fake_firestore, value):
    fake_firestore(object())
    if value is None:
        monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    else:
        monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", value)
    with pytest.raises(bootstrap.SetupError, match="GOOGLE_APPLICATION_CREDENTIALS"):
        bootstrap.make_repo("firebase")


@pytest.mark.skipif(not HAS_FIRESTORE_REPO, reason="firestore_repo 필요")
def test_firebase_bad_key_file_is_explained(monkeypatch, tmp_path, fake_firestore):
    from google.auth.exceptions import DefaultCredentialsError
    key = tmp_path / "sa.json"
    key.write_text("{}")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(key))
    for err in (DefaultCredentialsError("bad"), ValueError("Invalid service account")):
        fake_firestore(err)
        with pytest.raises(bootstrap.SetupError, match="키 파일로 Firebase에 연결할 수 없습니다") as e:
            bootstrap.make_repo("firebase")
        assert str(key) in e.value.message


@pytest.mark.skipif(not HAS_FIRESTORE_REPO, reason="firestore_repo 필요")
def test_firebase_ok_returns_repo(monkeypatch, tmp_path, fake_firestore):
    key = tmp_path / "sa.json"
    key.write_text("{}")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(key))
    sentinel = object()
    fake_firestore(sentinel)
    assert bootstrap.make_repo("firebase") is sentinel


@pytest.mark.skipif(not HAS_FIRESTORE_REPO, reason="firestore_repo 필요")
def test_app_shows_key_path_reason_on_start(monkeypatch, tmp_path):
    """키 경로가 틀린 채 firebase 모드로 켜면 화면에 원인 문장이 보이고 traceback은 없다 (#55 완료 조건)."""
    from pathlib import Path as _Path

    import streamlit as st
    from streamlit.testing.v1 import AppTest

    missing = tmp_path / "sa.json"
    monkeypatch.setenv("APP_MODE", "firebase")
    monkeypatch.setenv("DEPLOY", "1")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(missing))
    st.cache_resource.clear()
    try:
        at = AppTest.from_file(str(_Path(__file__).resolve().parents[1] / "app.py"), default_timeout=20).run()
        assert not at.exception
        assert any("키 파일을 찾을 수 없습니다" in e.value and str(missing) in e.value for e in at.error)
    finally:
        st.cache_resource.clear()
