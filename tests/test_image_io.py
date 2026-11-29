"""영상 입출력 테스트 (담당: 팀원 2, 계획서 11.1)."""
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from core.image_io import MAX_BYTES, make_preview, read_image
from services.errors import ValidationError


def to_bytes(img: Image.Image, fmt: str) -> bytes:
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def rgb_image(w=40, h=30, color=(200, 120, 80)):
    return Image.new("RGB", (w, h), color)


# ---------- 정상 읽기 ----------

def test_png_ok():
    rgb, meta = read_image(to_bytes(rgb_image(), "PNG"), "a.png")
    assert rgb.shape == (30, 40, 3) and rgb.dtype == np.uint8
    assert tuple(rgb[0, 0]) == (200, 120, 80)
    assert meta["format"] == "png" and meta["width"] == 40 and meta["height"] == 30


def test_jpeg_ok_and_extension_case():
    rgb, meta = read_image(to_bytes(rgb_image(), "JPEG"), "B.JPG")
    assert rgb.shape == (30, 40, 3)
    assert meta["format"] == "jpeg"


def test_gray_png_becomes_rgb():
    rgb, _ = read_image(to_bytes(Image.new("L", (10, 10), 90), "PNG"), "g.png")
    assert rgb.shape == (10, 10, 3) and tuple(rgb[0, 0]) == (90, 90, 90)


# ---------- 거부 ----------

def test_empty_file():
    with pytest.raises(ValidationError, match="0바이트"):
        read_image(b"", "a.png")


def test_too_many_bytes():
    with pytest.raises(ValidationError, match="너무 큽니다"):
        read_image(b"\x89PNG\r\n\x1a\n" + b"0" * MAX_BYTES, "a.png")


def test_unsupported_extension():
    with pytest.raises(ValidationError, match="지원하지 않는 형식"):
        read_image(to_bytes(rgb_image(), "GIF"), "a.gif")


def test_text_disguised_as_png():
    with pytest.raises(ValidationError, match="다릅니다"):
        read_image(b"hello, I am not an image", "fake.png")


def test_png_named_jpg():
    with pytest.raises(ValidationError, match="다릅니다"):
        read_image(to_bytes(rgb_image(), "PNG"), "a.jpg")


def test_16bit_png():
    img16 = Image.fromarray(np.full((10, 10), 40000, dtype=np.uint16))
    with pytest.raises(ValidationError, match="8-bit"):
        read_image(to_bytes(img16, "PNG"), "deep.png")


def test_too_many_pixels():
    big = Image.new("L", (4000, 3001))  # 12,004,000 픽셀
    with pytest.raises(ValidationError, match="1,200만"):
        read_image(to_bytes(big, "PNG"), "big.png")


def test_truncated_png():
    data = to_bytes(Image.fromarray(np.random.default_rng(0).integers(0, 255, (64, 64, 3), dtype=np.uint8)), "PNG")
    with pytest.raises(ValidationError, match="손상"):
        read_image(data[: len(data) // 2], "cut.png")


# ---------- 처리용 사본 ----------

def test_preview_long_side_1024():
    rgb = np.zeros((3000, 2000, 3), dtype=np.uint8)
    preview = make_preview(rgb)
    assert preview.shape == (1024, 683, 3)
    assert rgb.shape == (3000, 2000, 3)  # 원본은 그대로


def test_preview_small_image_unchanged():
    rgb = np.full((100, 50, 3), 7, dtype=np.uint8)
    preview = make_preview(rgb)
    assert np.array_equal(preview, rgb)
    preview[0, 0] = 0
    assert rgb[0, 0, 0] == 7  # 복사본이라 원본은 안 바뀐다


# ---------- DICOM (pydicom으로 가짜 DICOM을 만들어 확인) ----------

def make_dicom(pixels: np.ndarray, photometric: str) -> bytes:
    pytest.importorskip("pydicom")
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.Modality = "XC"
    ds.Rows, ds.Columns = pixels.shape[:2]
    ds.SamplesPerPixel = 3
    ds.PhotometricInterpretation = photometric
    ds.PlanarConfiguration = 0
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 8, 8, 7, 0
    ds.PixelData = pixels.astype(np.uint8).tobytes()
    buf = BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def test_dicom_rgb_ok():
    pixels = np.zeros((20, 30, 3), dtype=np.uint8)
    pixels[..., 0] = 200
    rgb, meta = read_image(make_dicom(pixels, "RGB"), "x.dcm")
    assert rgb.shape == (20, 30, 3) and tuple(rgb[0, 0]) == (200, 0, 0)
    assert meta["format"] == "dicom" and meta["dicom_tags"]["Modality"] == "XC"


def test_dicom_ybr_becomes_rgb():
    pixels = np.zeros((8, 8, 3), dtype=np.uint8)
    pixels[...] = (76, 85, 255)  # YBR로 적은 "빨강"
    rgb, _ = read_image(make_dicom(pixels, "YBR_FULL"), "y.dcm")
    r, g, b = (int(v) for v in rgb[0, 0])
    assert r > 230 and g < 30 and b < 30


def test_dicom_named_png():
    data = make_dicom(np.zeros((4, 4, 3), dtype=np.uint8), "RGB")
    with pytest.raises(ValidationError, match="다릅니다"):
        read_image(data, "x.png")