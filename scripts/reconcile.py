"""정합성 점검: DB(Firestore)와 파일(DATA_DIR)이 서로 맞는지 보고한다 (계획서 6.3-4). 담당: 팀원 2.

    uv run python scripts/reconcile.py                  # 보고만 (아무것도 고치지 않음)
    uv run python scripts/reconcile.py --json out.json  # 보고 내용을 JSON으로도 저장

찾는 것 (문제가 하나라도 있으면 종료 코드 1):
  문서 없는 원본      originals/ 파일인데 images 문서가 없음
  파일 없는 문서      images 문서인데 원본 파일(original_path)이 없음
  사본 없는 문서      images 문서인데 처리용 사본(preview_path)이 없음 (원본에서 다시 만들 수 있어 경고만)
  개수 불일치         cases.image_count ≠ 그 케이스의 images 문서 수
  결과 없는 실행      committed 처리 이력인데 결과 파일(result_path)이 없음
  실행 없는 결과      results/ 파일인데 processing_runs 문서가 없음
  오래된 pending      state가 pending인 채로 10분 넘은 처리 이력
  남은 임시 파일      tmp/에 10분 넘게 남은 파일 (쓰다가 멈춘 것)
  orphans            DB 쓰기 실패로 옮겨 둔 파일 (계획서 6.3-1, 경고만)

정한 것 (팀원 2):
- 고치지 않고 보고만 한다. 무엇을 지울지·되돌릴지는 사람이 보고서를 보고 정한다
  (잘못 지우면 원본을 잃는다. 원본은 덮어쓰기·삭제 금지 규칙, 계획서 6.2).
- 사본 없는 문서·orphans는 데이터가 사라진 게 아니라서 "경고"로 따로 센다. 종료 코드에는 넣지 않는다.
- 보고서 "저장 실패 처리"의 근거로 쓴다 (계획서 6.3-4).
"""
import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from repositories.base import Repository  # noqa: E402
from storage import files  # noqa: E402

STALE = timedelta(minutes=10)
PROBLEMS = {
    "originals_without_doc": "문서 없는 원본",
    "docs_without_original": "파일 없는 문서",
    "image_count_mismatch": "개수 불일치",
    "runs_without_result": "결과 없는 실행",
    "results_without_run": "실행 없는 결과",
    "stale_pending_runs": "오래된 pending",
    "stale_tmp_files": "남은 임시 파일",
}
WARNINGS = {
    "docs_without_preview": "사본 없는 문서 (원본에서 다시 만들 수 있음)",
    "orphans": "orphans에 옮겨 둔 파일",
}


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []


def _as_utc(value) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def check(repo: Repository, data_dir: Path | None = None, now: datetime | None = None) -> dict[str, list]:
    """반환: {항목 키: [문제 설명 dict, ...]}. 저장소·파일은 읽기만 한다."""
    data_dir = data_dir or files.data_dir()
    now = now or datetime.now(timezone.utc)
    report: dict[str, list] = {key: [] for key in (*PROBLEMS, *WARNINGS)}

    # 영상: 원본·사본 ↔ images 문서
    image_docs = repo.query("images")
    known_ids = {d["_id"] for d in image_docs}
    for path in _files(data_dir / "originals"):
        if path.stem not in known_ids:
            report["originals_without_doc"].append({"file": f"originals/{path.name}"})
    for doc in image_docs:
        if not (data_dir / doc.get("original_path", "")).is_file():
            report["docs_without_original"].append({"image_id": doc["_id"], "case_id": doc.get("case_id"),
                                                    "expected": doc.get("original_path")})
        if not (data_dir / doc.get("preview_path", "")).is_file():
            report["docs_without_preview"].append({"image_id": doc["_id"], "expected": doc.get("preview_path")})

    # 케이스의 image_count ↔ images 문서 수
    per_case = Counter(d.get("case_id") for d in image_docs)
    for case in repo.query("cases"):
        recorded, actual = int(case.get("image_count") or 0), per_case.get(case["_id"], 0)
        if recorded != actual:
            report["image_count_mismatch"].append({"case_id": case["_id"], "image_count": recorded,
                                                   "images": actual})

    # 처리 이력 ↔ 결과 파일
    runs = repo.query("processing_runs")
    run_ids = {r["_id"] for r in runs}
    for run in runs:
        state = run.get("state")
        if state == "committed":
            result = run.get("result_path") or f"results/{run['_id']}.png"
            if not (data_dir / result).is_file():
                report["runs_without_result"].append({"run_id": run["_id"], "expected": result})
        elif state == "pending":
            created = _as_utc(run.get("created_at"))
            if created is None or now - created > STALE:
                report["stale_pending_runs"].append({"run_id": run["_id"], "case_id": run.get("case_id"),
                                                     "created_at": created.isoformat() if created else None})
    for path in _files(data_dir / "results"):
        if path.stem not in run_ids:
            report["results_without_run"].append({"file": f"results/{path.name}"})

    # tmp·orphans
    for path in _files(data_dir / "tmp"):
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if now - modified > STALE:
            report["stale_tmp_files"].append({"file": f"tmp/{path.name}", "modified": modified.isoformat()})
    for path in _files(data_dir / "orphans"):
        report["orphans"].append({"file": f"orphans/{path.name}"})

    return report


def problem_count(report: dict[str, list]) -> int:
    return sum(len(report[key]) for key in PROBLEMS)


def format_report(report: dict[str, list]) -> str:
    lines = []
    for title, keys in (("문제", PROBLEMS), ("경고", WARNINGS)):
        for key, label in keys.items():
            items = report[key]
            mark = "✅" if not items else ("❌" if title == "문제" else "⚠️")
            lines.append(f"{mark} {label}: {len(items)}건")
            for item in items[:20]:
                lines.append("    " + ", ".join(f"{k}={v}" for k, v in item.items()))
            if len(items) > 20:
                lines.append(f"    … {len(items) - 20}건 더 (--json으로 전체 확인)")
    total = problem_count(report)
    lines.append(f"\n문제 {total}건" + (" — 고치지 않았습니다. 위 목록을 보고 사람이 정하세요." if total else " — 정상입니다."))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="DB와 파일의 정합성 점검 (보고만)")
    parser.add_argument("--json", type=Path, help="보고 내용을 JSON 파일로도 저장")
    args = parser.parse_args()

    from repositories.firestore_repo import FirestoreRepository  # .env의 키로 연결 (#53)

    repo = FirestoreRepository()
    data_dir = files.data_dir()
    print(f"점검: Firestore ↔ {data_dir.resolve()}")
    report = check(repo, data_dir)
    print(format_report(report))
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON 저장: {args.json}")
    sys.exit(1 if problem_count(report) else 0)


if __name__ == "__main__":
    main()
