"""영상 파일 읽기·검사·RGB 변환·처리용 사본 (FR-02). 담당: 팀원 2 · 기한 12/4.

규칙 (계획서 1장, 18.4):
- 지원 형식: 피부경 컬러 DICOM, PNG/JPEG (8-bit, 10 MiB·1,200만 픽셀 이하)
- 반환 배열은 항상 RGB uint8 (H, W, 3). YBR DICOM은 RGB로 변환한다.
- 처리용 사본은 긴 변 1,024px.
- 잘못된 파일은 services.errors.ValidationError(사유)로 거부한다.

정한 것 (팀원 2):
- 10 MiB 제한은 모든 형식에, 1,200만 픽셀 제한은 PNG/JPEG에만 건다
  (ISIC DICOM은 4000×6000 = 2,400만 픽셀이 있어서).
- 형식은 확장자가 아니라 파일 앞부분(매직 바이트)으로 판단하고, 확장자와 다르면 거부한다.
"""
from io import BytesIO

import numpy as np
from PIL import Image

from services.errors import ValidationError

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 12_000_000
PREVIEW_LONG_SIDE = 1024

# 확장자 → 우리가 기대하는 형식
_EXT_FORMAT = {".dcm": "dicom", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}
# 화면 태그 패널에 보여줄 DICOM 태그 (환자 식별 정보는 넣지 않는다)
_DICOM_TAGS = ["Modality", "BodyPartExamined", "PhotometricInterpretation",
               "Rows", "Columns", "SamplesPerPixel", "BitsAllocated"]


def _sniff(data: bytes) -> str | None:
    """파일 앞부분(매직 바이트)으로 진짜 형식을 알아낸다."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if len(data) > 132 and data[128:132] == b"DICM":
        return "dicom"
    return None


def read_image(data: bytes, filename: str):
    """반환: (RGB 배열, 메타데이터 dict)."""
    if not data:
        raise ValidationError("빈 파일입니다 (0바이트).")
    if len(data) > MAX_BYTES:
        raise ValidationError(f"파일이 너무 큽니다 ({len(data) / 1024 / 1024:.1f}MB, 최대 10MB).")

    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    expected = _EXT_FORMAT.get(ext)
    if expected is None:
        raise ValidationError(f"지원하지 않는 형식입니다 ({ext or '확장자 없음'}). DICOM·PNG·JPEG만 올릴 수 있습니다.")
    actual = _sniff(data)
    if actual != expected:
        raise ValidationError(f"확장자({ext})와 실제 파일 내용이 다릅니다.")

    rgb, meta = _read_dicom(data) if actual == "dicom" else _read_png_jpeg(data, actual)
    meta.update(format=actual, width=int(rgb.shape[1]), height=int(rgb.shape[0]), size_bytes=len(data))
    return rgb, meta


def _read_png_jpeg(data: bytes, fmt: str):
    if fmt == "png" and len(data) > 24 and data[24] > 8:  # PNG 머리말의 비트 깊이 칸
        raise ValidationError(f"8-bit 영상만 지원합니다 (이 PNG는 {data[24]}-bit).")
    try:
        img = Image.open(BytesIO(data))
        width, height = img.size
        if width * height > MAX_PIXELS:
            raise ValidationError(f"영상이 너무 큽니다 ({width}×{height}, 최대 1,200만 픽셀).")
        if img.mode.startswith(("I", "F")):
            raise ValidationError(f"8-bit 영상만 지원합니다 (현재 모드: {img.mode}).")
        img.load()  # 여기서 실제로 읽어 보며 손상 여부를 확인한다
        rgb = np.asarray(img.convert("RGB"), dtype=np.uint8)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError("파일이 손상되어 열 수 없습니다.")
    return rgb, {"photometric": img.mode, "dicom_tags": {}}


def _read_dicom(data: bytes):
    import pydicom

    try:
        ds = pydicom.dcmread(BytesIO(data))
        arr = ds.pixel_array  # pydicom 3은 YBR을 RGB로 바꿔 준다 (11/29 Go/No-Go에서 확인)
    except Exception:
        raise ValidationError("DICOM 영상을 읽을 수 없습니다 (손상되었거나 지원하지 않는 압축).")
    if arr.dtype != np.uint8:
        raise ValidationError(f"8-bit DICOM만 지원합니다 (현재: {arr.dtype}).")
    if arr.ndim == 2:  # 흑백이면 3채널로 늘린다
        arr = np.stack([arr] * 3, axis=-1)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValidationError("한 장짜리 컬러·흑백 DICOM만 지원합니다.")
    tags = {name: str(ds.get(name)) for name in _DICOM_TAGS if name in ds}
    return np.ascontiguousarray(arr), {"photometric": str(ds.get("PhotometricInterpretation", "")),
                                       "dicom_tags": tags}


def make_preview(rgb):
    """반환: 긴 변 1,024px로 줄인 RGB 배열 (이미 작으면 그대로)."""
    height, width = rgb.shape[:2]
    long_side = max(height, width)
    if long_side <= PREVIEW_LONG_SIDE:
        return rgb.copy()
    scale = PREVIEW_LONG_SIDE / long_side
    size = (max(1, round(width * scale)), max(1, round(height * scale)))  # Pillow는 (가로, 세로)
    return np.asarray(Image.fromarray(rgb).resize(size, Image.Resampling.LANCZOS))