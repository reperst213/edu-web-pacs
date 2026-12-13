"""P6 유사 병변 검색 (특화 기능, FR-15·16, 계획서 8장). 담당: 팀원 4 (화면 배치·케이스 바: 팀장, #110).

질의 병변(등록 영상 + 선택 ROI) → 최종 파이프라인 → 특징 → 가까운 K장 비교 카드.
검토자는 카드에서 고른 사례를 리포트 참고 사례로 넣는다 (관리자는 조회만).
"""
import numpy as np
import streamlit as st
from PIL import Image, ImageDraw

from core.features import GROUP_LABELS
from services import cases, images, processing, review, search
from services.errors import AppError
from services.types import Roi
from ui.case_nav import P7, case_bar, current_case  # 팀장 디자인 (#110): 케이스 바·케이스 유지
from ui.common import require_actor, show_error

WEIGHT_LABELS = [GROUP_LABELS[g] for g in search.GROUP_ORDER]
# 비교 카드 글자 (화면 표시만, 저장 값은 ISIC 원문 그대로)
DIAGNOSIS_KO = {"nevus": "모반", "melanoma": "흑색종", "unknown": "미상", "seborrheic keratosis": "지루각화증",
                "lentigo NOS": "흑자", "lichenoid keratosis": "태선양 각화증", "solar lentigo": "일광 흑자",
                "cafe-au-lait macule": "밀크커피반점", "atypical melanocytic proliferation": "비정형 멜라닌세포 증식"}
BENIGN_KO = {"benign": "양성", "malignant": "악성"}


def with_roi(rgb: np.ndarray, roi: Roi | None) -> Image.Image:
    img = Image.fromarray(rgb)
    if roi is not None:
        ImageDraw.Draw(img).rectangle([roi.x, roi.y, roi.x + roi.w - 1, roi.y + roi.h - 1],
                                      outline=(0, 166, 251), width=3)
    return img


def roi_inputs(prefix: str, height: int, width: int) -> Roi | None:
    if not st.checkbox("ROI 지정 (끄면 영상 전체)", key=f"{prefix}.use_roi"):
        return None
    size = search.MIN_ROI_SIZE
    side = min(width, height, 512)  # 기본: 영상 가운데 (뷰어와 같은 기준)
    c1, c2 = st.columns(2)
    x = c1.number_input("x", 0, max(0, width - size), max(0, (width - side) // 2), key=f"{prefix}.x")
    y = c2.number_input("y", 0, max(0, height - size), max(0, (height - side) // 2), key=f"{prefix}.y")
    w = c1.number_input("너비", size, width, side, key=f"{prefix}.w")
    h = c2.number_input("높이", size, height, side, key=f"{prefix}.h")
    return Roi(int(x), int(y), int(w), int(h))


def show_card(item: dict, query: dict, selectable: bool, key: str) -> bool:
    path = search.thumb_path(item)
    if path.exists():
        st.image(str(path), width="stretch")
    else:
        st.caption("(썸네일 없음)")
    st.markdown(f"**{item['rank']}. {item['image_name']}**")
    dx = item.get("diagnosis") or ""
    label = DIAGNOSIS_KO.get(dx, dx) or "진단 정보 없음"
    bm = BENIGN_KO.get(item.get("benign_malignant") or "", item.get("benign_malignant") or "-")
    st.caption(f"참고 진단 · {label}({bm}) · {cases.body_site_label(item.get('anatom_site'))}")
    st.caption(f"거리 {item['distance']:.3f} · "
               + " · ".join(f"{GROUP_LABELS[g]} {item['parts'][g]:.2f}" for g in search.GROUP_ORDER))
    s = item["summary"]
    rows = [("밝기 L*", query["L_mean"], s["L_mean"]), ("색 다양도", query["color_variety"], s["color_variety"]),
            ("면적", query["area_ratio"], s["area_ratio"]), ("비대칭", query["asymmetry"], s["asymmetry"]),
            ("경계 불규칙", query["border_irregularity"], s["border_irregularity"])]
    # 좁은 카드에서 표(dataframe)는 '후보' 열이 잘려서, 세 칸짜리 작은 HTML 표로 그린다
    cells = "".join(f'<tr><td style="color:#8E949B;padding:2px 6px 2px 0;">{n}</td>'
                    f'<td style="text-align:right;padding:2px 6px;">{q:.2f}</td>'
                    f'<td style="text-align:right;padding:2px 0 2px 6px;">{c:.2f}</td></tr>' for n, q, c in rows)
    st.markdown('<table style="width:100%;font-size:0.75rem;border-collapse:collapse;white-space:nowrap;">'
                '<tr style="color:#8E949B;"><th style="text-align:left;font-weight:400;">근거</th>'
                '<th style="text-align:right;font-weight:400;">질의</th>'
                f'<th style="text-align:right;font-weight:400;">후보</th></tr>{cells}</table>',
                unsafe_allow_html=True)
    return st.checkbox("참고 사례로 고르기", key=key, disabled=not selectable)


def main():
    actor = require_actor()
    case_id = current_case()  # 주소 → 이번 세션에 연 케이스 (12/13 PACS형, 팀장 적용 #110)
    try:
        case = review.load_case(actor, case_id)
        case_bar(actor, case, "유사 병변")
        registered = processing.list_case_images(actor, case_id)
        if not registered:
            st.info("이 케이스에 등록된 영상이 없습니다.")
            return
        labels = {item["_id"]: item.get("source_name") or item["_id"] for item in registered}
        repeated = {name for name in labels.values() if list(labels.values()).count(name) > 1}
        # 배치 (뷰어와 같게): 왼쪽 넓게 질의 영상, 오른쪽 좁게 조건·검색. 기능·key는 그대로.
        view, panel = st.columns([2, 1], gap="medium")
        with panel:
            image_id = st.selectbox("질의 영상", list(labels),
                                    format_func=lambda i: labels[i] if labels[i] not in repeated
                                    else f"{labels[i]} · {i}", key=f"search.image.{case_id}")
        preview = images.load_preview(actor, image_id)
    except AppError as exc:
        show_error(exc)
        return

    prefix = f"search.{image_id}"
    with panel:
        with st.expander("관심 영역 (ROI)"):
            roi = roi_inputs(prefix, *preview.shape[:2])
        with st.expander("가중치"):
            weights = tuple(float(st.slider(label, 0.0, 3.0, 1.0, 0.5, key=f"{prefix}.w{i}"))
                            for i, label in enumerate(WEIGHT_LABELS))
        k = st.slider("보여 줄 사례 수", 1, search.MAX_K, search.DEFAULT_K, key=f"{prefix}.k")
        if st.button("검색", type="primary", key=f"{prefix}.run", width="stretch"):
            try:
                with st.spinner("질의 병변을 분할하고 특징을 비교하는 중…"):
                    result = search.search_similar(actor, image_id, roi=roi, weights=weights, k=k)
                st.session_state[f"{prefix}.last"] = result.search_id
            except AppError as exc:
                show_error(exc)
    with view:
        st.image(with_roi(preview, roi), width="stretch")
        st.caption("색·색 분포·모양 특징이 가까운 ISIC 사진을 찾습니다. 참고 진단은 ISIC 라벨이며 진단 결과가 아닙니다.")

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
    st.caption(f"제외 {record['excluded_count']}장(같은 환자·병변·공식 중복·분할 실패) · "
               f"질의 병변 면적 {q['seg_area_ratio']:.1%} · 털 {q['hair_area_ratio']:.1%} · "
               f"알고리즘 {record['algo_version']} · 특징 {record['feature_version']}")
    selectable = actor.role == "reviewer" and case.get("status") == "IN_REVIEW"
    if actor.role == "admin":
        st.caption("관리자는 검색 결과를 조회만 할 수 있습니다.")
    elif not selectable:
        st.caption("참고 사례는 '검토 중' 상태에서 고를 수 있습니다.")

    chosen = []
    items = record["items"]
    for start in range(0, len(items), 3):
        for col, item in zip(st.columns(3, gap="medium"), items[start:start + 3]):
            with col:
                already = item["image_name"] in record.get("selected_ids", [])
                if show_card(item, q, selectable and not already, f"{search_id}.{item['image_name']}"):
                    chosen.append(item["image_name"])
                if already:
                    st.caption("리포트에 넣음")

    act, go = st.columns([2, 1])
    if selectable and act.button("고른 사례를 리포트 참고 사례로 넣기", type="primary", disabled=not chosen):
        try:
            search.select_references(actor, search_id, chosen)
            st.success(f"{len(chosen)}건을 리포트 참고 사례에 넣었습니다.")
            record = search.get_search(actor, search_id)
        except AppError as exc:
            show_error(exc)

    if actor.role != "admin" and record.get("selected_ids"):
        if go.button("리포트 탭으로 →", type="tertiary", key=f"search.to_p7.{search_id}"):
            st.switch_page(P7, query_params={"case_id": case_id})

main()
