"""P9 AI 병변 분할 (사전학습 U-Net ONNX 모델 추론 · 확률 히트맵 · A3 차이 맵 · ABCD 지표).

- 기본 영상처리(P5, A1~A3)와 구분된 사전학습 AI 분할 task 화면이다.
- P5에서 수행한 전처리 결과(A1 색 보정 · A2 털 제거)를 넘겨받아 AI 분할 입력으로 사용할 수 있다.
- 배정된 검토자(검토 중)가 실행하고, 권한 있는 사용자는 저장된 결과를 다시 조회할 수 있다.
"""
import streamlit as st

from core import ai_segmentation as ai_core
from services import ai_segmentation as ai_svc
from services import images, permissions, processing, reports, review
from services.errors import AppError
from ui.case_nav import case_bar, current_case
from ui.common import field, mono, require_actor, show_error


def _apply_handoff(case_id: str, valid_image_ids: list[str]) -> str | None:
    """P5 뷰어·처리에서 넘겨준 전처리 결과 정보를 한 번 소비해 초기 선택에 반영한다."""
    handoff = st.session_state.get("ai.handoff")
    if not isinstance(handoff, dict) or handoff.get("case_id") != case_id:
        return None
    st.session_state.pop("ai.handoff", None)
    target_img = handoff.get("image_id")
    source_run_id = handoff.get("source_run_id")
    if target_img in valid_image_ids:
        st.session_state[f"ai.image.{case_id}"] = target_img
        if source_run_id:
            st.session_state[f"ai.{target_img}.source"] = source_run_id
        return source_run_id
    return None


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
        handoff_run_id = _apply_handoff(case_id, list(labels))

        view, panel = st.columns([2, 1], gap="medium")
        with panel:
            image_id = st.selectbox(
                "분석 영상", list(labels),
                format_func=lambda i: labels[i] if labels[i] not in repeated else f"{labels[i]} · {i}",
                key=f"ai.image.{case_id}",
            )
        original = images.load_preview(actor, image_id)
        proc_runs = [
            item for item in processing.list_runs(actor, image_id)
            if item.get("state") == "committed" and item.get("algorithm") in ai_svc.PREPROCESS_ALGORITHMS
        ]
        history = ai_svc.list_runs(actor, image_id)
    except AppError as exc:
        show_error(exc)
        return

    info = ai_svc.model_info()
    prefix = f"ai.{image_id}"
    last_key = f"{prefix}.last"
    can_run = permissions._deny_reason(actor, "process.run", case) is None

    source_options: dict[str, str] = {"": "원본 영상"}
    for run_item in proc_runs:
        rid = run_item["_id"]
        source_options[rid] = f"{run_item['algorithm']} 전처리 · {rid[:8]}"

    source_key = f"{prefix}.source"
    if st.session_state.get(source_key) not in source_options:
        st.session_state[source_key] = ""

    with panel:
        if handoff_run_id and handoff_run_id in source_options:
            st.info(f"뷰어·처리에서 넘긴 `{source_options[handoff_run_id]}`를 입력으로 연결했습니다.")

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

        selected_source = st.selectbox(
            "AI 입력 영상",
            list(source_options),
            format_func=source_options.get,
            key=source_key,
            help="P5 뷰어·처리에서 A1(색 보정)·A2(털 제거)를 실행하면 전처리 결과를 AI 입력으로 고를 수 있습니다.",
        )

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
                        out = ai_svc.run(
                            actor, image_id,
                            threshold=threshold,
                            source_run_id=selected_source or None,
                        )
                    st.session_state[last_key] = out["run_id"]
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
                    f"{by_id[rid].get('source_label', '원본')} · thr {by_id[rid].get('threshold', 0.5):.2f} · "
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

    # 왼쪽 입력 영상: 현재 선택된 전처리 결과가 있으면 그 영상을 보여준다.
    input_rgb = original
    input_caption = "입력 · 원본 영상"
    active_source_id = selected_source or (result.get("source_run_id") if result else None)
    if active_source_id:
        try:
            prior = processing.get_result(actor, image_id, active_source_id)
            input_rgb = prior.result
            input_caption = f"입력 · {source_options.get(active_source_id, f'전처리 ({active_source_id[:8]})')}"
        except AppError:
            pass

    with view:
        view_modes = ["윤곽선 오버레이"]
        if result is not None and result.get("heatmap") is not None:
            view_modes.append("AI 확률 히트맵")
        if result is not None and result.get("diff_map") is not None:
            view_modes.append("A3 차이 맵")

        mode = view_modes[0]
        if len(view_modes) > 1:
            mode = st.radio(
                "결과 시각화", view_modes, horizontal=True,
                key=f"{prefix}.view_mode", label_visibility="collapsed",
            )

        c1, c2 = st.columns(2, gap="small")
        c1.caption(input_caption)
        c1.image(input_rgb, width="stretch")

        if result is not None:
            src_tag = result.get("source_label") or "원본 영상"
            if mode == "AI 확률 히트맵" and result.get("heatmap") is not None:
                c2.caption(f"AI 확률 히트맵 ({src_tag} · 빨강=고확신)")
                c2.image(result["heatmap"], width="stretch")
            elif mode == "A3 차이 맵" and result.get("diff_map") is not None:
                c2.caption("AI vs 전통 A3 차이 · 초록=일치 · 파랑=AI 추가 · 빨강=A3만")
                c2.image(result["diff_map"], width="stretch")
            else:
                c2.caption(f"AI 병변 분할 ({src_tag} · thr {result.get('threshold', 0.5):.2f})")
                c2.image(result["overlay"], width="stretch")
        else:
            c2.caption("AI 병변 분할 (U-Net · ResNet50)")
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

            abcd = result.get("abcd")
            if isinstance(abcd, dict):
                st.caption("AI 마스크 기반 ABCD 정량 지표 (교육 참고용)")
                a1, a2, a3, a4 = st.columns(4)
                a1.markdown(field("A 비대칭도", mono(f"{abcd.get('asymmetry', 0.0):.3f}")), unsafe_allow_html=True)
                a2.markdown(field("B 경계 불규칙도", mono(f"{abcd.get('border_irregularity', 0.0):.3f}")), unsafe_allow_html=True)
                a3.markdown(field("C 색 다양도", mono(f"{abcd.get('color_variety', 0.0):.3f}")), unsafe_allow_html=True)
                a4.markdown(field("D 면적 비율", mono(f"{abcd.get('area_ratio', 0.0):.1%}")), unsafe_allow_html=True)

            if result.get("heatmap") is not None or result.get("diff_map") is not None:
                with st.expander("히트맵 · AI 분할 · A3 차이 3단 비교"):
                    diff_stats = result.get("diff_stats") or {}
                    if not result.get("a3_failed"):
                        st.caption(
                            f"Dice {result.get('dice_vs_a3', 0.0):.3f} · IoU {result.get('iou_vs_a3', 0.0):.3f} · "
                            f"일치 {diff_stats.get('both_ratio', 0.0):.1%} · "
                            f"AI 추가 {diff_stats.get('ai_only_ratio', 0.0):.1%} · "
                            f"A3만 {diff_stats.get('a3_only_ratio', 0.0):.1%}"
                        )
                    t1, t2, t3 = st.columns(3, gap="small")
                    t1.caption("AI 확률 히트맵")
                    if result.get("heatmap") is not None:
                        t1.image(result["heatmap"], width="stretch")
                    t2.caption(f"AI 분할 (면적 {result.get('area_ratio', 0.0):.1%})")
                    t2.image(result["overlay"], width="stretch")
                    t3.caption(f"A3 차이 맵 (A3 {result.get('a3_area_ratio', 0.0):.1%})")
                    if result.get("diff_map") is not None:
                        t3.image(result["diff_map"], width="stretch")

        st.caption(
            f"사전학습 AI 모델({info['model_id']}, {info['license']})의 교육용 분할 참고 결과이며, "
            "실제 진단이나 임상 판정 근거가 아닙니다."
        )


main()
