"""P9 AI 병변 분할 (사전학습 U-Net ONNX 모델 추론 · 전통 A3 비교).

- 기본 영상처리(P5, A1~A3)와 구분된 사전학습 AI 분할 task 화면이다.
- 배정된 검토자(검토 중)가 실행하고, 권한 있는 사용자는 저장된 결과를 다시 조회할 수 있다.
"""
import streamlit as st

from core import ai_segmentation as ai_core
from services import ai_segmentation as ai_svc
from services import images, permissions, processing, reports, review
from services.errors import AppError
from ui.case_nav import case_bar, current_case
from ui.common import field, mono, require_actor, show_error


def main():
    actor = require_actor()
    case_id = current_case()
    try:
        case = review.load_case(actor, case_id)
        case_bar(actor, case, "AI 분할")
        registered = processing.list_case_images(actor, case_id)
        if not registered:
            st.info("이 케이스에 등록된 영상이 없습니다.")
            return
        labels = {item["_id"]: item.get("source_name") or item["_id"] for item in registered}
        repeated = {name for name in labels.values() if list(labels.values()).count(name) > 1}
        view, panel = st.columns([2, 1], gap="medium")
        with panel:
            image_id = st.selectbox(
                "분석 영상", list(labels),
                format_func=lambda i: labels[i] if labels[i] not in repeated else f"{labels[i]} · {i}",
                key=f"ai.image.{case_id}",
            )
        original = images.load_preview(actor, image_id)
        history = ai_svc.list_runs(actor, image_id)
    except AppError as exc:
        show_error(exc)
        return

    info = ai_svc.model_info()
    prefix = f"ai.{image_id}"
    last_key = f"{prefix}.last"
    a3_key = f"{prefix}.a3_overlay"
    can_run = permissions._deny_reason(actor, "process.run", case) is None

    with panel:
        st.caption("사전학습 AI 모델")
        model_html = (
            '<span class="dp-mono" style="font-family:\'IBM Plex Mono\',ui-monospace,monospace;'
            f'font-size:0.84rem;overflow-wrap:anywhere;">{info["model_id"]}</span>'
        )
        st.markdown(
            field("모델", model_html)
            + field("구조 · 학습 데이터", f"{info['arch']} · {info['dataset']} ({info['license']})")
            + field("입력 크기", mono(f"{info['input_size']} × {info['input_size']} RGB")),
            unsafe_allow_html=True,
        )
        if not info["available"]:
            st.warning("모델 파일(.onnx)이 서버에 아직 없습니다. scripts/download_ai_model.py로 준비하세요.")

        if can_run:
            threshold = st.slider(
                "분할 임계값 (probability)",
                ai_core.MIN_THRESHOLD, ai_core.MAX_THRESHOLD, ai_core.DEFAULT_THRESHOLD, 0.05,
                key=f"{prefix}.threshold",
            )
            if st.button("AI 병변 분할 실행", type="primary", width="stretch",
                         key=f"{prefix}.run", disabled=not info["available"]):
                try:
                    with st.spinner("사전학습 U-Net 모델로 병변 영역을 추론하는 중…"):
                        out = ai_svc.run(actor, image_id, threshold=threshold)
                    st.session_state[last_key] = out["run_id"]
                    st.session_state[a3_key] = out.get("a3_overlay")
                    st.success(f"AI 분할 결과를 저장했습니다 ({out['inference_ms']:.0f} ms).")
                    history = ai_svc.list_runs(actor, image_id)
                except AppError as exc:
                    show_error(exc)
        else:
            st.caption("AI 분할 실행은 배정된 검토자가 '검토 중' 상태에서만 할 수 있습니다.")

        if history:
            st.divider()
            by_id = {item["_id"]: item for item in history}
            selected_id = st.session_state.get(last_key)
            if selected_id not in by_id:
                selected_id = history[0]["_id"]
            picked = st.selectbox(
                "저장된 AI 실행 이력",
                list(by_id),
                index=list(by_id).index(selected_id),
                format_func=lambda rid: (
                    f"{rid[:11]} · thr {by_id[rid].get('threshold', 0.5):.2f} · "
                    f"면적 {by_id[rid].get('area_ratio', 0.0):.1%} · "
                    f"{reports.format_kst(by_id[rid].get('created_at'))}"
                ),
                key=f"{prefix}.history",
            )
            st.session_state[last_key] = picked

    active_id = st.session_state.get(last_key) or (history[0]["_id"] if history else None)
    result = None
    if active_id:
        try:
            result = ai_svc.get_result(actor, image_id, active_id)
        except AppError as exc:
            show_error(exc)

    with view:
        c1, c2 = st.columns(2, gap="small")
        c1.caption("원본")
        c1.image(original, width="stretch")
        c2.caption("AI 병변 분할 (U-Net · ResNet50)")
        if result is not None:
            c2.image(result["overlay"], width="stretch")
        else:
            c2.info("오른쪽에서 'AI 병변 분할 실행'을 누르면 모델 추론 결과가 표시됩니다.")

        if result is not None:
            if result.get("failed"):
                st.warning(f"주의 · {result.get('reason')}")
            m1, m2, m3, m4 = st.columns(4)
            m1.markdown(field("AI 병변 면적", mono(f"{result.get('area_ratio', 0.0):.1%}")), unsafe_allow_html=True)
            m2.markdown(field("평균 신뢰도", mono(f"{result.get('mean_confidence', 0.0):.3f}")), unsafe_allow_html=True)
            m3.markdown(field("추론 시간", mono(f"{result.get('inference_ms', 0.0):.0f} ms")), unsafe_allow_html=True)
            a3_text = "A3 실패" if result.get("a3_failed") else f"{result.get('dice_vs_a3', 0.0):.3f}"
            m4.markdown(field("A3 대비 Dice", mono(a3_text)), unsafe_allow_html=True)

            a3_overlay = st.session_state.get(a3_key)
            if a3_overlay is not None:
                with st.expander("전통 A3(Otsu) vs AI 분할 나란히 비교"):
                    if not result.get("a3_failed"):
                        st.caption(f"마스크 일치도 · Dice {result.get('dice_vs_a3', 0.0):.3f} · IoU {result.get('iou_vs_a3', 0.0):.3f}")
                    b1, b2 = st.columns(2, gap="small")
                    b1.caption(f"전통 A3 Otsu · 면적 {result.get('a3_area_ratio', 0.0):.1%}"
                               + (" (실패 판정)" if result.get("a3_failed") else ""))
                    b1.image(a3_overlay, width="stretch")
                    b2.caption(f"AI U-Net (thr {result.get('threshold', 0.5):.2f}) · 면적 {result.get('area_ratio', 0.0):.1%}")
                    b2.image(result["overlay"], width="stretch")

        st.caption(
            f"사전학습 AI 모델({info['model_id']}, {info['license']})의 교육용 분할 참고 결과이며, "
            "실제 진단이나 임상 판정 근거가 아닙니다."
        )


main()
