"""메모리 가짜 저장소 (계획서 18.3). 담당: 팀원 2.

APP_MODE=local 과 테스트에서 쓴다. 앱을 끄면 내용이 사라진다.
구조: {"cases": {"MC-0001": {...}, ...}, "images": {...}}  (서랍장 → 서랍 → 서류)
"""
import copy
import operator
from typing import Any, Callable

from repositories.base import AlreadyExists, DocumentNotFound, Repository, prepare_data

# where 에서 쓸 수 있는 비교 기호
_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "in": lambda field_value, values: field_value in values,
}


class MemoryRepository(Repository):
    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict]] = {}

    def get(self, col: str, id: str) -> dict | None:
        doc = self._data.get(col, {}).get(id)
        if doc is None:
            return None
        return copy.deepcopy(doc)  # 복사본을 줘서 밖에서 고쳐도 저장소는 안 바뀐다

    def create(self, col: str, id: str, data: dict) -> None:
        clean = prepare_data(data)  # "_id" 빼기, 점(.) 필드 거부
        docs = self._data.setdefault(col, {})
        if id in docs:
            raise AlreadyExists(f"{col}/{id} 문서가 이미 있습니다")
        docs[id] = copy.deepcopy(clean)

    def update(self, col: str, id: str, data: dict) -> None:
        clean = prepare_data(data)  # "_id" 빼기, 점(.) 필드 거부
        docs = self._data.get(col, {})
        if id not in docs:
            raise DocumentNotFound(f"{col}/{id} 문서가 없습니다")
        docs[id].update(copy.deepcopy(clean))  # 주어진 필드만 바꾼다

    def query(self, col: str, where: list[tuple[str, str, Any]] | None = None,
              order_by: list[tuple[str, str]] | None = None, limit: int | None = None,
              start_after: str | None = None) -> list[dict]:
        # 1) 서랍 안 서류를 (번호, 내용) 목록으로 꺼낸다
        items = list(self._data.get(col, {}).items())

        # 2) 조건(where)에 맞는 것만 남긴다
        for field, op, value in where or []:
            if op not in _OPS:
                raise ValueError(f"지원하지 않는 비교 기호입니다: {op}")
            items = [(doc_id, doc) for doc_id, doc in items
                     if field in doc and _OPS[op](doc[field], value)]

        # 3) 정렬한다 (뒤 기준부터 정렬해야 앞 기준이 우선이 된다)
        for field, direction in reversed(order_by or []):
            items.sort(key=lambda pair: (pair[1].get(field) is None, pair[1].get(field)),
                       reverse=(direction == "desc"))

        # 4) start_after 다음부터 (페이지 넘기기)
        if start_after is not None:
            ids = [doc_id for doc_id, _ in items]
            items = items[ids.index(start_after) + 1:] if start_after in ids else []

        # 5) 개수 제한
        if limit is not None:
            items = items[:limit]

        return [{"_id": doc_id, **copy.deepcopy(doc)} for doc_id, doc in items]

    def run_transaction(self, fn: Callable[[Repository], Any]) -> Any:
        backup = copy.deepcopy(self._data)  # 시작 전 사진 찍어 두기
        try:
            return fn(self)
        except Exception:
            self._data = backup  # 중간에 실패하면 사진대로 되돌린다
            raise
