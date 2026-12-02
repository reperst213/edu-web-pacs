"""P3 케이스 등록 화면의 처리 부분 (FR-01·02). 담당: 팀원 2.

화면(pages/p3_case_register.py)과 나눠서 Streamlit 없이 테스트할 수 있게 한다
(AppTest는 파일 업로드 칸을 눌러 볼 수 없음).

- 파일마다 따로 upload_image()를 부르고, 실패해도 다음 파일을 계속 올린다.
- 결과는 화면 표에 그대로 쓰는 한국어 행 목록이다.
- 권한·상태·형식 검사는 서비스가 한다 (create_case, upload_image).
"""
import logging

from services import cases, images
from services.errors import AppError
from services.types import Actor

logger = logging.getLogger("dermapacs")

UNKNOWN_ERROR = "알 수 없는 오류가 발생했습니다. 다시 시도하고, 반복되면 단톡방에 알려 주세요."


def upload_files(actor: Actor, case_id: str, uploads: list[tuple[str, bytes]]) -> list[dict]:
    """(파일 이름, 내용) 목록을 하나씩 올린다. 반환: 파일별 결과 행."""
    rows = []
    for name, data in uploads:
        try:
            image_id = images.upload_image(actor, case_id, name, data)
            rows.append({"파일": name, "결과": "성공", "영상 ID": image_id, "사유": ""})
        except AppError as e:
            rows.append({"파일": name, "결과": "실패", "영상 ID": "", "사유": e.message})
        except Exception:
            logger.exception("영상 업로드 중 알 수 없는 오류 (%s, %s)", case_id, name)
            rows.append({"파일": name, "결과": "실패", "영상 ID": "", "사유": UNKNOWN_ERROR})
    return rows


def register_case(actor: Actor, exam_type: str, body_site: str,
                  uploads: list[tuple[str, bytes]]) -> tuple[str, list[dict]]:
    """케이스를 만들고 영상을 올린다. 반환: (case_id, 파일별 결과 행).

    케이스 만들기가 실패하면(권한·입력 오류) 예외가 그대로 나가고 영상은 올리지 않는다.
    """
    case_id = cases.create_case(actor, exam_type, body_site)
    return case_id, upload_files(actor, case_id, uploads)


def count_results(rows: list[dict]) -> tuple[int, int]:
    """반환: (성공 개수, 실패 개수)."""
    ok = sum(1 for r in rows if r["결과"] == "성공")
    return ok, len(rows) - ok
