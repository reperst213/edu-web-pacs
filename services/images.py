"""영상 등록·조회 (FR-02). 담당: 팀원 2.

저장 순서는 계획서 6.3을 따른다: tmp → 검사 → SHA-256 중복 확인 → originals → Firestore.
DB 쓰기가 실패하면 원본 파일을 orphans/로 옮기고 실패를 안내한다.

규칙 (계획서 6.2·6.3·18.2, #9·#51 리뷰에서 정한 것):
- 권한: 등록 = "image.upload", 조회 = "image.read" (케이스 문서로 확인). 맨 먼저 require().
- image_id = "IMG-" + SHA-256 앞 12자리. 같은 파일을 다시 올리면 DuplicateImage.
- 원본 배열은 처리용 사본을 만든 뒤 바로 버린다 (#23 약속, 서버 RAM 2GB).
- 저장은 run_transaction 안에서 읽기 먼저·쓰기 나중 (images 생성 + cases.image_count +1).
  트랜잭션 안에서는 audit.log()를 부르지 않고, 저장이 끝까지 성공한 뒤 밖에서 "allow".
- 저장 데이터에 "_id"를 넣지 않고 필드 이름에 점(.)을 쓰지 않는다.

정한 것 (팀원 2, PR에서 확인받기):
- 영상은 접수(RECEIVED)·보완 요청(NEEDS_REWORK) 상태인 케이스에만 올릴 수 있다.
  배정·검토 중에 영상이 바뀌면 검토자가 보던 화면과 달라지기 때문이다.
- 필드는 계획서 6.1 images 표를 따른다. source_name은 올린 파일 이름에서 확장자를 뺀 것(ISIC_0015719).
  lesion_id·anatom_site·diagnosis_ref는 ISIC 메타데이터에서만 알 수 있어서 화면 업로드에서는 None으로 두고,
  seed_demo.py(#25)가 ISIC CSV 값으로 채운다. image_id 필드도 함께 저장한다 (cases의 case_id와 같은 방식).
"""
import hashlib
import logging
from datetime import datetime, timezone
from pathlib import PurePath

import numpy as np
from PIL import Image

from core import image_io
from repositories.base import Repository
from services import audit, permissions
from services.errors import AppError, DuplicateImage, NotFound, StorageError, ValidationError
from services.types import Actor, Status
from storage import files

COLLECTION = "images"
UPLOAD_STATUSES = (Status.RECEIVED.value, Status.NEEDS_REWORK.value)
_EXT = {"dicom": "dcm", "png": "png", "jpeg": "jpg"}
_FORMAT_LABELS = {"dicom": "DICOM", "png": "PNG", "jpeg": "JPEG"}

logger = logging.getLogger("dermapacs")
_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """영상 정보를 쓸 저장소를 정한다. None이면 설정을 지운다 (테스트용)."""
    global _repo
    _repo = repo


def _get_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("images.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def _load_case(repo: Repository, case_id: str) -> dict:
    case = repo.get("cases", case_id)
    if case is None:
        raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
    return case


def _load_image(repo: Repository, image_id: str) -> tuple[dict, dict]:
    """(영상 문서, 케이스 문서). 없으면 NotFound."""
    image = repo.get(COLLECTION, image_id)
    if image is None:
        raise NotFound(f"영상 {image_id}를 찾을 수 없습니다.")
    return image, _load_case(repo, image["case_id"])


def _check_status(case: dict) -> None:
    if case.get("status") not in UPLOAD_STATUSES:
        raise ValidationError("접수 또는 보완 요청 상태인 케이스에만 영상을 올릴 수 있습니다.")


def upload_image(actor: Actor, case_id: str, filename: str, data: bytes) -> str:
    """반환: image_id (IMG- + SHA-256 앞 12자리)."""
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "image.upload", case)
    _check_status(case)

    # 1) 형식·크기 검사 (틀리면 ValidationError, 아무것도 저장하지 않음)
    rgb, meta = image_io.read_image(data, filename)
    preview = image_io.make_preview(rgb)
    del rgb  # 원본 배열은 바로 버린다 (RAM)

    # 2) SHA-256 중복 확인
    sha256 = hashlib.sha256(data).hexdigest()
    image_id = "IMG-" + sha256[:12]
    if repo.get(COLLECTION, image_id) is not None:
        raise DuplicateImage(f"같은 영상이 이미 등록되어 있습니다 ({image_id}).")

    # 3) 파일 저장: tmp → originals (덮어쓰기 금지), 처리용 사본 → previews
    try:
        original = files.save_original(image_id, _EXT[meta["format"]], data)
    except FileExistsError:
        raise StorageError(f"같은 원본 파일이 이미 서버에 있습니다 ({image_id}). 관리자에게 정합성 점검을 요청하세요.")
    except OSError:
        logger.exception("원본 저장 실패 (%s)", image_id)
        raise StorageError("영상 파일을 저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요.")

    now = datetime.now(timezone.utc)
    doc = {
        "image_id": image_id, "case_id": case_id,
        "source_name": PurePath(filename).stem, "lesion_id": None,
        "anatom_site": None, "diagnosis_ref": None,
        "format": meta["format"], "sha256": sha256,
        "width": meta["width"], "height": meta["height"], "size_bytes": meta["size_bytes"],
        "photometric": meta["photometric"], "dicom_tags": meta["dicom_tags"],
        "original_path": files.relative(original),
        "preview_path": f"previews/{image_id}.png",
        "uploaded_by": actor.uid, "uploaded_at": now,
    }

    # 4) Firestore 저장 (읽기 먼저·쓰기 나중)
    def write(tx: Repository) -> None:
        current = tx.get("cases", case_id)
        if current is None:
            raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
        _check_status(current)
        if tx.get(COLLECTION, image_id) is not None:
            raise DuplicateImage(f"같은 영상이 이미 등록되어 있습니다 ({image_id}).")
        tx.create(COLLECTION, image_id, doc)
        tx.update("cases", case_id, {"image_count": int(current.get("image_count", 0)) + 1})

    try:
        files.save_preview(image_id, preview)
        repo.run_transaction(write)
    except Exception as exc:
        # DB 쓰기가 실패하면 원본은 orphans/로 옮기고 처리용 사본은 지운다 (계획서 6.3-1)
        try:
            files.move_to_orphans(original)
            files.resolve(doc["preview_path"]).unlink(missing_ok=True)
        except OSError:
            logger.exception("orphans 이동 실패 (%s)", image_id)
        if isinstance(exc, AppError):
            raise
        logger.exception("영상 정보 저장 실패 (%s)", image_id)
        raise StorageError("영상 정보를 저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요.") from exc

    try:  # 트랜잭션 밖, 저장이 끝난 뒤
        audit.log(actor, "image.upload", f"images/{image_id}", "allow",
                  reason=f"케이스 {case_id}에 {filename} 등록")
    except Exception:
        logger.exception("감사 로그 기록 실패 (image.upload allow, images/%s)", image_id)
    return image_id


def load_preview(actor: Actor, image_id: str):
    """반환: 처리용 사본, RGB uint8 (H, W, 3), 긴 변 1,024px.

    previews 파일이 없으면 원본에서 다시 만든다 (계획서 6.2 "언제든 재생성 가능").
    """
    repo = _get_repo()
    image, case = _load_image(repo, image_id)
    permissions.require(actor, "image.read", case)

    path = files.resolve(image["preview_path"])
    if not path.exists():
        original = files.resolve(image["original_path"])
        if not original.exists():
            raise StorageError(f"원본 파일이 없습니다 ({image_id}). 관리자에게 정합성 점검을 요청하세요.")
        rgb, _ = image_io.read_image(original.read_bytes(), original.name)
        preview = image_io.make_preview(rgb)
        del rgb
        files.save_preview(image_id, preview)
        return preview
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB"), dtype=np.uint8)


def get_tags(actor: Actor, image_id: str) -> dict:
    """반환: 화면에 보여줄 DICOM 태그 (PNG/JPEG는 파일 정보).

    {"형식": "DICOM", "원본 이름": "ISIC_0015719", "크기": "6000×4000", "용량": "8.2 MB", ...DICOM 태그}
    환자 식별 정보는 처음부터 저장하지 않는다 (core/image_io._DICOM_TAGS).
    """
    repo = _get_repo()
    image, case = _load_image(repo, image_id)
    permissions.require(actor, "image.read", case)

    tags = {
        "형식": _FORMAT_LABELS.get(image["format"], image["format"]),
        "원본 이름": image.get("source_name") or "",
        "크기": f"{image['width']}×{image['height']}",
        "용량": f"{image['size_bytes'] / 1024 / 1024:.1f} MB",
        "색 공간": image.get("photometric", ""),
    }
    tags.update(image.get("dicom_tags") or {})
    return tags
