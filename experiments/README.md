# experiments

알고리즘(A1~A3)과 특화 기능(V1~V4) 비교 실험. 같은 원본에 파라미터별 결과를 격자 그림으로, 지표는 CSV로 저장해 보고서에 그대로 씁니다 (계획서 7.2, 8.5).
입력 데이터는 팀 드라이브의 `subset_v1/`, `seg_eval_isic2018/`을 씁니다.

## A3 mask evaluation

Run from the repository root. Use matching ISIC 2018 Task 1 image and
`<image_id>_segmentation.png` mask directories. The default is 50 matched
IDs, sorted by ID. For an initial check, add `--count 1`.

```powershell
uv run python -m experiments.evaluate_segmentation --images PATH_TO_IMAGES --masks PATH_TO_MASKS --output experiments/output/segmentation.csv
```
