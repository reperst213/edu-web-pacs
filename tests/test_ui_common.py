"""ui.common 공통 테마 부품 테스트: status_chip, mono, show_banner (디자인 캔버스 공통 테마)."""
import pytest
from streamlit.testing.v1 import AppTest

from services.types import STATUS_LABELS, Status
from ui import common

COLORS = {"RECEIVED": "#A3ADBB", "ASSIGNED": "#7FB0FF", "IN_REVIEW": "#F2C14E",
          "NEEDS_REWORK": "#F0905A", "DONE": "#5CCB9A"}


@pytest.mark.parametrize("value", list(COLORS))
def test_status_chip_color_and_korean_label(value):
    chip = common.status_chip(value)
    assert f"background:{COLORS[value]}" in chip
    assert chip.endswith(f"{STATUS_LABELS[Status(value)]}</span>")


def test_status_chip_accepts_enum_and_all_statuses_have_colors():
    assert common.status_chip(Status.DONE) == common.status_chip("DONE")
    assert set(common.STATUS_COLORS) == set(Status)


def test_status_chip_unknown_is_gray_and_escaped():
    chip = common.status_chip("<b>X</b>")
    assert f"background:{common.UNKNOWN_COLOR}" in chip
    assert "&lt;b&gt;X&lt;/b&gt;" in chip and "<b>" not in chip


@pytest.mark.parametrize("value,shown", [("MC-0001", "MC-0001"), (3, "3"), (0.25, "0.25"),
                                         ('<script>"x"</script>', "&lt;script&gt;&quot;x&quot;&lt;/script&gt;")])
def test_mono_wraps_in_plex_mono_and_escapes(value, shown):
    out = common.mono(value)
    assert out.startswith('<span class="dp-mono"') and "IBM Plex Mono" in out
    assert out.endswith(f">{shown}</span>")


def test_show_banner_dark_strip_and_fonts_once():
    def page():
        from ui.common import show_banner
        show_banner()

    at = AppTest.from_function(page).run()
    assert not at.exception
    html_blocks = [m.value for m in at.markdown]
    assert len(html_blocks) == 1  # 글꼴 CSS와 띠를 한 번에
    block = html_blocks[0]
    assert block.count("fonts.googleapis.com") == 1
    assert "Noto+Sans+KR" in block and "IBM+Plex+Mono" in block
    assert "background:#0B0D11" in block and "color:#C9A45C" in block
    assert common.BANNER in block
