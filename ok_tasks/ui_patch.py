"""运行时 UI 补丁：将配置项长文本说明改为标题右侧悬停气泡提示。"""

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import QWidget, QSizePolicy, QHBoxLayout, QVBoxLayout, QLabel
from qfluentwidgets import FluentIcon, TransparentToolButton, ToolTipFilter, ToolTipPosition


def _wrap_tooltip_text(text: str, max_units: int = 52) -> str:
    """按显示宽度（中文占2，英文/符号占1）折行，避免长说明气泡过宽。"""
    lines = []
    for paragraph in str(text).splitlines():
        if not paragraph:
            lines.append("")
            continue
        current = []
        width = 0
        for ch in paragraph:
            ch_width = 2 if ord(ch) > 127 else 1
            if current and width + ch_width > max_units:
                lines.append("".join(current))
                current = [ch]
                width = ch_width
            else:
                current.append(ch)
                width += ch_width
        if current:
            lines.append("".join(current))
    return "\n".join(lines)


def apply_label_tooltip_patch() -> bool:
    """对 ok.gui.tasks.LabelAndWidget.LabelAndWidget.__init__ 打幂等运行时补丁。"""
    try:
        from ok.gui.common.design_system import configure_row
        from ok.gui.tasks.LabelAndWidget import LabelAndWidget
    except Exception:
        return False

    if getattr(LabelAndWidget.__init__, "_ok_kes_tooltip_patched", False):
        return True

    def _patched_init(self, title: str, content=None):
        QWidget.__init__(self)
        from ok import og

        self.layout = QHBoxLayout(self)
        configure_row(self, self.layout)
        self.title_layout = QVBoxLayout()
        self.title_layout.setContentsMargins(0, 0, 0, 0)
        self.title_layout.setSpacing(2)
        self.layout.addLayout(self.title_layout)
        self.layout.addStretch(1)

        self.title_row_layout = QHBoxLayout()
        self.title_row_layout.setContentsMargins(0, 0, 0, 0)
        self.title_row_layout.setSpacing(4)
        self.title_layout.addLayout(self.title_row_layout)

        translated_title = og.app.tr(title)
        if "{app_name}" in translated_title:
            translated_title = translated_title.format(
                app_name=(og.config or {}).get("gui_title", "")
            )
        self.title = QLabel(translated_title)
        self.title.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum)
        self.title.setObjectName("titleLabel")
        self.title_row_layout.addWidget(self.title)

        if content:
            translated_content = og.app.tr(content)
            if translated_content:
                self.info_button = TransparentToolButton(FluentIcon.INFO, self)
                self.info_button.setObjectName("infoTooltipButton")
                self.info_button.setFixedSize(20, 20)
                self.info_button.setIconSize(QSize(13, 13))
                self.info_button.setFocusPolicy(Qt.NoFocus)
                self.info_button.setCursor(Qt.PointingHandCursor)
                self.info_button.setToolTip(_wrap_tooltip_text(translated_content))
                self.info_button.setToolTipDuration(-1)
                self.info_button.installEventFilter(
                    ToolTipFilter(self.info_button, showDelay=150, position=ToolTipPosition.TOP)
                )
                self.title_row_layout.addWidget(self.info_button)

        self.title_row_layout.addStretch(1)
        self.title_layout.setAlignment(Qt.AlignVCenter)

    _patched_init._ok_kes_tooltip_patched = True
    LabelAndWidget.__init__ = _patched_init
    return True
