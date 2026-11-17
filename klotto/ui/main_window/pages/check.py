from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from klotto.ui.dialogs import WinningCheckDialog
from klotto.ui.scanner import QRCodeScannerDialog

if TYPE_CHECKING:
    from klotto.ui.main_window.window import LottoApp


class CheckPage(QWidget):
    def __init__(self, app_window: LottoApp):
        super().__init__(app_window)
        self.app_window = app_window
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.source_list = QListWidget()
        self.source_list.currentRowChanged.connect(self.refresh_items)
        self.source_list.addItems(["즐겨찾기", "만든 기록", "구매 목록"])
        controls.addWidget(self.source_list, 1)
        self.item_list = QListWidget()
        controls.addWidget(self.item_list, 2)
        layout.addLayout(controls)
        button_row = QHBoxLayout()
        self.check_btn = QPushButton("당첨 확인하기")
        self.check_btn.clicked.connect(self.run_check)
        button_row.addWidget(self.check_btn)
        self.qr_scan_btn = QPushButton("QR로 확인하기")
        self.qr_scan_btn.clicked.connect(self.open_qr_scanner)
        button_row.addWidget(self.qr_scan_btn)
        button_row.addStretch()
        layout.addLayout(button_row)
        self.results_table = QTableWidget(0, 5)
        self.results_table.setHorizontalHeaderLabels(
            ["내용", "회차", "맞은 개수", "결과", "당첨 번호"]
        )
        layout.addWidget(self.results_table, 1)
        self.source_list.setCurrentRow(0)

    def refresh_sources(self):
        self.refresh_items(self.source_list.currentRow())

    def refresh_items(self, _row: int):
        self.item_list.clear()
        source = self.source_list.currentRow()
        if source == 0:
            for favorite in self.app_window.store.state["favorites"]:
                self.item_list.addItem(
                    ", ".join(str(value) for value in favorite["numbers"])
                )
        elif source == 1:
            for history in self.app_window.store.state["history"]:
                self.item_list.addItem(
                    ", ".join(str(value) for value in history["numbers"])
                )
        else:
            for ticket in self.app_window.store.state["ticketBook"]:
                label = f"{ticket['targetDrawNo']}회차 | {', '.join(str(value) for value in ticket['numbers'])}"
                self.item_list.addItem(label)

    def run_check(self):
        row = self.item_list.currentRow()
        if row < 0:
            return
        source = self.source_list.currentRow()
        if source == 0:
            numbers = self.app_window.store.state["favorites"][row]["numbers"]
            results = self.app_window.check_numbers_against_history(numbers)
        elif source == 1:
            numbers = self.app_window.store.state["history"][row]["numbers"]
            results = self.app_window.check_numbers_against_history(numbers)
        else:
            ticket = self.app_window.store.state["ticketBook"][row]
            results = self.app_window.check_ticket(ticket)
        self.results_table.setRowCount(0)
        for item in results:
            next_row = self.results_table.rowCount()
            self.results_table.insertRow(next_row)
            self.results_table.setItem(
                next_row, 0, QTableWidgetItem(str(item.get("label")))
            )
            self.results_table.setItem(
                next_row, 1, QTableWidgetItem(str(item.get("drawNo")))
            )
            self.results_table.setItem(
                next_row, 2, QTableWidgetItem(str(item.get("matches")))
            )
            self.results_table.setItem(
                next_row, 3, QTableWidgetItem(str(item.get("rank")))
            )
            self.results_table.setItem(
                next_row, 4, QTableWidgetItem(str(item.get("note") or ""))
            )

    def open_qr_scanner(self):
        scanner = QRCodeScannerDialog(self)
        if scanner.exec() != QDialog.DialogCode.Accepted:
            return
        payload = scanner.scanned_data
        if not payload:
            QMessageBox.warning(self, "QR 확인", "읽어온 QR 정보가 없습니다.")
            return
        dialog = WinningCheckDialog(
            self.app_window.favorites_manager,
            self.app_window.history_manager,
            self.app_window.stats_manager,
            self,
            qr_payload=payload,
        )
        dialog.exec()
