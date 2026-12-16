"""Tooltips paint their own raised panel in both themes.

Windows draws QTipLabel with its native style, which paints the panel white
whatever the palette says. _NativeTipPanel stands in for that native style
so the test runs the same way offscreen.
"""
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QProxyStyle, QPushButton, QStyle, QStyleFactory, QToolTip

from shared.theme import apply_theme, build_stylesheet, contrast_ratio, get_theme


class _NativeTipPanel(QProxyStyle):
    """Paints the tooltip panel white, as the Windows native style does."""

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PrimitiveElement.PE_PanelTipLabel:
            painter.fillRect(option.rect, QColor("#FFFFFF"))
        else:
            super().drawPrimitive(element, option, painter, widget)


@pytest.fixture(autouse=True)
def native_tip_style(qapp):
    saved_style = qapp.style().objectName()
    saved_sheet = qapp.styleSheet()
    saved_palette = qapp.palette()
    qapp.setStyle(_NativeTipPanel(QStyleFactory.create("fusion")))
    yield
    qapp.setStyle(QStyleFactory.create(saved_style))
    qapp.setStyleSheet(saved_sheet)
    qapp.setPalette(saved_palette)


def _tip_background(qapp, theme_name):
    apply_theme(qapp, theme_name)
    button = QPushButton("host")
    button.show()
    QToolTip.showText(QPoint(10, 10), "Tooltip text sample", button)
    qapp.processEvents()
    tip = [
        w for w in qapp.topLevelWidgets() if w.metaObject().className() == "QTipLabel"
    ][-1]
    image = QImage(tip.size(), QImage.Format.Format_ARGB32)
    tip.render(image)
    color = image.pixelColor(4, tip.height() // 2).name().upper()
    QToolTip.hideText()
    button.close()
    return color


@pytest.mark.parametrize("name", ["light", "dark"])
def test_tooltip_panel_is_the_raised_surface(qapp, name):
    theme = get_theme(name)
    bg = _tip_background(qapp, name)
    assert bg == theme.surface_raised.upper()
    assert contrast_ratio(theme.text, bg) >= 7.0


def test_tooltip_follows_a_theme_switch(qapp):
    _tip_background(qapp, "dark")
    assert _tip_background(qapp, "light") == get_theme("light").surface_raised.upper()


@pytest.mark.parametrize("name", ["light", "dark"])
def test_sheet_has_a_tooltip_rule_after_the_label_rule(qapp, name):
    sheet = build_stylesheet(get_theme(name))
    assert sheet.index("QToolTip {") > sheet.index("QLabel {")
