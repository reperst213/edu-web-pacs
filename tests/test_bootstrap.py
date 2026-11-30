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
