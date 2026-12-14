"""앱 시작 시 저장소 하나를 만들어 서비스들에 넣어 준다 (계획서 5장, 17.4). 담당: 팀원 1.

- APP_MODE=local    → MemoryRepository (앱을 끄면 사라짐)
- APP_MODE=firebase → repositories.firestore_repo.FirestoreRepository (팀원 2, 아직 없으면 안내)
  키 경로(GOOGLE_APPLICATION_CREDENTIALS)가 비었거나 틀리면 traceback 대신 SetupError로 안내한다 (#55).

서비스 모듈 중 configure(repo) 함수가 있는 것은 모두 같은 저장소로 설정한다.
새 서비스가 configure()를 만들면 SERVICE_MODULES에 이름만 있으면 자동으로 연결된다.
"""
import importlib
import os
from pathlib import Path

from repositories.base import Repository

APP_MODES = ("local", "firebase")
SERVICE_MODULES = (
    "services.audit", "services.auth", "services.notes", "services.cases",
    "services.images", "services.reports", "services.processing", "services.review",
    "services.search", "services.admin", "services.ai_segmentation",
)


class SetupError(Exception):
    """앱을 시작할 수 없는 설정 문제. message는 화면에 그대로 보여 준다."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def check_mode(app_mode: str, deploy: bool) -> None:
    if app_mode not in APP_MODES:
        raise SetupError(f"APP_MODE는 {' 또는 '.join(APP_MODES)}여야 합니다 (지금: {app_mode!r}). .env를 확인하세요.")
    if deploy and app_mode == "local":
        raise SetupError("배포 환경(DEPLOY=1)에서는 로컬 개발 모드로 시작할 수 없습니다. .env의 APP_MODE를 확인하세요.")


def make_repo(app_mode: str) -> Repository:
    if app_mode == "local":
        from repositories.memory_repo import MemoryRepository
        return MemoryRepository()
    try:
        from repositories.firestore_repo import FirestoreRepository  # 팀원 2
    except ImportError:
        raise SetupError(
            "Firebase 저장소(repositories/firestore_repo.py)가 아직 없습니다. "
            "팀원 2의 PR이 병합될 때까지는 APP_MODE=local로 실행하세요.") from None
    key = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if not key:
        raise SetupError(
            ".env에 GOOGLE_APPLICATION_CREDENTIALS(서비스 계정 키 파일의 전체 경로)가 없습니다. "
            "README 「서버 `.env`」를 확인하세요.")
    if not Path(key).is_file():
        raise SetupError(
            f"키 파일을 찾을 수 없습니다: {key}  "
            ".env의 GOOGLE_APPLICATION_CREDENTIALS에 이 컴퓨터의 전체 경로를 적었는지 확인하세요 "
            "(`~`는 쓰지 않음, README 「서버 `.env`」).")
    from google.auth.exceptions import DefaultCredentialsError
    try:
        return FirestoreRepository()
    except (DefaultCredentialsError, ValueError) as e:
        raise SetupError(
            f"키 파일로 Firebase에 연결할 수 없습니다: {key} ({type(e).__name__}). "
            "키 파일이 올바른 서비스 계정 JSON인지, 프로젝트가 맞는지 확인하세요.") from None


def configure_services(repo: Repository | None) -> list[str]:
    """configure()가 있는 서비스에 repo를 넣는다. 반환: 설정한 모듈 이름 (확인·테스트용)."""
    done = []
    for name in SERVICE_MODULES:
        module = importlib.import_module(name)
        configure = getattr(module, "configure", None)
        if callable(configure):
            configure(repo)
            done.append(name)
    return done
