"""부분집합 선별 테스트 (담당: 팀원 2). 진짜 데이터 없이 가짜 행으로 확인한다."""
from collections import Counter

from scripts.select_subset import select


def make_rows():
    rows = []
    n = 0

    def add(patient, diagnosis):
        nonlocal n
        n += 1
        rows.append({"image_name": f"ISIC_{n:07d}", "patient_id": patient, "diagnosis": diagnosis})

    for i in range(300):
        add(f"P_mel{i}", "melanoma")
    for i in range(800):
        add(f"P_nev{i}", "nevus")
    for i in range(30):
        add(f"P_sk{i}", "seborrheic keratosis")
    for p in range(25):          # 영상 10장씩인 환자 25명 (시연 후보)
        for _ in range(10):
            add(f"P_demo{p}", "unknown")
    for i in range(400):
        add(f"P_unk{i}", "unknown")
    return rows


def test_same_result_every_time():
    rows = make_rows()
    assert select(rows, set()) == select(rows, set())


def test_quotas():
    result = select(make_rows(), set())
    counts = Counter(r["diagnosis"] for r in result if r["in_search"])
    assert counts["melanoma"] == 200
    assert counts["nevus"] == 500
    assert counts["unknown"] == 150
    assert counts["seborrheic keratosis"] == 30  # 그 외 확정 진단은 전부


def test_duplicates_excluded():
    rows = make_rows()
    dup = {rows[0]["image_name"], rows[1]["image_name"]}
    names = {r["image_name"] for r in select(rows, dup)}
    assert not names & dup


def test_demo_cases():
    result = select(make_rows(), set())
    demo = [r for r in result if r["demo_case_no"] != ""]
    assert len({r["demo_case_no"] for r in demo}) == 20
    per_patient = Counter(r["patient_id"] for r in demo)
    assert all(8 <= c <= 12 for c in per_patient.values())