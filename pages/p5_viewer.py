"""P5 뷰어·처리 (FR-04~07, 계획서 7·9장). 담당: 팀원 3 · 12/5."""

import numpy as np
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from ui.common import require_actor

actor = require_actor()
st.title("뷰어 · 처리")

# 확대하거나 이동했을 때 좌우 위치가 같은지 확인할 테스트 이미지.
sample = np.full((200, 300, 3), [230, 195, 170], dtype=np.uint8)
sample[30:70, 40:90] = [170, 55, 55]
sample[120:170, 200:260] = [55, 80, 170]

figure = make_subplots(rows=1, cols=2, subplot_titles=("원본", "결과"))
figure.add_trace(go.Image(z=sample), row=1, col=1)
figure.add_trace(go.Image(z=sample), row=1, col=2)

# 오른쪽의 가로·세로 범위를 왼쪽에 연결한다.
figure.update_xaxes(visible=False)
figure.update_yaxes(visible=False, autorange="reversed", scaleanchor=False)
figure.update_xaxes(matches="x", row=1, col=2)
figure.update_yaxes(matches="y", row=1, col=2)

figure.update_layout(height=420, margin=dict(l=10, r=10, t=40, b=10))
st.plotly_chart(
    figure,
    use_container_width=True,
    config={"displayModeBar": True},
)
