"""실제 Firestore 저장소 (계획서 6.1 · 18.3). 담당: 팀원 2.

APP_MODE=firebase 에서 쓴다. 서비스는 이 파일을 직접 부르지 않고 Repository 인터페이스만 쓴다.
키: .env 의 GOOGLE_APPLICATION_CREDENTIALS (저장소 밖 전체 경로).

memory_repo 와 다른 점 (서비스를 짤 때 주의):
- order_by 필드가 없는 문서는 결과에서 빠진다. 정렬에 쓰는 필드는 항상 저장한다 (None도 넣지 않는다).
- where 와 order_by 를 서로 다른 필드에 같이 쓰면 복합 색인이 필요하다 (firestore.indexes.json).
- run_transaction 안에서는 읽기를 모두 먼저 하고 쓰기를 나중에 한다.
  트랜잭션 안의 create·update 실패(AlreadyExists·DocumentNotFound)는 fn이 끝나고 저장할 때 난다.
"""
from typing import Any, Callable

from repositories.base import AlreadyExists, DocumentNotFound, Repository, prepare_data


class FirestoreRepository(Repository):
    def __init__(self, db: Any = None, *, prefix: str = "", transaction: Any = None) -> None:
        """db: firestore.Client (없으면 .env 키로 만든다)
        prefix: 컬렉션 이름 앞에 붙일 글자 (테스트에서 "test_..." 로 실제 데이터와 분리)
        transaction: run_transaction 이 넣어 준다 (직접 쓰지 않는다)
        """
        if db is None:
            db = _default_client()
        self._db = db
        self._prefix = prefix
        self._tx = transaction

    # ── 내부 도우미 ───────────────────────────────────────────
    def _ref(self, col: str, id: str):
        return self._db.collection(self._prefix + col).document(id)

    # ── 인터페이스 ────────────────────────────────────────────
    def get(self, col: str, id: str) -> dict | None:
        snap = self._ref(col, id).get(transaction=self._tx)
        return snap.to_dict() if snap.exists else None

    def create(self, col: str, id: str, data: dict) -> None:
        clean = prepare_data(data)
        ref = self._ref(col, id)
        if self._tx is not None:
            self._tx.create(ref, clean)  # 저장은 트랜잭션이 끝날 때
            return
        from google.api_core import exceptions as gexc
        try:
            ref.create(clean)
        except gexc.AlreadyExists:
            raise AlreadyExists(f"{col}/{id} 문서가 이미 있습니다") from None

    def update(self, col: str, id: str, data: dict) -> None:
        clean = prepare_data(data)
        ref = self._ref(col, id)
        if self._tx is not None:
            self._tx.update(ref, clean)  # 저장은 트랜잭션이 끝날 때
            return
        from google.api_core import exceptions as gexc
        try:
            ref.update(clean)
        except gexc.NotFound:
            raise DocumentNotFound(f"{col}/{id} 문서가 없습니다") from None

    def query(self, col: str, where: list[tuple[str, str, Any]] | None = None,
              order_by: list[tuple[str, str]] | None = None, limit: int | None = None,
              start_after: str | None = None) -> list[dict]:
        from google.cloud import firestore

        q = self._db.collection(self._prefix + col)
        for field, op, value in where or []:
            if op not in ("==", "!=", "<", "<=", ">", ">=", "in"):
                raise ValueError(f"지원하지 않는 비교 기호입니다: {op}")
            q = q.where(filter=firestore.FieldFilter(field, op, value))
        for field, direction in order_by or []:
            q = q.order_by(field, direction=(firestore.Query.DESCENDING if direction == "desc"
                                             else firestore.Query.ASCENDING))
        if start_after is not None:
            last = self._ref(col, start_after).get(transaction=self._tx)
            if not last.exists:
                return []  # memory_repo 와 같게: 모르는 _id 면 빈 목록
            q = q.start_after(last)
        if limit is not None:
            q = q.limit(limit)
        return [{"_id": snap.id, **snap.to_dict()} for snap in q.stream(transaction=self._tx)]

    def run_transaction(self, fn: Callable[[Repository], Any]) -> Any:
        from google.api_core import exceptions as gexc
        from google.cloud import firestore

        @firestore.transactional
        def _run(transaction):
            # fn 에는 트랜잭션에 묶인 저장소를 넘긴다. 충돌하면 Firestore가 _run 을 다시 부른다.
            return fn(FirestoreRepository(self._db, prefix=self._prefix, transaction=transaction))

        try:
            return _run(self._db.transaction())
        except gexc.AlreadyExists:
            raise AlreadyExists("트랜잭션 안에서 만든 문서가 이미 있습니다") from None
        except gexc.NotFound:
            raise DocumentNotFound("트랜잭션 안에서 고친 문서가 없습니다") from None


def _default_client():
    """.env 의 키로 Firestore 클라이언트를 만든다 (앱 전체에서 한 번만 초기화)."""
    from dotenv import load_dotenv
    import firebase_admin
    from firebase_admin import firestore

    load_dotenv()
    if not firebase_admin._apps:
        firebase_admin.initialize_app()  # GOOGLE_APPLICATION_CREDENTIALS 사용
    return firestore.client()
