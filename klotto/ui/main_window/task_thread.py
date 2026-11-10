from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QWidget

from klotto.logging import logger


class TaskThread(QThread):
    resultReady = Signal(object)
    errorOccurred = Signal(str)

    def __init__(self, fn: Callable[[], Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            result = self.fn()
            self.resultReady.emit(result)
        except Exception as exc:  # pragma: no cover - surfaced to UI
            logger.exception('Background task failed')
            self.errorOccurred.emit(str(exc))


