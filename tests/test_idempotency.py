from pathlib import Path

import numpy as np
import pytest

from core.image_io import read_image
from repositories.memory_repo import MemoryRepository
from services import bootstrap, cases, images, processing
from services.errors import PermissionDenied, ProcessingFailed
from services.types import Actor, Roi, Status
from test_image_io import make_dicom

REGISTER = Actor("registrar", "registrar")
REVIEW = Actor("reviewer", "reviewer")


@pytest.fixture
def registered_image(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    repo = MemoryRepository()
    bootstrap.configure_services(repo)
    try:
        case_id = cases.create_case(REGISTER, "dermoscopy", "upper extremity")
        rgb = np.zeros((32, 32, 3), dtype=np.uint8)
        image_id = "IMG-test"
        data = make_dicom(rgb, "RGB")
        _, metadata = read_image(data, "test.dcm")
        original = tmp_path / "originals" / "test.dcm"
        original.parent.mkdir()
        original.write_bytes(data)
        repo.create("images", image_id, {
            **metadata, "case_id": case_id, "source_name": "test",
            "original_path": "originals/test.dcm", "preview_path": "previews/test.png",
        })
        repo.update("cases", case_id, {"status": Status.IN_REVIEW.value, "assignee_uid": REVIEW.uid})
        yield repo, case_id, image_id
    finally:
        bootstrap.configure_services(None)


def test_reuses_saved_result_and_exposes_dicom_tags(registered_image):
    repo, case_id, image_id = registered_image
    roi = Roi(0, 0, 16, 16)
    first = processing.run(REVIEW, image_id, "A1", {}, roi)
    second = processing.run(REVIEW, image_id, "A1", {"gamma": 1.0, "p": 6}, roi)

    assert not first.reused and second.reused and first.run_id == second.run_id
    assert np.array_equal(first.result, second.result)
    history = processing.list_runs(REVIEW, image_id)
    assert len(history) == 1 and history[0]["state"] == "committed"
    assert history[0]["roi"] == {"x": 0, "y": 0, "w": 16, "h": 16}
    assert processing.get_result(REVIEW, image_id, first.run_id).run_id == first.run_id
    assert images.get_tags(REVIEW, image_id)["형식"] == "DICOM"
    assert processing.list_case_images(REVIEW, case_id)[0]["_id"] == image_id


def test_failed_processing_keeps_one_failed_history_record(registered_image):
    repo, _, image_id = registered_image
    for _ in range(2):
        with pytest.raises(ProcessingFailed):
            processing.run(REVIEW, image_id, "A3", {})
    [record] = repo.query("processing_runs")
    assert record["state"] == "failed" and record["reason"]


def test_non_assigned_actor_cannot_process(registered_image):
    repo, _, image_id = registered_image
    with pytest.raises(PermissionDenied):
        processing.run(Actor("other", "reviewer"), image_id, "A1", {})
    assert not repo.query("processing_runs")


def test_p5_displays_registered_dicom_and_loads_saved_settings(registered_image, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from ui import common

    _, case_id, _ = registered_image
    monkeypatch.setattr(common, "require_actor", lambda: REVIEW)
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "pages/p5_viewer.py", default_timeout=15)
    app.query_params["case_id"] = case_id
    app.run()
    assert not app.exception
    assert any(item.label == "DICOM 태그" for item in app.expander)
    next(slider for slider in app.slider if slider.label == "색 보정 p").set_value(4)
    next(button for button in app.button if button.label == "처리 실행").click().run()
    assert not app.exception
    assert any("저장했습니다" in item.value for item in app.success)

    app.run()
    next(slider for slider in app.slider if slider.label == "색 보정 p").set_value(8).run()
    next(button for button in app.button if button.label == "이전 결과·설정 불러오기").click().run()
    assert not app.exception
    assert next(slider for slider in app.slider if slider.label == "색 보정 p").value == 4


def test_retries_same_run_after_result_storage_error(registered_image, monkeypatch):
    from services.errors import StorageError

    repo, _, image_id = registered_image
    with monkeypatch.context() as patch:
        def fail_save(path, rgb):
            raise OSError("simulated disk failure")

        patch.setattr(processing, "_save_result", fail_save)
        with pytest.raises(StorageError):
            processing.run(REVIEW, image_id, "A1", {})
    [failed] = repo.query("processing_runs")
    assert failed["state"] == "failed"

    result = processing.run(REVIEW, image_id, "A1", {})
    assert result.run_id == failed["_id"] and not result.reused
    [committed] = repo.query("processing_runs")
    assert committed["state"] == "committed"


def test_reassigned_reviewer_can_retry_same_run(registered_image, monkeypatch):
    repo, case_id, image_id = registered_image
    new_reviewer = Actor("next-reviewer", "reviewer")
    save_result = processing._save_result

    def save_then_reassign(path, rgb):
        save_result(path, rgb)
        repo.update("cases", case_id, {"assignee_uid": new_reviewer.uid})

    with monkeypatch.context() as patch:
        patch.setattr(processing, "_save_result", save_then_reassign)
        with pytest.raises(PermissionDenied):
            processing.run(REVIEW, image_id, "A1", {})

    [failed] = repo.query("processing_runs")
    assert failed["state"] == "failed" and failed["retryable"]
    with pytest.raises(PermissionDenied):
        processing.run(REVIEW, image_id, "A1", {})

    result = processing.run(new_reviewer, image_id, "A1", {})
    assert result.run_id == failed["_id"] and not result.reused
    [committed] = repo.query("processing_runs")
    assert committed["state"] == "committed"
    assert committed["actor_uid"] == new_reviewer.uid
