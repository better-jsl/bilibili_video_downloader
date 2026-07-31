from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Callable

import qrcode
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPointF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .core import (
    BilibiliClient,
    BiliFetchError,
    StreamInfo,
    VideoDownloader,
    VideoInfo,
    format_bytes,
    format_duration,
    safe_filename,
)


APP_STYLE = """
QWidget {
    background: #0F172A;
    color: #F8FAFC;
    font-family: "Segoe UI Variable", "Microsoft YaHei UI", sans-serif;
    font-size: 14px;
}
QMainWindow, QDialog { background: #0F172A; }
QFrame#card {
    background: #151F35;
    border: 1px solid #283651;
    border-radius: 16px;
}
QFrame#resultCard {
    background: #121E33;
    border: 1px solid #365073;
    border-radius: 14px;
}
QLabel#eyebrow {
    color: #7DD3FC;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 2px;
}
QLabel#title {
    color: #FFFFFF;
    font-size: 29px;
    font-weight: 700;
}
QLabel#subtitle, QLabel#muted {
    color: #AFC0D9;
}
QLabel#sectionLabel {
    color: #DCE8F8;
    font-size: 13px;
    font-weight: 600;
}
QLabel#videoTitle {
    color: #FFFFFF;
    font-size: 17px;
    font-weight: 650;
}
QLabel#quality {
    color: #7DD3FC;
    background: #0C2E47;
    border: 1px solid #15577B;
    border-radius: 10px;
    padding: 5px 10px;
    font-weight: 700;
}
QLabel#error {
    color: #FFD5DD;
    background: #4A1928;
    border: 1px solid #8C2C49;
    border-radius: 10px;
    padding: 10px 12px;
}
QLabel#warning {
    color: #FDE9A9;
    background: #3A2D13;
    border: 1px solid #806223;
    border-radius: 10px;
    padding: 10px 12px;
}
QLabel#success {
    color: #CFFAE2;
    background: #133B31;
    border: 1px solid #26715B;
    border-radius: 10px;
    padding: 10px 12px;
}
QLineEdit {
    min-height: 46px;
    background: #0B1324;
    border: 1px solid #354665;
    border-radius: 11px;
    padding: 0 14px;
    color: #F8FAFC;
    selection-background-color: #EC4899;
}
QLineEdit:hover { border-color: #526989; }
QLineEdit:focus { border: 2px solid #38BDF8; padding: 0 13px; }
QLineEdit:disabled { color: #7C8BA3; background: #111827; }
QPushButton {
    min-height: 46px;
    border-radius: 11px;
    padding: 0 18px;
    font-weight: 650;
    border: 1px solid #405372;
    background: #1A2942;
    color: #EAF2FF;
}
QPushButton:hover { background: #233653; border-color: #5B7193; }
QPushButton:pressed { background: #142238; }
QPushButton:focus { border: 2px solid #7DD3FC; }
QPushButton:disabled { color: #718096; background: #172033; border-color: #2C394F; }
QPushButton#primary {
    color: #FFFFFF;
    background: #D92F7C;
    border: 1px solid #F05B9D;
    font-size: 15px;
}
QPushButton#primary:hover { background: #E73C88; }
QPushButton#primary:pressed { background: #BE2469; }
QPushButton#login {
    min-height: 38px;
    padding: 0 14px;
    color: #BAE6FD;
    background: #10283E;
    border-color: #285272;
}
QPushButton#cancel {
    color: #FFD1DC;
    background: #3B1D2A;
    border-color: #6F3049;
}
QProgressBar {
    min-height: 10px;
    max-height: 10px;
    border: 0;
    border-radius: 5px;
    background: #26344B;
    text-align: center;
}
QProgressBar::chunk {
    border-radius: 5px;
    background: #38BDF8;
}
"""


class TaskThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    progress_changed = Signal(int, str)

    def __init__(self, task: Callable[..., object], with_progress: bool = False) -> None:
        super().__init__()
        self.task = task
        self.with_progress = with_progress

    def run(self) -> None:
        try:
            if self.with_progress:
                result = self.task(self.progress_changed.emit)
            else:
                result = self.task()
            self.succeeded.emit(result)
        except (BiliFetchError, OSError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # Defensive boundary: never crash the desktop UI.
            self.failed.emit(f"发生了未预期的错误：{exc}")


class TrackMark(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(54, 46)
        self.setAccessibleName("BiliFetch 双轨合并标志")

    def paintEvent(self, event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#EC4899"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(5, 12), QPointF(24, 12))
        painter.drawLine(QPointF(24, 12), QPointF(47, 23))
        painter.setPen(QPen(QColor("#38BDF8"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(5, 34), QPointF(24, 34))
        painter.drawLine(QPointF(24, 34), QPointF(47, 23))
        painter.setBrush(QColor("#F8FAFC"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(47, 23), 4.5, 4.5)


class LoginDialog(QDialog):
    login_succeeded = Signal()

    def __init__(self, client: BilibiliClient, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.client = client
        self.qrcode_key = ""
        self.worker: TaskThread | None = None
        self.poll_worker: TaskThread | None = None
        self.setWindowTitle("登录哔哩哔哩")
        self.setFixedSize(420, 510)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 32, 36, 30)
        layout.setSpacing(14)

        heading = QLabel("扫码解锁账号画质")
        heading.setObjectName("videoTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        helper = QLabel("二维码来自哔哩哔哩官方登录接口\n登录凭据只保存在这台电脑上")
        helper.setObjectName("muted")
        helper.setAlignment(Qt.AlignmentFlag.AlignCenter)
        helper.setWordWrap(True)

        self.qr_label = QLabel("正在获取二维码…")
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setFixedSize(260, 260)
        self.qr_label.setStyleSheet(
            "background:#FFFFFF;color:#334155;border-radius:16px;padding:12px;"
        )
        self.qr_label.setAccessibleName("哔哩哔哩登录二维码")

        self.status_label = QLabel("正在连接 B 站…")
        self.status_label.setObjectName("muted")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.reject)

        layout.addWidget(heading)
        layout.addWidget(helper)
        layout.addSpacing(4)
        layout.addWidget(self.qr_label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.status_label)
        layout.addStretch()
        layout.addWidget(close_button)

        self.timer = QTimer(self)
        self.timer.setInterval(1800)
        self.timer.timeout.connect(self._poll)
        QTimer.singleShot(0, self._generate)

    def _generate(self) -> None:
        self.worker = TaskThread(self.client.create_login_qr)
        self.worker.succeeded.connect(self._show_qr)
        self.worker.failed.connect(self._show_error)
        self.worker.start()

    def _show_qr(self, result: object) -> None:
        self.qrcode_key, login_url = result  # type: ignore[misc]
        image = qrcode.make(login_url).convert("RGB")
        pixmap = QPixmap.fromImage(ImageQt(image))
        self.qr_label.setPixmap(
            pixmap.scaled(
                232,
                232,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.status_label.setText("请使用哔哩哔哩客户端扫码")
        self.timer.start()

    def _poll(self) -> None:
        if not self.qrcode_key or (self.poll_worker and self.poll_worker.isRunning()):
            return
        self.poll_worker = TaskThread(lambda: self.client.poll_login(self.qrcode_key))
        self.poll_worker.succeeded.connect(self._poll_result)
        self.poll_worker.failed.connect(self._show_error)
        self.poll_worker.start()

    def _poll_result(self, result: object) -> None:
        state, message = result  # type: ignore[misc]
        self.status_label.setText(message)
        if state == "success":
            self.timer.stop()
            self.login_succeeded.emit()
            QTimer.singleShot(550, self.accept)
        elif state == "expired":
            self.timer.stop()

    def _show_error(self, message: str) -> None:
        self.timer.stop()
        self.status_label.setText(message)
        self.status_label.setStyleSheet("color:#FDA4AF;")

    def reject(self) -> None:
        self.timer.stop()
        super().reject()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.client = BilibiliClient()
        self.downloader = VideoDownloader(self.client)
        self.current_video: VideoInfo | None = None
        self.current_stream: StreamInfo | None = None
        self.worker: TaskThread | None = None
        self.cancel_event = threading.Event()
        self.last_output: Path | None = None
        self.close_when_idle = False

        self.setWindowTitle("BiliFetch · B站视频下载")
        self.setMinimumSize(760, 670)
        self.resize(860, 720)
        self._build_ui()
        self._update_login_button()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(44, 32, 44, 26)
        outer.setSpacing(22)

        header = QHBoxLayout()
        mark = TrackMark()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        eyebrow = QLabel("BILIFETCH / WINDOWS 11")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("把画面和声音，一起带走")
        title.setObjectName("title")
        subtitle = QLabel("粘贴链接，下载账号可用的最高画质")
        subtitle.setObjectName("subtitle")
        title_box.addWidget(eyebrow)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        self.login_button = QPushButton()
        self.login_button.setObjectName("login")
        self.login_button.clicked.connect(self._handle_login)
        header.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        header.addSpacing(12)
        header.addLayout(title_box)
        header.addStretch()
        header.addWidget(self.login_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(header)

        card = QFrame()
        card.setObjectName("card")
        form = QVBoxLayout(card)
        form.setContentsMargins(24, 22, 24, 24)
        form.setSpacing(12)

        link_label = QLabel("视频链接")
        link_label.setObjectName("sectionLabel")
        link_row = QHBoxLayout()
        link_row.setSpacing(10)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("例如：https://www.bilibili.com/video/BV…")
        self.url_input.setAccessibleName("B站视频链接")
        self.url_input.returnPressed.connect(self._analyze)
        self.url_input.textChanged.connect(self._invalidate_analysis)
        paste_button = QPushButton("粘贴")
        paste_button.setFixedWidth(92)
        paste_button.clicked.connect(self._paste)
        link_row.addWidget(self.url_input)
        link_row.addWidget(paste_button)

        folder_label = QLabel("保存位置")
        folder_label.setObjectName("sectionLabel")
        folder_row = QHBoxLayout()
        folder_row.setSpacing(10)
        self.folder_input = QLineEdit(str(Path.home() / "Downloads"))
        self.folder_input.setAccessibleName("视频保存位置")
        browse_button = QPushButton("选择")
        browse_button.setFixedWidth(92)
        browse_button.clicked.connect(self._choose_folder)
        folder_row.addWidget(self.folder_input)
        folder_row.addWidget(browse_button)

        self.error_label = QLabel()
        self.error_label.setObjectName("error")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        self.result_card = QFrame()
        self.result_card.setObjectName("resultCard")
        result_layout = QVBoxLayout(self.result_card)
        result_layout.setContentsMargins(18, 15, 18, 16)
        result_layout.setSpacing(7)
        result_top = QHBoxLayout()
        self.video_title = QLabel()
        self.video_title.setObjectName("videoTitle")
        self.video_title.setWordWrap(True)
        self.quality_label = QLabel()
        self.quality_label.setObjectName("quality")
        result_top.addWidget(self.video_title, 1)
        result_top.addWidget(self.quality_label, 0, Qt.AlignmentFlag.AlignTop)
        self.video_meta = QLabel()
        self.video_meta.setObjectName("muted")
        self.filename_label = QLabel()
        self.filename_label.setObjectName("muted")
        self.filename_label.setWordWrap(True)
        result_layout.addLayout(result_top)
        result_layout.addWidget(self.video_meta)
        result_layout.addWidget(self.filename_label)
        self.result_card.hide()

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        self.status_label = QLabel()
        self.status_label.setObjectName("muted")
        self.status_label.hide()

        actions = QHBoxLayout()
        self.open_button = QPushButton("打开保存位置")
        self.open_button.clicked.connect(self._open_folder)
        self.open_button.hide()
        self.primary_button = QPushButton("解析链接")
        self.primary_button.setObjectName("primary")
        self.primary_button.setMinimumWidth(180)
        self.primary_button.clicked.connect(self._primary_action)
        actions.addWidget(self.open_button)
        actions.addStretch()
        actions.addWidget(self.primary_button)

        form.addWidget(link_label)
        form.addLayout(link_row)
        form.addSpacing(4)
        form.addWidget(folder_label)
        form.addLayout(folder_row)
        form.addWidget(self.error_label)
        form.addWidget(self.result_card)
        form.addWidget(self.progress_bar)
        form.addWidget(self.status_label)
        form.addSpacing(2)
        form.addLayout(actions)
        outer.addWidget(card)

        note = QLabel("仅下载你有权保存的内容。最高画质取决于账号权限与视频源。")
        note.setObjectName("muted")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(note)
        outer.addStretch()

    def _update_login_button(self) -> None:
        self.login_button.setText("已登录 · 管理" if self.client.is_logged_in else "登录以解锁高清")

    def _handle_login(self) -> None:
        if self.client.is_logged_in:
            choice = QMessageBox.question(
                self,
                "退出登录",
                "要移除保存在这台电脑上的 B 站登录凭据吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice == QMessageBox.StandardButton.Yes:
                self.client.logout()
                self._update_login_button()
                self._invalidate_analysis()
            return
        should_reanalyze = bool(
            self.current_stream and self.current_stream.login_required
        )
        dialog = LoginDialog(self.client, self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted and self.client.is_logged_in:
            self._update_login_button()
            if should_reanalyze and self.url_input.text().strip():
                self.current_video = None
                self.current_stream = None
                QTimer.singleShot(0, self._analyze)

    def _login_completed(self) -> None:
        self._update_login_button()

    def _paste(self) -> None:
        self.url_input.setText(QApplication.clipboard().text().strip())
        self.url_input.setFocus()

    def _choose_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "选择视频保存位置", self.folder_input.text()
        )
        if selected:
            self.folder_input.setText(selected)

    def _invalidate_analysis(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.current_video = None
        self.current_stream = None
        self.last_output = None
        self.result_card.hide()
        self.progress_bar.hide()
        self.status_label.hide()
        self.open_button.hide()
        self.error_label.hide()
        self.primary_button.setText("解析链接")
        self.primary_button.setObjectName("primary")
        self.primary_button.style().unpolish(self.primary_button)
        self.primary_button.style().polish(self.primary_button)

    def _primary_action(self) -> None:
        if self.worker and self.worker.isRunning():
            self.cancel_event.set()
        elif self.current_stream and self.current_stream.login_required:
            self._handle_login()
        elif self.current_video and self.current_stream:
            self._download()
        else:
            self._analyze()

    def _set_busy(self, busy: bool, status: str = "") -> None:
        self.url_input.setDisabled(busy)
        self.folder_input.setDisabled(busy)
        self.login_button.setDisabled(busy)
        self.primary_button.setDisabled(False)
        if busy:
            self.status_label.setText(status)
            self.status_label.show()

    def _analyze(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self._hide_error()
        raw_url = self.url_input.text().strip()
        if not raw_url:
            self._show_error("请先粘贴 B 站视频链接。")
            self.url_input.setFocus()
            return
        self.current_video = None
        self.current_stream = None
        self.result_card.hide()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.primary_button.setText("解析中…")
        self.primary_button.setDisabled(True)
        self._set_busy(True, "正在读取标题与可用画质…")

        def task() -> tuple[VideoInfo, StreamInfo]:
            video = self.client.get_video_info(raw_url)
            return video, self.client.get_stream_info(video)

        self.worker = TaskThread(task)
        self.worker.succeeded.connect(self._analysis_ready)
        self.worker.failed.connect(self._task_failed)
        self.worker.start()

    def _analysis_ready(self, result: object) -> None:
        self.current_video, self.current_stream = result  # type: ignore[misc]
        self._update_login_button()
        video = self.current_video
        stream = self.current_stream
        self.video_title.setText(video.title)
        self.quality_label.setText(stream.quality_label)
        parts = [video.owner, format_duration(video.duration)]
        if stream.width and stream.height:
            parts.append(f"{stream.width} × {stream.height}")
        if stream.estimated_bytes:
            parts.append(f"约 {format_bytes(stream.estimated_bytes)}")
        if video.page_count > 1:
            parts.append(f"第 {video.page_number}/{video.page_count} P")
        self.video_meta.setText("  ·  ".join(parts))
        self.filename_label.setText(f"将保存为：{safe_filename(video.title)}.mp4")
        self.result_card.show()
        self.progress_bar.hide()
        if stream.login_required:
            self._show_warning(
                f"B站未登录只下发了 {stream.quality_label} 媒体地址；"
                f"网页标注的 {stream.advertised_quality_label} 需要登录后才能获取。"
            )
            self.status_label.setText("当前结果不是网页最高档，请先扫码登录。")
            self.primary_button.setText("扫码登录后重新解析")
        else:
            self.status_label.setText("已获取账号当前可用的最高画质。")
            self.primary_button.setText("下载最高画质")
        self.status_label.show()
        self.primary_button.setDisabled(False)
        self._set_busy(False)

    def _download(self) -> None:
        if not self.current_video or not self.current_stream:
            return
        output_dir = Path(self.folder_input.text().strip()).expanduser()
        if not self.folder_input.text().strip():
            self._show_error("请选择视频保存位置。")
            self.folder_input.setFocus()
            return
        self._hide_error()
        self.cancel_event.clear()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.primary_button.setText("取消下载")
        self.primary_button.setObjectName("cancel")
        self.primary_button.style().unpolish(self.primary_button)
        self.primary_button.style().polish(self.primary_button)
        self._set_busy(True, "准备下载…")
        video = self.current_video
        stream = self.current_stream

        def task(progress: Callable[[int, str], None]) -> object:
            return self.downloader.download(
                video, stream, output_dir, progress, self.cancel_event
            )

        self.worker = TaskThread(task, with_progress=True)
        self.worker.progress_changed.connect(self._download_progress)
        self.worker.succeeded.connect(self._download_finished)
        self.worker.failed.connect(self._task_failed)
        self.worker.start()

    def _download_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(percent)
        self.status_label.setText(message)

    def _download_finished(self, result: object) -> None:
        self.last_output = result.output_path  # type: ignore[attr-defined]
        self.progress_bar.setValue(100)
        self.status_label.setText(f"下载完成 · {self.last_output.name}")
        self.status_label.setObjectName("success")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.open_button.show()
        self.primary_button.setText("重新解析")
        self.primary_button.setObjectName("primary")
        self.primary_button.style().unpolish(self.primary_button)
        self.primary_button.style().polish(self.primary_button)
        self.current_video = None
        self.current_stream = None
        self._set_busy(False)

    def _task_failed(self, message: str) -> None:
        self.progress_bar.hide()
        self._show_error(message)
        self.status_label.hide()
        self.status_label.setObjectName("muted")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.primary_button.setObjectName("primary")
        self.primary_button.setText(
            "下载最高画质" if self.current_video and self.current_stream else "重新解析"
        )
        self.primary_button.style().unpolish(self.primary_button)
        self.primary_button.style().polish(self.primary_button)
        self.primary_button.setDisabled(False)
        self._set_busy(False)

    def _show_error(self, message: str) -> None:
        self.error_label.setObjectName("error")
        self.error_label.style().unpolish(self.error_label)
        self.error_label.style().polish(self.error_label)
        self.error_label.setText(message)
        self.error_label.show()

    def _show_warning(self, message: str) -> None:
        self.error_label.setObjectName("warning")
        self.error_label.style().unpolish(self.error_label)
        self.error_label.style().polish(self.error_label)
        self.error_label.setText(message)
        self.error_label.show()

    def _hide_error(self) -> None:
        self.error_label.hide()

    def _open_folder(self) -> None:
        path = self.last_output.parent if self.last_output else Path(self.folder_input.text())
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def closeEvent(self, event: object) -> None:
        if self.worker and self.worker.isRunning():
            self.cancel_event.set()
            self.close_when_idle = True
            self.status_label.setText("正在安全停止任务…")
            self.status_label.show()
            self.worker.finished.connect(self.close)
            event.ignore()  # type: ignore[attr-defined]
            return
        super().closeEvent(event)  # type: ignore[arg-type]


def main() -> int:
    if sys.platform == "win32":
        os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication(sys.argv)
    app.setApplicationName("BiliFetch")
    app.setOrganizationName("BiliFetch")
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    font = QFont("Segoe UI Variable", 10)
    app.setFont(font)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
