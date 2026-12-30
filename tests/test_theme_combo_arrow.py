"""A drop-down list looks like one: the theme draws its arrow.

Styling QComboBox::drop-down takes away Qt's own arrow, so without one of ours
a list looks like a text box.
"""

import pytest
from PySide6.QtWidgets import QComboBox

from shared.theme import DARK_THEME, LIGHT_THEME, build_stylesheet


@pytest.mark.parametrize("theme", [LIGHT_THEME, DARK_THEME])
@pytest.mark.parametrize("enabled", [True, False])
def test_an_empty_drop_down_still_shows_an_arrow(qtbot, theme, enabled):
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.setStyleSheet(build_stylesheet(theme))
    combo.setEnabled(enabled)
    combo.resize(160, 32)
    image = combo.grab().toImage()
    # Inside the border, at the right end, where only the arrow can be.
    colours = {
        image.pixelColor(x, y).rgb()
        for x in range(image.width() - 24, image.width() - 4)
        for y in range(6, image.height() - 6)
    }
    assert len(colours) > 1
