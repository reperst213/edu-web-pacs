"""파일 저장 규칙 (계획서 6.2, 6.3). 담당: 팀원 2.

DATA_DIR 아래:
  originals/{image_id}.{dcm,png,jpg}  원본, 한 번 쓰고 덮어쓰기 금지 (읽기 전용 0o444)
  previews/{image_id}.png             긴 변 1,024px 처리용 사본 (원본에서 언제든 다시 만들 수 있음)
  results/{run_id}.png                처리 결과
  features/                           특징 행렬 (팀원 4)
  tmp/, orphans/                      쓰기 중 파일, DB 누락 파일

정한 것 (팀원 2):
- 원본은 tmp에 끝까지 쓴 뒤 os.link로 originals에 "한 번에" 건다.
  os.link는 같은 이름이 이미 있으면 FileExistsError를 내므로 덮어쓰기가 절대 일어나지 않는다
  (os.replace는 덮어쓰기 때문에 원본에는 쓰지 않는다).
- tmp와 originals는 같은 DATA_DIR 안에 있어야 한다 (다른 디스크면 link가 안 됨).
- 순서: link → tmp 삭제 → originals 파일에 chmod 0o444 (Windows에서 읽기 전용 파일 삭제 실패 방지).
- DB에는 DATA_DIR 기준 상대 경로("originals/IMG-....dcm")를 저장한다. 서버 폴더가 바뀌어도 그대로 쓸 수 있다.
"""
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image


def data_dir() -> Path:
    return Path(os.getenv("DATA_DIR", "./data_local"))


def _folder(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def relative(path: Path) -> str:
    """DB에 넣을 상대 경로 (예: "originals/IMG-0a1b2c3d4e5f.dcm")."""
    return path.relative_to(data_dir()).as_posix()


def resolve(rel_path: str) -> Path:
    """DB에 저장된 상대 경로를 실제 경로로 바꾼다."""
    return data_dir() / rel_path


def _write_tmp(prefix: str, suffix: str, data: bytes) -> Path:
    """tmp/에 끝까지 쓰고 디스크에 확실히 내려쓴 뒤 경로를 돌려준다."""
    fd, name = tempfile.mkstemp(dir=_folder("tmp"), prefix=prefix + "-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return Path(name)


def save_original(image_id: str, ext: str, data: bytes) -> Path:
    """tmp에 쓴 뒤 originals로 원자적 이동. 이미 있으면 덮어쓰지 않는다 (FileExistsError)."""
    ext = ext.lstrip(".").lower()
    final = _folder("originals") / f"{image_id}.{ext}"
    if final.exists():
        raise FileExistsError(str(final))
    tmp = _write_tmp(image_id, "." + ext, data)
    try:
        os.link(tmp, final)  # 한 번에 걸기, 같은 이름이 있으면 실패
    finally:
        tmp.unlink(missing_ok=True)  # tmp 쪽 이름만 지운다 (originals 파일은 남음)
    # 읽기 전용은 tmp를 지운 뒤에 건다. 하드링크라 둘이 같은 파일이어서, 먼저 걸면
    # Windows는 읽기 전용 파일을 지우지 못해 업로드가 실패한다 (#75 리뷰).
    os.chmod(final, 0o444)
    return final


def save_preview(image_id: str, rgb: np.ndarray) -> Path:
    """처리용 사본을 previews/{image_id}.png로 저장한다 (다시 만들 수 있으니 덮어써도 됨)."""
    final = _folder("previews") / f"{image_id}.png"
    fd, name = tempfile.mkstemp(dir=_folder("tmp"), prefix=image_id + "-", suffix=".png")
    os.close(fd)
    tmp = Path(name)
    try:
        Image.fromarray(rgb).save(tmp, format="PNG")
        os.replace(tmp, final)  # 한 번에 바꿔 끼우기
    finally:
        tmp.unlink(missing_ok=True)
    return final


def move_to_orphans(path: Path) -> Path:
    """DB 쓰기가 실패한 파일을 orphans/로 옮긴다. 같은 이름이 있으면 시각을 붙인다."""
    dest = _folder("orphans") / path.name
    if dest.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        dest = dest.with_name(f"{path.stem}-{stamp}{path.suffix}")
    os.replace(path, dest)  # 파일이 읽기 전용이어도 폴더 권한으로 옮길 수 있다
    return dest
