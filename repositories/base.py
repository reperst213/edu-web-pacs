"""저장소 인터페이스 (계획서 18.3). 담당: 팀원 2 · 기한 12/1.

서비스는 Firestore를 직접 부르지 않고 이 인터페이스만 쓴다.
- firestore_repo.py: 실제 Firestore 구현 (APP_MODE=firebase)
- memory_repo.py: 메모리 가짜 구현 (APP_MODE=local, 테스트)

예외 (저장소 전용, 화면 문장은 서비스가 정한다):
- AlreadyExists: create()로 이미 있는 문서를 만들려 할 때
- DocumentNotFound: update()로 없는 문서를 고치려 할 때

저장 규칙 (#19 리뷰):
- "_id"는 query()가 붙여 주는 문서 ID라서 저장하지 않는다. create()·update()는 "_id" 키를 빼고 저장한다.
- 필드 이름에 점(.)을 쓰지 않는다. Firestore는 "a.b"를 a 안의 b로 해석해서 메모리 저장소와 결과가 달라진다.
"""
from abc import ABC, abstractmethod
from typing import Any, Callable


class AlreadyExists(Exception):
    """create() 대상 문서가 이미 있다."""


class DocumentNotFound(Exception):
    """update() 대상 문서가 없다."""


def prepare_data(data: dict) -> dict:
    """저장 직전에 부른다. "_id" 키를 빼고, 점(.)이 든 필드 이름은 ValueError."""
    for key in data:
        if "." in key:
            raise ValueError(f"필드 이름에 점(.)을 쓸 수 없습니다: {key!r}")
    return {key: value for key, value in data.items() if key != "_id"}


class Repository(ABC):
    @abstractmethod
    def get(self, col: str, id: str) -> dict | None:
        """문서가 없으면 None. 결과에 "_id"는 넣지 않는다."""

    @abstractmethod
    def create(self, col: str, id: str, data: dict) -> None:
        """이미 있으면 AlreadyExists. data의 "_id" 키는 빼고 저장한다."""

    @abstractmethod
    def update(self, col: str, id: str, data: dict) -> None:
        """주어진 필드만 바꾼다. 문서가 없으면 DocumentNotFound. data의 "_id" 키는 빼고 저장한다."""

    @abstractmethod
    def query(self, col: str, where: list[tuple[str, str, Any]] | None = None,
              order_by: list[tuple[str, str]] | None = None, limit: int | None = None,
              start_after: str | None = None) -> list[dict]:
        """where 예: [("status", "==", "ASSIGNED")], order_by 예: [("registered_at", "desc")].

        결과 문서마다 문서 ID를 "_id" 키로 넣어 돌려준다. start_after는 앞 페이지 마지막 문서의 _id.
        """

    @abstractmethod
    def run_transaction(self, fn: Callable[["Repository"], Any]) -> Any:
        """fn 안의 읽기·쓰기를 한 트랜잭션으로 실행하고 fn의 반환값을 돌려준다.

        fn은 다시 실행될 수 있다 (실제 Firestore는 충돌하면 fn을 처음부터 다시 부른다).
        그래서 fn 안에서는 넘겨받은 저장소로 읽기·쓰기만 하고,
        audit.log()·파일 저장·화면 출력처럼 두 번 일어나면 안 되는 일은 트랜잭션 밖에서 한다.
        """