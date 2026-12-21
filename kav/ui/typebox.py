"""A small always-on-top box for typing commands to Kav instead of speaking them.

Shown/hidden from the tray menu ("Type a command") or the type hotkey (default Ctrl+Alt+T).
Enter sends, Shift+Enter starts a new line, Esc hides, ↑/↓ walk through what you typed before. It grows with the text, and
there's no length limit: a whole document can be pasted. Right-click opens Kav's menu (with text selected: cut /
copy / paste as usual). Drag it by its edge; it stays where you put it, also after a restart.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSettings, Qt, Signal
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QWidget

MAX_LINES = 8                      # taller than this it scrolls

STYLE = """
QWidget#typebox { background: rgba(10, 14, 24, 235); border: 1px solid rgba(35, 213, 255, 0.45);
                  border-radius: 14px; }
QPlainTextEdit { background: transparent; border: 0; color: #e6edf7; font-size: 15px; padding: 2px 0; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #24314f; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QPushButton { background: #1a2338; color: #e6edf7; border: 0; border-radius: 9px; padding: 6px 12px; font-size: 13px; }
QPushButton:hover { background: #24314f; }
QPushButton#hide { background: transparent; color: #8794ad; padding: 6px 6px; }
"""


class _Edit(QPlainTextEdit):
    """Like a one-line field, but it takes any amount of text and grows. Enter = submitted."""
    submitted = Signal()
    escaped = Signal()
    walked = Signal(int)                   # up / down past the first / last line: earlier or later commands

    def __init__(self, placeholder: str):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(4)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str):
        self.setPlainText(text)
        self.moveCursor(QTextCursor.End)

    def hasSelectedText(self) -> bool:
        return self.textCursor().hasSelection()

    def wanted_height(self) -> int:
        doc = self.document()
        lines = max(1, int(doc.size().height()))                              # wrapped lines count too
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if lines > MAX_LINES else Qt.ScrollBarAlwaysOff)
        line = float(self.fontMetrics().lineSpacing())
        text, block = 0.0, doc.begin()
        while block.isValid() and text < MAX_LINES * line:                    # as drawn: some letters make a line taller
            text += doc.documentLayout().blockBoundingRect(block).height()
            block = block.next()
        return int(min(max(text, line), MAX_LINES * line) + 2 * doc.documentMargin()) + 8

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier):
            self.submitted.emit()
        elif k == Qt.Key_Escape:
            self.escaped.emit()
        elif k in (Qt.Key_Up, Qt.Key_Down) and not e.modifiers():
            before = self.textCursor().position()
            super().keyPressEvent(e)
            if self.textCursor().position() == before or not self.toPlainText():
                self.walked.emit(-1 if k == Qt.Key_Up else 1)
        else:
            super().keyPressEvent(e)


class TypeBox(QWidget):
    visibility_changed = Signal(bool)
    menu_requested = Signal(QPoint)        # right-click: the app opens Kav's menu there

    def __init__(self, orchestrator, placeholder: str = ""):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.orch = orchestrator
        self.setObjectName("typebox")
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(STYLE)
        self.setFixedWidth(560)
        self._history: list[str] = []
        self._hist_i = 0
        self._drag = None
        self._moved = False

        name = getattr(getattr(orchestrator, "cfg", None), "assistant_name", "Kav")
        self.edit = _Edit(placeholder or f"Type a command for {name}…  (Enter = send, Esc = hide)")
        self.edit.submitted.connect(self._send)
        self.edit.escaped.connect(self.hide)
        self.edit.walked.connect(self._walk)
        send = QPushButton("Send")
        send.clicked.connect(self._send)
        hide = QPushButton("✕", objectName="hide", toolTip="Hide (Esc)")
        hide.clicked.connect(self.hide)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 8, 6)
        lay.addWidget(self.edit, 1)
        lay.addWidget(send, 0, Qt.AlignBottom)
        lay.addWidget(hide, 0, Qt.AlignBottom)
        self.edit.ensurePolished()                       # the style sheet's font, before measuring
        self._fit()
        self.edit.document().documentLayout().documentSizeChanged.connect(lambda _s: self._grow())
        self._one_line = self.height()
        self.store = QSettings("Kav", "Kav")
        self._placed = self._restore_place()
        self.edit.setContextMenuPolicy(Qt.CustomContextMenu)
        self.edit.customContextMenuRequested.connect(self._edit_menu)

    def _fit(self):
        self.edit.setFixedHeight(self.edit.wanted_height())
        m = self.layout().contentsMargins()
        rows = [self.layout().itemAt(i).widget() for i in range(self.layout().count())]
        self.setFixedHeight(max(w.height() if w is self.edit else w.sizeHint().height() for w in rows) + m.top() + m.bottom())

    def _grow(self):
        """As tall as the text needs; the lower edge stays where it is, so it doesn't grow off the screen."""
        if self.edit.wanted_height() == self.edit.height():
            return
        bottom = self.y() + self.height()
        self._fit()
        g = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(self.x(), max(g.top(), bottom - self.height()))

    def _edit_menu(self, pos: QPoint):
        at = self.edit.mapToGlobal(pos)
        if self.edit.hasSelectedText():
            m = self.edit.createStandardContextMenu()
            m.setAttribute(Qt.WA_DeleteOnClose)
            m.popup(at)
        else:
            self.menu_requested.emit(at)

    def contextMenuEvent(self, e):
        self.menu_requested.emit(e.globalPos())

    def _restore_place(self) -> bool:
        """Back where it was dragged to, if that's still on a screen."""
        try:
            x, y = (int(n) for n in str(self.store.value("typebox_pos")).split(","))
        except ValueError:
            return False
        self.adjustSize()
        for s in QGuiApplication.screens():
            g = s.availableGeometry()
            if g.contains(x + self.width() // 2, y + self.height() // 2):
                self.move(min(max(x, g.left()), g.right() - self.width()), min(max(y, g.top()), g.bottom() - self.height()))
                return True
        return False

    # ------------------------------------------------------------ show / hide
    def open(self, near: QWidget | None = None):
        if not self._placed:
            self._place(near)
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def toggle(self, near: QWidget | None = None):
        self.hide() if self.isVisible() else self.open(near)

    def _place(self, near: QWidget | None):
        geo = (QGuiApplication.screenAt(near.pos()) if near else None) or QGuiApplication.primaryScreen()
        g = geo.availableGeometry()
        self.adjustSize()
        x = g.center().x() - self.width() // 2
        y = g.bottom() - self.height() - 16
        if near is not None and near.isVisible():
            ng = near.frameGeometry()
            x = ng.center().x() - self.width() // 2
            # under the orb window if there's room, else above it
            y = ng.bottom() + 6 if ng.bottom() + 6 + self.height() < g.bottom() else ng.top() - self.height() - 6
        self.move(max(g.left(), x), max(g.top(), y))

    def showEvent(self, e):
        super().showEvent(e)
        self.visibility_changed.emit(True)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.visibility_changed.emit(False)

    # ------------------------------------------------------------ typing
    def _send(self):
        text = self.edit.text().strip()
        if not text:
            return
        if not self._history or self._history[-1] != text:
            self._history.append(text)
        self._hist_i = len(self._history)
        self.edit.clear()
        self.orch.trigger("typed", text)

    def _walk(self, step: int):
        if self._history:
            self._hist_i = max(0, min(len(self._history), self._hist_i + step))
            self.edit.setText(self._history[self._hist_i] if self._hist_i < len(self._history) else "")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------ drag to move (grab the edge)
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            self._placed = self._moved = True

    def mouseReleaseEvent(self, e):
        self._drag = None
        if self._moved:
            self._moved = False
            self.store.setValue("typebox_pos", f"{self.x()},{self.y() + self.height() - self._one_line}")      # where the one-line box goes
