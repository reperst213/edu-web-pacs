"""등록 영상의 처리 전후, 태그와 ROI를 비교하는 P5."""

from base64 import b64encode
from io import BytesIO

import numpy as np
import plotly.graph_objects as go
import streamlit as st
from PIL import Image
from plotly.subplots import make_subplots

from core.roi import MIN_ROI_SIZE, roi_stats
from services import images, permissions, processing, review
from services.errors import AppError
from services.types import Roi
from ui.common import require_actor, show_error
from ui.case_nav import P9, case_bar, current_case, open_case  # 팀원 1 (12/12, #110)

OPTIONS = {"A1": "A1 색 보정", "A2": "A2 털 제거", "A3": "A3 병변 분할", "PIPELINE": "A1 → A2 → A3"}
SECTIONS = {"A1": "color_constancy", "A2": "hair_removal", "A3": "segmentation"}
SLIDERS = {
    "color_constancy": (("p", "색 보정 p", 1, 8, 6, 1), ("gamma", "감마", 1.0, 2.2, 1.0, 0.1)),
    "hair_removal": (("kernel", "털 검출 커널", 9, 25, 17, 1),
                     ("threshold", "털 검출 임계값", 10, 30, 10, 1),
                     ("inpaint_radius", "복원 반경", 3, 7, 5, 1)),
    "segmentation": (("blur", "블러 커널", 3, 11, 5, 2), ("morph", "형태학 커널", 3, 15, 7, 1)),
}


def png_source(rgb):
    buffer = BytesIO()
    Image.fromarray(rgb).save(buffer, format="PNG")
    return "data:image/png;base64," + b64encode(buffer.getvalue()).decode("ascii")


def show_comparison(original, result, roi, image_id):
    figure = make_subplots(rows=1, cols=2, subplot_titles=("원본", "결과"))
    figure.add_trace(go.Image(source=png_source(original)), row=1, col=1)
    if result is not None:
        figure.add_trace(go.Image(source=png_source(result)), row=1, col=2)
    else:
        figure.add_annotation(text="처리를 실행하면 결과가 표시됩니다.", x=0.5, y=0.5,
                              xref="x2 domain", yref="y2 domain", showarrow=False)
    h, w = original.shape[:2]
    figure.update_xaxes(visible=False, range=[-0.5, w - 0.5])
    figure.update_yaxes(visible=False, range=[h - 0.5, -0.5], scaleanchor=False)
    figure.update_yaxes(scaleanchor="x", scaleratio=1, row=1, col=1)
    figure.update_xaxes(matches="x", row=1, col=2)
    figure.update_yaxes(matches="y", row=1, col=2)
    if roi is not None:
        for column in (1, 2):
            figure.add_shape(type="rect", x0=roi.x - 0.5, y0=roi.y - 0.5,
                             x1=roi.x + roi.w - 0.5, y1=roi.y + roi.h - 0.5,
                             line=dict(color="#00A6FB", width=2), row=1, col=column)
    figure.update_layout(height=380, margin=dict(l=0, r=0, t=40, b=0), uirevision=image_id)  # 520이면 위아래 빈 띠
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": "hover", "displaylogo": False})


def show_statistics(original, result, roi, result_stats):
    if roi is None:
        before = result_stats.get("before")
        if before is None or result_stats.get("mask_area_ratio") is None:
            st.info("A3 또는 전체 파이프라인을 실행하면 병변 마스크 통계가 표시됩니다.")
            return
        after = result_stats
        st.caption("계산 영역 · 저장된 병변 마스크")
    else:
        before = roi_stats(original, roi=roi)
        after = roi_stats(result, roi=roi) if result is not None else None
        st.caption(f"계산 영역 · x={roi.x}, y={roi.y}, {roi.w} × {roi.h}px")
    area = result_stats.get("mask_area_ratio")
    if area is not None:
        st.caption(f"병변 마스크 면적 비율 · {area:.1%}")
    color_space = st.selectbox("색 공간", ["rgb", "lab"], format_func=str.upper)
    rows = []
    for label, stats in (("원본", before), ("결과", after)):
        if stats is None:
            continue
        for name, channel_stats in stats[color_space].items():
            rows.append({"영상": label, "채널": name, "평균": f"{channel_stats['mean']:.1f}",
                         "분산": f"{channel_stats['var']:.1f}", "표준편차": f"{channel_stats['std']:.1f}"})
    st.table(rows)
    channel = st.selectbox("히스토그램 채널", list(before[color_space]), key=f"hist.{color_space}")
    figure = go.Figure()
    for label, stats in (("원본", before), ("결과", after)):
        if stats is not None:
            hist = stats[color_space][channel]["hist"]
            edges = np.asarray(hist["edges"])
            figure.add_bar(name=label, x=(edges[1:] + edges[:-1]) / 2,
                           y=hist["counts"], width=np.diff(edges), opacity=0.6)
    figure.update_layout(barmode="overlay", xaxis_title=channel, yaxis_title="픽셀 수")
    st.plotly_chart(figure, width="stretch")


def settings(section, prefix):
    values = {}
    for name, label, lower, upper, default, step in SLIDERS[section]:
        values[name] = st.slider(label, lower, upper, default, step, key=f"{prefix}.{section}.{name}")
    if section == "segmentation":
        values["channel"] = st.selectbox("분할 채널", ["blue", "L*"], key=f"{prefix}.{section}.channel")
    return values


def restore(run, prefix):
    algorithm = run["algorithm"]
    if algorithm in OPTIONS:
        st.session_state[f"{prefix}.algorithm"] = algorithm
        groups = run["params"] if algorithm == "PIPELINE" else {SECTIONS[algorithm]: run["params"]}
        for section, params in groups.items():
            for name, value in params.items():
                st.session_state[f"{prefix}.{section}.{name}"] = value
    st.session_state[f"{prefix}.mask_roi"] = run.get("roi") is None
    for name, value in (run.get("roi") or {}).items():
        st.session_state[f"{prefix}.roi.{name}"] = value
    st.session_state[f"{prefix}.result"] = run.get("_id") or run["run_id"]


def main():
    actor = require_actor()
    case_id = current_case()  # 주소 → 이번 세션에 연 케이스 (12/12 PACS형, 팀장 적용 #110)
    try:
        case = review.load_case(actor, case_id)
        case_bar(actor, case, "뷰어 · 처리")
        registered = processing.list_case_images(actor, case_id)
        if not registered:
            st.info("이 케이스에 등록된 영상이 없습니다.")
            return
        labels = {item["_id"]: item.get("source_name") or item["_id"] for item in registered}
        repeated = {name for name in labels.values() if list(labels.values()).count(name) > 1}
        # 배치 (12/12 미니멀, 팀장 디자인): 왼쪽 넓게 영상, 오른쪽 좁게 조작. 기능·키는 그대로.
        view, panel = st.columns([2, 1], gap="medium")  # 3:1이면 오른쪽 글자가 잘림
        with panel:
            image_id = st.selectbox("등록 영상", list(labels),  # 같은 이름이 둘 이상일 때만 ID를 붙인다
                                    format_func=lambda item: labels[item] if labels[item] not in repeated
                                    else f"{labels[item]} · {item}", key=f"viewer.image.{case_id}")
        original = images.load_preview(actor, image_id)
        tags = images.get_tags(actor, image_id)
        history = processing.list_runs(actor, image_id)
    except AppError as exc:
        show_error(exc)
        return

    prefix = f"viewer.{image_id}"
    result_key = f"{prefix}.result"
    completed = {item["_id"]: item for item in history if item.get("state") == "committed"}
    h, w = original.shape[:2]
    roi = None
    with panel:
        if completed:
            prior = st.selectbox("완료된 처리 이력", list(completed),
                                 format_func=lambda item: f"{completed[item]['algorithm']} · {item[:10]}",
                                 key=f"{prefix}.history")
            st.button("이전 결과·설정 불러오기", on_click=restore, args=(completed[prior], prefix), width="stretch")
        failures = [item for item in history if item.get("state") == "failed"]
        if failures:
            with st.expander("실패한 처리 이력"):
                for item in failures:
                    st.write(f"{item.get('algorithm', '')} · {item.get('reason', '')}")

        if permissions._deny_reason(actor, "process.run", case) is None:
            algorithm = st.selectbox("알고리즘", list(OPTIONS), format_func=OPTIONS.get, key=f"{prefix}.algorithm")
            with st.expander("알고리즘 설정"):
                if algorithm == "PIPELINE":
                    params = {section: settings(section, prefix) for section in SLIDERS}
                else:
                    params = settings(SECTIONS[algorithm], prefix)
        else:
            algorithm = None

        mask_roi = st.checkbox("분할 마스크를 ROI로", key=f"{prefix}.mask_roi",
                               help="A3 병변 분할 또는 전체 파이프라인을 실행했을 때 그 마스크를 계산 영역으로 씁니다.")
        if not mask_roi and min(h, w) >= MIN_ROI_SIZE:
            with st.expander("관심 영역 (ROI)"):
                side = max(MIN_ROI_SIZE, min(h, w) // 3)  # 기본: 영상 가운데 (구석 64×64는 통계가 의미 없음)
                axes = (("x", "X 위치", 0, w - MIN_ROI_SIZE, (w - side) // 2),
                        ("y", "Y 위치", 0, h - MIN_ROI_SIZE, (h - side) // 2),
                        ("w", "너비 (px)", MIN_ROI_SIZE, w, min(w, side)),
                        ("h", "높이 (px)", MIN_ROI_SIZE, h, min(h, side)))
                values = {}
                for name, label, lower, upper, default in axes:
                    values[name] = (st.slider(label, lower, upper, default, key=f"{prefix}.roi.{name}")
                                    if lower < upper else lower)
                roi = Roi(values["x"], values["y"], min(values["w"], w - values["x"]),
                          min(values["h"], h - values["y"]))

        if algorithm is not None:
            if st.button("처리 실행", key=f"{prefix}.apply", type="primary", width="stretch",
                         disabled=mask_roi and algorithm in ("A1", "A2")):
                try:
                    run = processing.run(actor, image_id, algorithm, params, roi)
                    st.session_state[result_key] = run.run_id
                    st.success("이전 처리 결과를 불러왔습니다." if run.reused else "처리 결과를 저장했습니다.")
                except AppError as exc:
                    show_error(exc)

    result = None
    if st.session_state.get(result_key):
        try:
            result = processing.get_result(actor, image_id, st.session_state[result_key])
        except AppError as exc:
            show_error(exc)
    result_algo = (completed.get(result.run_id) or {}).get("algorithm") or algorithm if result is not None else None
    if result is not None and result_algo in ("A1", "A2"):
        with panel:
            if st.button("이 전처리 결과로 AI 분할 →", key=f"{prefix}.to_ai", width="stretch"):
                st.session_state["ai.handoff"] = {
                    "case_id": case_id,
                    "image_id": image_id,
                    "source_run_id": result.run_id,
                }
                open_case(case_id, page=P9)
    with view:
        show_comparison(original, result.result if result else None, roi, image_id)
        if roi is not None or mask_roi:
            show_statistics(original, result.result if result else None, roi, result.roi_stats if result else {})
        with st.expander("DICOM 태그"):
            st.table([{"태그": name, "값": value} for name, value in tags.items()])

main()
