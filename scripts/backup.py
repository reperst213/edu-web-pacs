"""백업·복구: Firestore 컬렉션을 JSON으로 내보내고 DATA_DIR 파일과 함께 묶는다 (계획서 6.3-5). 담당: 팀원 2.

    uv run python scripts/backup.py --out ~/dermapacs-backups               # 백업 (.tar.gz 하나)
    uv run python scripts/backup.py --restore ~/dermapacs-backups/backup-20261203-090000.tar.gz

묶음 안:
  manifest.json    만든 시각, 컬렉션별 문서 수, 파일 수
  firestore.json   {"컬렉션 경로": {"문서 ID": 필드}} — 하위 컬렉션은 "cases/MC-0001/events"처럼 경로 그대로
  data/            DATA_DIR의 originals·previews·results·features·thumbs·orphans (tmp는 빼고)

정한 것 (팀원 2):
- 날짜·시각은 {"$datetime": "ISO 문자열"}로 적어서 복구할 때 그대로 datetime으로 돌린다 (UTC).
- 하위 컬렉션(케이스 events, 메모·리포트 revisions)은 부모 문서마다 찾아서 같이 내보낸다.
- 복구는 빈 곳에만 한다: 저장소에 문서가 하나라도 있거나 DATA_DIR에 파일이 있으면 아무것도 안 하고 멈춘다
  (덮어써서 지금 데이터를 잃는 일을 막음). 그래서 복구는 새 Firebase 프로젝트·빈 서버 폴더에서 한다.
- 백업 파일은 저장소 밖에만 만든다 (사진·개인 계정 이메일이 GitHub에 올라가지 않게).
- 묶음을 풀 때 경로가 data/ 밖으로 나가는 파일(../ 등)은 거부한다.
"""
import argparse
import io
import json
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from repositories.base import Repository  # noqa: E402
from storage import files  # noqa: E402

# 계획서 6.1 컬렉션과 그 아래 하위 컬렉션
COLLECTIONS = ("users", "cases", "images", "processing_runs", "notes", "reports",
               "search_runs", "audit_logs", "counters")
SUBCOLLECTIONS = {"cases": ("events",), "notes": ("revisions",), "reports": ("revisions",)}
SKIP_DIRS = {"tmp"}  # 쓰는 중인 파일은 백업하지 않는다


# ---------- JSON 변환 ----------

def _encode(value):
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return {"$datetime": aware.astimezone(timezone.utc).isoformat()}
    if isinstance(value, dict):
        return {k: _encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    return value


def _decode(value):
    if isinstance(value, dict):
        if set(value) == {"$datetime"}:
            return datetime.fromisoformat(value["$datetime"])
        return {k: _decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode(v) for v in value]
    return value


# ---------- 내보내기 ----------

def export_firestore(repo: Repository) -> dict[str, dict[str, dict]]:
    """반환: {컬렉션 경로: {문서 ID: 필드(JSON용)}}."""
    out: dict[str, dict[str, dict]] = {}
    for col in COLLECTIONS:
        docs = repo.query(col)
        out[col] = {d["_id"]: _encode({k: v for k, v in d.items() if k != "_id"}) for d in docs}
        for sub in SUBCOLLECTIONS.get(col, ()):
            for parent_id in out[col]:
                path = f"{col}/{parent_id}/{sub}"
                children = repo.query(path)
                if children:
                    out[path] = {c["_id"]: _encode({k: v for k, v in c.items() if k != "_id"})
                                 for c in children}
    return out


def _data_files(data_dir: Path) -> list[Path]:
    if not data_dir.is_dir():
        return []
    return sorted(p for p in data_dir.rglob("*")
                  if p.is_file() and p.relative_to(data_dir).parts[0] not in SKIP_DIRS)


def backup(repo: Repository, out_dir: Path, data_dir: Path | None = None,
           now: datetime | None = None) -> Path:
    """백업 묶음(.tar.gz)을 만들고 경로를 돌려준다."""
    data_dir = data_dir or files.data_dir()
    now = now or datetime.now(timezone.utc)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"backup-{now.strftime('%Y%m%d-%H%M%S')}"
    target = out_dir / f"{name}.tar.gz"
    if target.exists():
        raise SystemExit(f"이미 같은 이름의 백업이 있습니다: {target}")

    snapshot = export_firestore(repo)
    data = _data_files(data_dir)
    manifest = {"created_at": now.isoformat(),
                "collections": {path: len(docs) for path, docs in snapshot.items()},
                "files": len(data)}

    tmp = target.with_suffix(".part")
    with tarfile.open(tmp, "w:gz") as tar:
        for arcname, payload in (("manifest.json", manifest), ("firestore.json", snapshot)):
            raw = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
            info = tarfile.TarInfo(f"{name}/{arcname}")
            info.size, info.mtime = len(raw), int(now.timestamp())
            tar.addfile(info, io.BytesIO(raw))
        for path in data:
            tar.add(path, arcname=f"{name}/data/{path.relative_to(data_dir).as_posix()}")
    tmp.rename(target)  # 다 쓴 뒤에 이름을 바꿔서, 반쯤 만든 백업이 진짜처럼 보이지 않게
    return target


# ---------- 복구 ----------

def _check_empty(repo: Repository, data_dir: Path) -> None:
    filled = [col for col in COLLECTIONS if repo.query(col, limit=1)]
    if filled:
        raise SystemExit("복구할 저장소가 비어 있지 않습니다 (" + ", ".join(filled) + "). "
                         "지금 데이터를 덮어쓰지 않도록 멈춥니다. 빈 프로젝트에서 복구하세요.")
    if _data_files(data_dir):
        raise SystemExit(f"DATA_DIR({data_dir})에 이미 파일이 있습니다. 빈 폴더에서 복구하세요.")


def restore(repo: Repository, archive: Path, data_dir: Path | None = None) -> dict[str, int]:
    """빈 저장소·빈 DATA_DIR에 백업을 되살린다. 반환: 컬렉션별 문서 수."""
    data_dir = data_dir or files.data_dir()
    _check_empty(repo, data_dir)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        roots = {m.name.split("/", 1)[0] for m in members}
        if len(roots) != 1:
            raise SystemExit("백업 묶음 모양이 올바르지 않습니다.")
        root = roots.pop()
        snapshot = json.load(tar.extractfile(f"{root}/firestore.json"))

        # 파일 먼저 검사: data/ 밖으로 나가는 경로는 거부
        prefix = f"{root}/data/"
        file_members = [m for m in members if m.name.startswith(prefix) and m.isfile()]
        base = data_dir.resolve()
        for m in file_members:
            dest = (data_dir / m.name[len(prefix):]).resolve()
            if not dest.is_relative_to(base):
                raise SystemExit(f"위험한 경로가 있어 멈춥니다: {m.name}")

        counts = {}
        for path, docs in snapshot.items():
            for doc_id, data in docs.items():
                repo.create(path, doc_id, _decode(data))
            counts[path] = len(docs)

        for m in file_members:
            dest = data_dir / m.name[len(prefix):]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tar.extractfile(m).read())
            if dest.parent.name == "originals":
                dest.chmod(0o444)  # 원본은 다시 읽기 전용으로 (계획서 6.2)
    return counts


# ---------- CLI ----------

def main() -> None:
    parser = argparse.ArgumentParser(description="Firestore + DATA_DIR 백업·복구")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path, help="백업 묶음을 만들 폴더 (저장소 밖)")
    group.add_argument("--restore", type=Path, help="되살릴 백업 묶음 (.tar.gz)")
    args = parser.parse_args()

    from repositories.firestore_repo import FirestoreRepository  # .env의 키로 연결 (#53)

    repo = FirestoreRepository()
    data_dir = files.data_dir()
    if args.out:
        out = args.out.expanduser()
        if out.resolve().is_relative_to(ROOT):
            sys.exit("--out은 저장소 밖 폴더여야 합니다 (사진·계정 정보가 GitHub에 올라가지 않게).")
        target = backup(repo, out, data_dir)
        print(f"백업 완료: {target} ({target.stat().st_size / 1024 / 1024:.1f}MB)")
    else:
        archive = args.restore.expanduser()
        print(f"복구 대상: Firestore 프로젝트 ↔ {data_dir.resolve()}")
        if input("빈 프로젝트·빈 폴더에 복구합니다. 계속하려면 RESTORE 를 입력하세요: ").strip() != "RESTORE":
            sys.exit("취소했습니다.")
        counts = restore(repo, archive, data_dir)
        for path, n in counts.items():
            print(f"  {path}: {n}개")
        print("복구 완료. scripts/reconcile.py로 정합성을 확인하세요.")


if __name__ == "__main__":
    main()
