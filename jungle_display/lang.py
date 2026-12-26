"""Vietnamese and English. Display text in the code is Vietnamese; `t()` turns it into
English when the user selects that. Log and command line messages are always in English."""

from __future__ import annotations

from . import settings

LANGUAGES = {"vi": "Tiếng Việt", "en": "English"}

ENGLISH = {
    # panel
    "Tổng quan": "Overview", "Máy tính": "Computer",
    "Ổ ĐĨA": "DISK", "MẠNG": "NETWORK", "CPU TỪNG NHÂN": "CPU CORES", "HẠN MỨC": "LIMITS",
    "5 GIỜ": "5H", "TUẦN": "WEEK",
    "còn {}": "{} left", "Còn {} / {}": "{} free of {}", "Còn {}": "{} free",
    "{}n": "{}d",
    "{} phiên  ·  {} đang chạy  ·  {} chờ bạn": "{} sessions  ·  {} running  ·  {} waiting",
    "chờ bạn": "waiting", "đang chạy": "running", "rảnh": "idle", "rảnh {}": "idle {}",
    "Không có phiên nào đang mở": "No open sessions",
    "Chưa có số liệu": "No data yet", "Chưa có số liệu hạn mức": "No limit data yet",
    "số cũ": "old data", "đăng nhập hết hạn": "sign-in expired",
    "Thứ Hai": "Monday", "Thứ Ba": "Tuesday", "Thứ Tư": "Wednesday", "Thứ Năm": "Thursday",
    "Thứ Sáu": "Friday", "Thứ Bảy": "Saturday", "Chủ Nhật": "Sunday",
    # status
    "Đang dừng": "Stopped", "Đang kết nối…": "Connecting…", "Đang hiển thị trên": "Showing on",
    "Cổng đang bị phần mềm khác dùng": "The port is in use by another app",
    "Chưa thấy màn hình, hãy kiểm tra cáp USB": "Screen not found, check the USB cable",
    "Đã dừng vì lỗi, xem data/app.log": "Stopped by an error, see data/app.log",
    # window and menu
    "Mở cửa sổ": "Open window", "Chạy": "Start", "Dừng": "Stop", "Thoát hẳn": "Quit",
    "Trang sau": "Next page", "Trang trước": "Previous page",
    "Xoay 90°": "Rotate 90°", "Lật 180°": "Flip 180°", "Hướng: {}": "Layout: {}",
    "Ngang": "Landscape", "Dọc": "Portrait",
    "Ngang, lật ngược": "Landscape, flipped", "Dọc, lật ngược": "Portrait, flipped",
    "Độ sáng": "Brightness", "Tự chuyển trang": "Change page every",
    "Tắt": "Off",
    "Tự mở trang Claude khi có phiên chờ": "Open the Claude page when a session is waiting",
    "Tự chạy cùng Windows": "Start with Windows", "Tự chạy khi đăng nhập": "Start at login",
    "Đổi trang: Ctrl + Alt + PgDn / PgUp.  Đóng cửa sổ thì app vẫn chạy.":
        "Change page: Ctrl + Alt + PgDn / PgUp.  Closing this window keeps the app running.",
    "Đổi trang: Control + Option + PgDn / PgUp.  Đóng cửa sổ thì app vẫn chạy.":
        "Change page: Control + Option + PgDn / PgUp.  Closing this window keeps the app running.",
    "Phím tắt đổi trang đang bị phần mềm khác dùng.": "The page shortcut is in use by another app.",
    "Windows không cho đổi cài đặt tự chạy.": "Windows did not allow this startup change.",
    "macOS không cho đổi cài đặt tự chạy.": "macOS did not allow this startup change.",
    "App đang chạy ở chế độ không có cửa sổ.\nBấm stop.cmd rồi mở lại.":
        "The app is running without a window.\nRun stop.cmd, then open it again.",
    "App đang chạy ở chế độ không có cửa sổ.\nChạy lệnh stop rồi mở lại.":
        "The app is running without a window.\nUse the stop command, then open it again.",
}

_english = False


def load() -> str:
    """Reload the selected language. The loop calls this every frame, so `t()` need not read the file."""
    global _english
    code = settings.get_language()
    _english = code == "en"
    return code


def is_english() -> bool:
    return _english


def t(text: str) -> str:
    return ENGLISH.get(text, text) if _english else text
