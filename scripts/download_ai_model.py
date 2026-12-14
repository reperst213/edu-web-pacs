"""사전학습 AI 병변 분할 ONNX 모델을 DATA_DIR/models/로 내려받는다.

사용법 (저장소 맨 위 폴더에서):
  uv run python scripts/download_ai_model.py
  uv run python scripts/download_ai_model.py --force
"""
import argparse
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import urllib.request

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ai_segmentation import MODEL_FILENAME, MODEL_ID, MODEL_URL  # noqa: E402
from storage.files import resolve  # noqa: E402


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description=f"{MODEL_ID} ONNX 모델 내려받기")
    parser.add_argument("--force", action="store_true", help="이미 파일이 있어도 다시 내려받음")
    args = parser.parse_args()

    dest = resolve(f"models/{MODEL_FILENAME}")
    if dest.is_file() and not args.force:
        print(f"이미 모델 파일이 있습니다: {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"내려받는 중: {MODEL_URL}")
    with NamedTemporaryFile(dir=dest.parent, suffix=".tmp", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp_path)
        os.replace(tmp_path, dest)
    finally:
        tmp_path.unlink(missing_ok=True)
    print(f"저장 완료: {dest} ({dest.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
