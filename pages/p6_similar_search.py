"""P6 유사 병변 검색 (특화 기능, FR-15·16, 계획서 8장). 담당: 팀원 4.

질의 병변(등록 영상 + 선택 ROI) → 최종 파이프라인 → 특징 → 가까운 K장 비교 카드.
검토자는 카드에서 고른 사례를 리포트 참고 사례로 넣는다 (관리자는 조회만).
"""
import numpy as np
import streamlit as st
from PIL import Image, ImageDraw

from core.features import GROUP_LABELS
from services import images, processing, review, search
from services.errors import AppError
from services.types import Roi
from ui.common import require_actor, show_error

WEIGHT_LABELS = [GROUP_LABELS[g] for g in search.GROUP_ORDER]


def with_roi(rgb: np.ndarray, roi: Roi | None) -> Image.Image:
    img = Image.fromarray(rgb)
    if roi is not None:
        ImageDraw.Draw(img).rectangle([roi.x, roi.y, roi.x + roi.w - 1, roi.y + roi.h - 1],
                                      outline=(0, 166, 251), width=3)
    return img


def roi_inputs(prefix: str, height: int, width: int) -> Roi | None:
    if not st.checkbox("ROI 지정 (끄면 영상 전체)", key=f"{prefix}.use_roi"):
        return None
    c1, c2, c3, c4 = st.columns(4)
    size = search.MIN_ROI_SIZE
    x = c1.number_input("x", 0, max(0, width - size), 0, key=f"{prefix}.x")
    y = c2.number_input("y", 0, max(0, height - size), 0, key=f"{prefix}.y")
    w = c3.number_input("너비", size, width, min(width, 512), key=f"{prefix}.w")
    h = c4.number_input("높이", size, height, min(height, 512), key=f"{prefix}.h")
    return Roi(int(x), int(y), int(w), int(h))


def show_card(item: dict, query: dict, selectable: bool, key: str) -> bool:
    path = search.thumb_path(item)
    if path.exists():
        st.image(str(path), width="stretch")
    else:
        st.caption("(썸네일 없음)")
    st.markdown(f"**{item['rank']}. {item['image_name']}**")
    label = item.get("diagnosis") or "진단 정보 없음"
    st.caption(f"참고 진단 · {label} ({item.get('benign_malignant') or '-'}) · {item.get('anatom_site') or '-'}")
    st.caption(f"거리 {item['distance']:.3f} · "
               + " · ".join(f"{GROUP_LABELS[g]} {item['parts'][g]:.2f}" for g in search.GROUP_ORDER))
    s = item["summary"]
    rows = [("L* 평균", query["L_mean"], s["L_mean"]), ("색 다양도", query["color_variety"], s["color_variety"]),
            ("면적 비율", query["area_ratio"], s["area_ratio"]), ("비대칭도", query["asymmetry"], s["asymmetry"]),
            ("경계 불규칙도", query["border_irregularity"], s["border_irregularity"])]
    st.dataframe([{"근거": n, "질의": q, "후보": c} for n, q, c in rows], hide_index=True, width="stretch")
    return st.checkbox("참고 사례로 고르기", key=key, disabled=not selectable)


def main():
    actor = require_actor()
    st.title("유사 병변 검색")
    st.caption("질의 병변과 특징(색·색 분포·모양)이 가까운 ISIC 사진을 보여 줍니다. "
               "참고 진단은 ISIC 라벨이며 진단 결과가 아닙니다.")
    case_id = st.text_input("케이스 ID", value=st.query_params.get("case_id", ""), placeholder="MC-0001").strip()
    if not case_id:
        st.info("케이스 ID를 입력하면 등록된 영상으로 검색할 수 있습니다.")
        return
    try:
        case = review.load_case(actor, case_id)
        registered = processing.list_case_images(actor, case_id)
        if not registered:
            st.info("이 케이스에 등록된 영상이 없습니다.")
            return
        labels = {item["_id"]: item.get("source_name") or item["_id"] for item in registered}
        image_id = st.selectbox("질의 영상", list(labels), format_func=lambda i: f"{labels[i]} · {i}",
                                key=f"search.image.{case_id}")
        preview = images.load_preview(actor, image_id)
    except AppError as exc:
        show_error(exc)
        return

    prefix = f"search.{image_id}"
    left, right = st.columns([1, 1])
    with right:
        roi = roi_inputs(prefix, *preview.shape[:2])
        st.markdown("**가중치**")
        cols = st.columns(3)
        weights = tuple(float(c.slider(label, 0.0, 3.0, 1.0, 0.5, key=f"{prefix}.w{i}"))
                        for i, (c, label) in enumerate(zip(cols, WEIGHT_LABELS)))
        k = st.slider("K (보여 줄 사례 수)", 1, search.MAX_K, search.DEFAULT_K, key=f"{prefix}.k")
        if st.button("검색", type="primary", key=f"{prefix}.run"):
            try:
                with st.spinner("질의 병변을 분할하고 특징을 비교하는 중…"):
                    result = search.search_similar(actor, image_id, roi=roi, weights=weights, k=k)
                st.session_state[f"{prefix}.last"] = result.search_id
            except AppError as exc:
                show_error(exc)
    with left:
        st.image(with_roi(preview, roi), caption=f"{labels[image_id]} (처리용 사본)", width="stretch")

    search_id = st.session_state.get(f"{prefix}.last")
    if not search_id:
        return
    try:
        record = search.get_search(actor, search_id)
    except AppError as exc:
        show_error(exc)
        return

    q = record["query"]
    st.subheader("비교 카드")
    st.caption(f"{search_id} · 제외 {record['excluded_count']}장(같은 환자·병변·공식 중복·분할 실패) · "
               f"질의 병변 면적 {q['seg_area_ratio']:.1%} · 털 {q['hair_area_ratio']:.1%} · "
               f"알고리즘 {record['algo_version']} · 특징 {record['feature_version']}")
    selectable = actor.role == "reviewer" and case.get("status") == "IN_REVIEW"
    if actor.role == "admin":
        st.info("관리자는 검색 결과를 조회만 할 수 있습니다.")
    elif not selectable:
        st.info("참고 사례는 '검토 중' 상태에서 고를 수 있습니다.")

    chosen = []
    items = record["items"]
    for start in range(0, len(items), 3):
        for col, item in zip(st.columns(3), items[start:start + 3]):
            with col:
                already = item["image_name"] in record.get("selected_ids", [])
                if show_card(item, q, selectable and not already, f"{search_id}.{item['image_name']}"):
                    chosen.append(item["image_name"])
                if already:
                    st.caption("리포트에 넣음")

    if selectable and st.button("고른 사례를 리포트 참고 사례로 넣기", disabled=not chosen):
        try:
            search.select_references(actor, search_id, chosen)
            st.success(f"{len(chosen)}건을 리포트 참고 사례에 넣었습니다.")
            record = search.get_search(actor, search_id)
        except AppError as exc:
            show_error(exc)

    if actor.role != "admin" and record.get("selected_ids"):
        if st.button("P7 리포트로 이동", key=f"search.to_p7.{search_id}"):
            st.switch_page("pages/p7_report.py", query_params={"case_id": case_id})


main()
