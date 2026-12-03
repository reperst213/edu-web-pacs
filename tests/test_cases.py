"""services.cases 테스트 (#24). 메모리 저장소로 확인한다."""
import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, cases
from services.errors import NotFound, PermissionDenied, ValidationError
from services.types import Actor

REGISTRAR = Actor(uid="u-reg", role="registrar")
OTHER_REGISTRAR = Actor(uid="u-reg2", role="registrar")
REVIEWER = Actor(uid="u-rev", role="reviewer")
ADMIN = Actor(uid="u-admin", role="admin")


@pytest.fixture
def repo():
    r = MemoryRepository()
    cases.configure(r)
    audit.configure(r)
    yield r
    cases.configure(None)
    audit.configure(None)


def _logs(repo, result=None):
    logs = repo.query("audit_logs")
    return [d for d in logs if result is None or d["result"] == result]


# ── create_case ───────────────────────────────────────────

def test_case_ids_are_issued_in_order(repo):
    assert cases.create_case(REGISTRAR, "dermoscopy", "torso") == "MC-0001"
    assert cases.create_case(ADMIN, "clinical", "head/neck") == "MC-0002"
    assert repo.get("counters", "cases") == {"next_number": 3}


def test_created_case_fields(repo):
    case_id = cases.create_case(REGISTRAR, "dermoscopy", "lower extremity")
    doc = repo.get("cases", case_id)
    registered_at = doc.pop("registered_at")
    assert doc == {
        "case_id": "MC-0001", "exam_type": "dermoscopy", "body_site": "lower extremity",
        "registered_by": "u-reg", "assignee_uid": None, "status": "RECEIVED",
        "version": 1, "image_count": 0, "is_mock": True,
    }
    assert registered_at.utcoffset().total_seconds() == 0  # UTC (계획서 18.4)


@pytest.mark.parametrize("body_site", ["", None])
def test_unknown_body_site_is_allowed(repo, body_site):
    case_id = cases.create_case(REGISTRAR, "dermoscopy", body_site)
    assert repo.get("cases", case_id)["body_site"] == ""
    assert cases.body_site_label(repo.get("cases", case_id)["body_site"]) == "부위 미상"


def test_reviewer_cannot_create(repo):
    with pytest.raises(PermissionDenied):
        cases.create_case(REVIEWER, "dermoscopy", "torso")
    assert repo.get("counters", "cases") is None  # 번호가 쓰이지 않음
    assert len(_logs(repo, "deny")) == 1


@pytest.mark.parametrize("exam_type,body_site", [
    ("xray", "torso"),          # 없는 검사 구분
    ("dermoscopy", "knee"),     # 없는 부위
])
def test_invalid_input_is_rejected_without_using_a_number(repo, exam_type, body_site):
    with pytest.raises(ValidationError):
        cases.create_case(REGISTRAR, exam_type, body_site)
    assert repo.get("counters", "cases") is None
    assert repo.query("cases") == []


def test_allow_log_after_create(repo):
    case_id = cases.create_case(REGISTRAR, "dermoscopy", "torso")
    [log] = _logs(repo, "allow")
    assert (log["actor_uid"], log["action"], log["target"]) == ("u-reg", "case.create", case_id)


def test_audit_failure_does_not_fail_create(repo, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("저장소 오류")
    monkeypatch.setattr(audit, "log", broken)
    assert cases.create_case(REGISTRAR, "dermoscopy", "torso") == "MC-0001"
    assert repo.get("cases", "MC-0001") is not None


def test_failed_transaction_keeps_counter(repo, monkeypatch):
    real_create = repo.create

    def fail_on_case(col, id, data):
        if col == "cases":
            raise RuntimeError("저장 실패")
        real_create(col, id, data)
    monkeypatch.setattr(repo, "create", fail_on_case)
    with pytest.raises(RuntimeError):
        cases.create_case(REGISTRAR, "dermoscopy", "torso")
    assert repo.get("counters", "cases") is None  # 트랜잭션이 되돌려서 번호가 남지 않음


# ── get_case ──────────────────────────────────────────────

def test_get_own_case(repo):
    case_id = cases.create_case(REGISTRAR, "dermoscopy", "torso")
    assert cases.get_case(REGISTRAR, case_id)["case_id"] == case_id
    assert cases.get_case(ADMIN, case_id)["case_id"] == case_id


@pytest.mark.parametrize("actor", [OTHER_REGISTRAR, REVIEWER])
def test_get_case_of_others_is_denied(repo, actor):
    case_id = cases.create_case(REGISTRAR, "dermoscopy", "torso")
    with pytest.raises(PermissionDenied):
        cases.get_case(actor, case_id)  # 남이 등록한 것 / 배정되지 않은 것


def test_get_missing_case(repo):
    with pytest.raises(NotFound):
        cases.get_case(ADMIN, "MC-9999")


def test_get_case_without_configure():
    cases.configure(None)
    with pytest.raises(RuntimeError):
        cases.get_case(ADMIN, "MC-0001")


def test_labels():
    assert cases.body_site_label("torso") == "몸통"
    assert cases.body_site_label("무릎") == "부위 미상"
    assert cases.EXAM_TYPES["dermoscopy"] == "피부경"
