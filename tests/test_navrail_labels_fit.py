"""The rail is 56px wide, so its labels have to actually fit in 56px.

8.6 shipped the five former tab titles verbatim onto a 56px rail and Qt
elided every one of them: "Session Setup" rendered as "Ses...tup", "Analysis
Results" as "Anal...ults", "Session Browser" as "Ses...ser". A middle-elided
label is worse than no label -- it costs a row of pixels and reads as noise.

No existing test caught it because nothing measured a rendered string against
the width it has to fit into.
"""
import pytest
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

from gui.ui_manager import UIManager
from shared.fonts import load_bundled_fonts
from shared.icons import icon
from shared.navrail import RAIL_WIDTH, NavRail


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# QToolButton keeps a few px of padding either side of the label.
TEXT_BUDGET = RAIL_WIDTH - 8

# Measured in Inter, which the app ships (shared/fonts.py) and the rail is drawn
# in, so every machine measures the same thing. The headroom is for the hinting
# difference between Linux and the Windows build.
HEADROOM = 0.05


@pytest.fixture
def metrics(qapp):
    rail = NavRail()
    font = rail.button(rail.add_item(icon("clipboard-list"), "x")).font()
    font.setFamily(load_bundled_fonts())
    return QFontMetrics(font)


@pytest.mark.parametrize("label", [*UIManager._RAIL_LABELS, "Server"])
def test_every_rail_label_fits_without_eliding(metrics, label):
    width = metrics.horizontalAdvance(label)
    assert width <= TEXT_BUDGET * (1 - HEADROOM), (
        f"{label!r} is {width}px; the 56px rail gives it "
        f"{TEXT_BUDGET}px and Qt will elide it to a '...' form"
    )


def test_the_rail_has_one_label_per_destination():
    assert len(UIManager._RAIL_LABELS) == len(UIManager._TAB_LABELS)
