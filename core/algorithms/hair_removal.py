"""A2 털 제거: black-hat 검출과 Telea 복원."""

import cv2


def apply(rgb, kernel: int = 17, threshold: int = 10, inpaint_radius: int = 5):
    """털을 복원한 RGB 영상과 불리언 마스크를 반환한다."""
    if type(kernel) is not int or not 9 <= kernel <= 25:
        raise ValueError("털 검출 커널은 9~25의 정수여야 합니다.")
    if type(threshold) is not int or not 10 <= threshold <= 30:
        raise ValueError("털 검출 임계값은 10~30의 정수여야 합니다.")
    if type(inpaint_radius) is not int or not 3 <= inpaint_radius <= 7:
        raise ValueError("복원 반경은 3~7의 정수여야 합니다.")

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    element = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel, kernel))
    black_hat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, element)
    _, mask = cv2.threshold(black_hat, threshold, 255, cv2.THRESH_BINARY)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    result = cv2.inpaint(bgr, mask, inpaint_radius, cv2.INPAINT_TELEA)
    return cv2.cvtColor(result, cv2.COLOR_BGR2RGB), mask != 0
