"""유사 병변 검색 (특화 기능, FR-15·16). 담당: 팀원 4. 명세는 계획서 8장.

흐름
1. 질의: 등록 영상의 처리용 사본(긴 변 1,024px)에서 ROI(선택)를 잘라
   최종 파이프라인 core.algorithms.run_pipeline() → (RGB, bool 마스크, info)을 돌린다.
   info["failed"]이면 검색하지 않고 ProcessingFailed로 안내한다.
2. core.features.extract()로 75차원 특징을 만든다.
3. 검색 대상 특징 행렬(DATA_DIR/features/search_index.npz, scripts/build_features.py features로 만듦)과
   묶음별 거리(색 통계·색 분포·모양)를 가중 평균해 가까운 K장을 고른다.
4. 결과는 search_runs/{search_id}에 남기고, 검토자가 고른 사례는 리포트 참고 사례로 넣는다.

제외 규칙 (계획서 8장): 질의 사진 자신, 같은 patient_id, 같은 lesion_id, 공식 중복 쌍,
분할에 실패한 검색 대상. 몇 장을 뺐는지는 SearchResult.excluded_count로 돌려준다.

버전: 특징 행렬에는 만들 때의 ALGO_VERSION·FEATURE_VERSION을 넣는다. 지금 코드와 다르면
질의와 대상이 다른 방식으로 계산된 것이므로 검색하지 않고 다시 만들라고 안내한다.

권한: 검색 = "search.run"(배정된 검토자·관리자), 참고 사례 선택 = 리포트 쓰기 권한("note.write",
배정된 검토자 + 검토 중). 관리자는 조회만 할 수 있다 (계획서 18.2).
"""
import csv
import logging
import math
import os
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from core import algorithms, features
from repositories.base import Repository
from services import audit, images, permissions, reports
from services.errors import NotFound, ProcessingFailed, StorageError, ValidationError
from services.types import Actor, Roi, SearchResult
from storage import files

COLLECTION = "search_runs"
INDEX_REL = "features/search_index.npz"
THUMBS_DIR = "thumbs"
MANIFEST = Path(__file__).resolve().parents[1] / "data_manifest"
SUBSET_CSV = MANIFEST / "subset.csv"
DUPLICATES_CSV = MANIFEST / "isic2020_duplicates.csv"

DEFAULT_K = 5
MAX_K = 10
MIN_ROI_SIZE = 64  # 털 검출 커널(최대 25px)·분할 형태학이 의미를 갖는 최소 크기
GROUP_ORDER = ("color", "hist", "shape")  # weights 순서
META_FIELDS = ("patient_id", "lesion_id", "diagnosis", "benign_malignant", "anatom_site")

logger = logging.getLogger("dermapacs")
_repo: Repository | None = None
_index_cache: dict = {}


def configure(repo: Repository | None) -> None:
    global _repo
    _repo = repo


def _get_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("search.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


# ── 특징 행렬 파일 ────────────────────────────────────────────────

def save_index(path: Path, ids: list[str], matrix: np.ndarray, failed: list[bool],
               reasons: list[str], meta: dict[str, list[str]]) -> None:
    """특징 행렬을 npz로 저장한다 (tmp에 다 쓴 뒤 한 번에 바꿔 끼움)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".npz.tmp")
    os.close(fd)
    tmp = Path(name)
    try:
        with open(tmp, "wb") as f:
            np.savez_compressed(
                f, ids=np.array(ids, dtype=str), X=np.asarray(matrix, dtype=np.float32),
                failed=np.array(failed, dtype=bool), reasons=np.array(reasons, dtype=str),
                algo_version=np.array(algorithms.ALGO_VERSION),
                feature_version=np.array(features.FEATURE_VERSION),
                built_at=np.array(datetime.now(timezone.utc).isoformat()),
                **{f"meta_{k}": np.array(meta.get(k, [""] * len(ids)), dtype=str) for k in META_FIELDS})
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load_index(path: Path | None = None) -> dict:
    """특징 행렬을 읽는다. 파일이 바뀌지 않았으면 메모리에 둔 것을 다시 쓴다."""
    path = path or files.resolve(INDEX_REL)
    try:
        stat = path.stat()
    except FileNotFoundError:
        raise StorageError("검색 대상 특징 행렬이 아직 없습니다. 관리자에게 "
                           "scripts/build_features.py features 결과를 올려 달라고 요청하세요.") from None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _index_cache.get("key") == key:
        return _index_cache["index"]
    try:
        with np.load(path, allow_pickle=False) as z:
            index = {
                "ids": [str(i) for i in z["ids"]], "X": z["X"].astype(np.float32),
                "failed": z["failed"].astype(bool), "reasons": [str(r) for r in z["reasons"]],
                "algo_version": str(z["algo_version"]), "feature_version": str(z["feature_version"]),
                "built_at": str(z["built_at"]),
                "meta": {k: [str(v) for v in z[f"meta_{k}"]] for k in META_FIELDS},
            }
    except (OSError, KeyError, ValueError) as exc:
        raise StorageError("검색 대상 특징 행렬을 읽을 수 없습니다. 파일을 다시 만들어 주세요.") from exc
    if index["X"].shape != (len(index["ids"]), features.FEATURE_DIM):
        raise StorageError("검색 대상 특징 행렬의 크기가 맞지 않습니다. 다시 만들어 주세요.")
    ok = ~index["failed"]
    X = index["X"][ok]
    index["mean"] = X.mean(axis=0) if len(X) else np.zeros(features.FEATURE_DIM, np.float32)
    std = X.std(axis=0) if len(X) else np.ones(features.FEATURE_DIM, np.float32)
    index["std"] = np.where(std > 1e-6, std, 1.0).astype(np.float32)
    _index_cache.clear()
    _index_cache.update(key=key, index=index)
    return index


def check_versions(index: dict) -> None:
    if index["algo_version"] != algorithms.ALGO_VERSION or index["feature_version"] != features.FEATURE_VERSION:
        raise StorageError(
            f"검색 대상 특징 행렬이 다른 버전으로 만들어졌습니다 (행렬: 알고리즘 {index['algo_version']}·"
            f"특징 {index['feature_version']}, 지금: {algorithms.ALGO_VERSION}·{features.FEATURE_VERSION}). "
            "scripts/build_features.py features로 다시 만들어 주세요.")


# ── 거리 ─────────────────────────────────────────────────────────

def group_distances(query: np.ndarray, X: np.ndarray, mean: np.ndarray, std: np.ndarray) -> dict:
    """묶음별 거리 (N,). 색 통계·모양은 표준화한 RMS 거리, 색 분포는 총변동 거리(0~1)."""
    out = {}
    for name in GROUP_ORDER:
        s = features.GROUPS[name]
        if name == "hist":
            out[name] = 0.5 * np.abs(X[:, s] - query[s]).sum(axis=1)
        else:
            z = (X[:, s] - query[s]) / std[s]
            out[name] = np.sqrt((z ** 2).mean(axis=1))
    return out


def combine(parts: dict, weights: tuple[float, float, float]) -> np.ndarray:
    total = sum(weights)
    return sum(w * parts[name] for name, w in zip(GROUP_ORDER, weights)) / total


def _check_weights(weights) -> tuple[float, float, float]:
    try:
        values = tuple(float(w) for w in weights)
    except (TypeError, ValueError):
        raise ValidationError("가중치는 숫자 3개여야 합니다.") from None
    if len(values) != 3 or any(not math.isfinite(w) or w < 0 for w in values) or sum(values) <= 0:
        raise ValidationError("가중치는 0 이상 숫자 3개이고, 하나 이상은 0보다 커야 합니다.")
    return values


def _check_roi(roi, height: int, width: int) -> None:
    if roi is None:
        return
    if not isinstance(roi, Roi) or any(type(v) is not int for v in asdict(roi).values()):
        raise ValidationError("ROI 좌표와 크기는 정수여야 합니다.")
    if roi.w < MIN_ROI_SIZE or roi.h < MIN_ROI_SIZE:
        raise ValidationError(f"검색용 ROI는 너비·높이가 각각 {MIN_ROI_SIZE}px 이상이어야 합니다.")
    if roi.x < 0 or roi.y < 0 or roi.x + roi.w > width or roi.y + roi.h > height:
        raise ValidationError("ROI가 영상 범위를 벗어났습니다.")


# ── 제외 규칙에 쓰는 메타데이터 ───────────────────────────────────

def _read_subset() -> dict[str, dict]:
    try:
        with open(SUBSET_CSV, newline="", encoding="utf-8") as f:
            return {r["image_name"]: r for r in csv.DictReader(f)}
    except OSError:
        return {}


def _duplicate_partners(name: str) -> set[str]:
    partners = set()
    try:
        with open(DUPLICATES_CSV, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row["image_name_1"] == name:
                    partners.add(row["image_name_2"])
                elif row["image_name_2"] == name:
                    partners.add(row["image_name_1"])
    except OSError:
        pass
    return partners


def _query_identity(image: dict) -> dict:
    name = image.get("source_name") or ""
    row = _read_subset().get(name, {})
    tags = image.get("dicom_tags") or {}
    patient = row.get("patient_id") or tags.get("PatientID") or tags.get("환자 ID") or ""
    lesion = image.get("lesion_id") or row.get("lesion_id") or ""
    return {"name": name, "patient_id": str(patient), "lesion_id": str(lesion),
            "duplicates": _duplicate_partners(name) if name else set()}


def exclusion_mask(index: dict, identity: dict) -> np.ndarray:
    """True = 후보에서 뺀다."""
    meta = index["meta"]
    out = np.array(index["failed"], dtype=bool, copy=True)
    for i, name in enumerate(index["ids"]):
        if (name == identity["name"] or name in identity["duplicates"]
                or (identity["patient_id"] and meta["patient_id"][i] == identity["patient_id"])
                or (identity["lesion_id"] and meta["lesion_id"][i] == identity["lesion_id"])):
            out[i] = True
    return out


# ── 서비스 함수 ──────────────────────────────────────────────────

def _load(repo: Repository, image_id: str) -> tuple[dict, dict]:
    image = repo.get("images", image_id)
    case = repo.get("cases", image["case_id"]) if image else None
    if case is None:
        raise NotFound("영상 또는 연결된 케이스를 찾을 수 없습니다.")
    return image, case


def search_similar(actor: Actor, image_id: str, roi: Roi | None = None,
                   weights: tuple[float, float, float] = (1.0, 1.0, 1.0),
                   k: int = DEFAULT_K) -> SearchResult:
    """같은 patient_id·lesion_id·공식 중복 쌍·분할 실패 후보는 제외한다."""
    repo = _get_repo()
    image, case = _load(repo, image_id)
    permissions.require(actor, "search.run", case)
    if type(k) is not int or not 1 <= k <= MAX_K:
        raise ValidationError(f"K는 1~{MAX_K} 사이 정수여야 합니다.")
    weights = _check_weights(weights)

    index = load_index()
    check_versions(index)

    rgb = images.load_preview(actor, image_id)
    _check_roi(roi, *rgb.shape[:2])
    crop = rgb if roi is None else rgb[roi.y:roi.y + roi.h, roi.x:roi.x + roi.w]
    try:
        result, mask, info = algorithms.run_pipeline(np.ascontiguousarray(crop))
    except (ValueError, TypeError) as exc:
        raise ProcessingFailed("질의 영상에 처리 파이프라인을 적용하지 못했습니다.") from exc
    if info.get("failed"):
        raise ProcessingFailed(f"질의 병변 분할에 실패했습니다: {info.get('reason')} "
                               "ROI를 병변 둘레로 다시 잡아 보세요.")
    try:
        query = features.extract(result, mask)
    except ValueError as exc:
        raise ProcessingFailed(str(exc)) from exc

    excluded = exclusion_mask(index, _query_identity(image))
    candidates = np.flatnonzero(~excluded)
    if len(candidates) == 0:
        raise StorageError("제외 규칙을 적용하고 남은 검색 대상이 없습니다.")
    X = index["X"][candidates]
    parts = group_distances(query, X, index["mean"], index["std"])
    total = combine(parts, weights)
    order = sorted(range(len(candidates)), key=lambda j: (float(total[j]), index["ids"][candidates[j]]))[:k]

    items = []
    for rank, j in enumerate(order, start=1):
        i = int(candidates[j])
        name = index["ids"][i]
        items.append({
            "rank": rank, "image_name": name, "distance": round(float(total[j]), 4),
            "parts": {g: round(float(parts[g][j]), 4) for g in GROUP_ORDER},
            **{f: index["meta"][f][i] for f in ("diagnosis", "benign_malignant", "anatom_site")},
            "thumb_path": f"{THUMBS_DIR}/{name}.jpg",
            "summary": features.summary(index["X"][i]),
        })

    search_id = "SRCH-" + uuid.uuid4().hex[:12]
    repo.create(COLLECTION, search_id, {
        "search_id": search_id, "case_id": image["case_id"],
        "image_id": image_id, "actor_uid": actor.uid,
        "roi": asdict(roi) if roi is not None else None, "weights": list(weights), "k": k,
        "algo_version": algorithms.ALGO_VERSION, "feature_version": features.FEATURE_VERSION,
        "index_built_at": index["built_at"],
        "query": {**features.summary(query), "seg_area_ratio": round(float(info["area_ratio"]), 4),
                  "hair_area_ratio": round(float(info.get("hair_area_ratio", 0.0)), 4)},
        "items": items, "excluded_count": int(excluded.sum()), "selected_ids": [],
        "created_at": datetime.now(timezone.utc),
    })
    try:
        audit.log(actor, "search.run", f"{COLLECTION}/{search_id}", "allow",
                  reason=f"{image_id} 유사 병변 검색 K={k}")
    except Exception:
        logger.exception("감사 로그 기록 실패 (search.run allow, %s)", search_id)
    return SearchResult(search_id, items, int(excluded.sum()))


def get_search(actor: Actor, search_id: str) -> dict:
    """저장된 검색 결과 (P6 다시 보기용)."""
    repo = _get_repo()
    record = repo.get(COLLECTION, search_id)
    if record is None:
        raise NotFound("검색 기록을 찾을 수 없습니다.")
    _, case = _load(repo, record["image_id"])
    permissions.require(actor, "search.run", case)
    return record


def thumb_path(item: dict) -> Path:
    return files.resolve(item["thumb_path"])


def select_references(actor: Actor, search_id: str, image_ids: list[str]) -> None:
    """검색 결과에서 고른 사례를 리포트 참고 사례에 더한다 (이미 있는 것은 그대로)."""
    repo = _get_repo()
    record = repo.get(COLLECTION, search_id)
    if record is None:
        raise NotFound("검색 기록을 찾을 수 없습니다.")
    _, case = _load(repo, record["image_id"])
    permissions.require(actor, "note.write", case)  # 관리자는 여기서 거부된다 (조회만)
    if isinstance(image_ids, str) or not all(isinstance(i, str) for i in image_ids or []):
        raise ValidationError("참고 사례 목록 형식이 올바르지 않습니다.")
    chosen = list(dict.fromkeys(image_ids or []))
    known = {item["image_name"] for item in record.get("items", [])}
    unknown = [i for i in chosen if i not in known]
    if unknown:
        raise ValidationError(f"이 검색 결과에 없는 사례입니다: {', '.join(unknown)}")
    if not chosen:
        raise ValidationError("참고 사례를 하나 이상 고르세요.")

    case_id = record["case_id"]
    report = reports.get_report(actor, case_id)
    refs = list(dict.fromkeys([*report["reference_image_ids"], *chosen]))
    reports.save_draft(actor, case_id, report["findings"], report["used_run_ids"], refs)
    repo.update(COLLECTION, search_id, {
        "selected_ids": list(dict.fromkeys([*record.get("selected_ids", []), *chosen]))})
