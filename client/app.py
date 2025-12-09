"""Streamlit GUI that drives the existing update backend."""

from __future__ import annotations

import json
from collections import deque
from contextlib import redirect_stdout
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, Literal, cast

import streamlit as st
from streamlit_autorefresh import st_autorefresh

import update as backend

CONFIG_PATH = backend.CONFIG_PATH
COOKIE_PATH = backend.COOKIE_PATH
DEFAULT_CONFIG: dict[str, Any] = {
    "keyword": "",
    "refresh_endpoint": "",
    "fetch_count": 5,
    "cookie_monitor_enabled": False,
    "cookie_monitor_schedule": "interval",
    "cookie_monitor_interval_minutes": 5,
    "cookie_monitor_daily_hour": 0,
    "cookie_monitor_daily_minute": 0,
}
AUTO_REFRESH_INTERVAL_MS = 1000
COOKIE_MONITOR_REFRESH_INTERVAL_MS = 5000
COOKIE_MONITOR_MAX_LOG_LINES = 200


def _normalize_hour(value: Any) -> int:
    try:
        hour = int(value)
    except (ValueError, TypeError):
        return 0
    return max(0, min(23, hour))


def _normalize_minute(value: Any) -> int:
    try:
        minute = int(value)
    except (ValueError, TypeError):
        return 0
    return max(0, min(59, minute))


def _time_from_hour_minute(hour: Any, minute: Any) -> dt_time:
    return dt_time(_normalize_hour(hour), _normalize_minute(minute))


class ThreadSafeBuffer:
    def __init__(self) -> None:
        self._buffer = []
        self._lock = Lock()

    def write(self, text: str) -> None:
        with self._lock:
            self._buffer.append(text)

    def flush(self) -> None:  # noqa: D401 - required by TextIO interface
        """No-op flush to satisfy file-like API."""

    def getvalue(self) -> str:
        with self._lock:
            return "".join(self._buffer)


class QRCodeStore:
    def __init__(self) -> None:
        self._lock = Lock()
        self._data: bytes | None = None
        self._timestamp: datetime | None = None

    def set(self, data: bytes) -> None:
        with self._lock:
            self._data = data
            self._timestamp = datetime.now()

    def snapshot(self) -> tuple[bytes | None, datetime | None]:
        with self._lock:
            return self._data, self._timestamp

    def clear(self) -> None:
        with self._lock:
            self._data = None
            self._timestamp = None


if not hasattr(backend, "_STREAMLIT_QR_STORE"):
    backend._STREAMLIT_QR_STORE = QRCodeStore()  # type: ignore[attr-defined]
QR_STORE: QRCodeStore = backend._STREAMLIT_QR_STORE  # type: ignore[attr-defined]


class StreamlitQRCodeThread(Thread):
    def __init__(self, data: bytes) -> None:
        super().__init__(daemon=True)
        self.data = data

    def run(self) -> None:  # noqa: D401 - thread entry point
        """Persist the QR image bytes so the UI can render them."""
        QR_STORE.set(self.data)


if not getattr(backend, "_STREAMLIT_QR_PATCHED", False):
    backend._STREAMLIT_QR_PATCHED = True  # type: ignore[attr-defined]
    backend.showpng = StreamlitQRCodeThread  # type: ignore[assignment]


class RefreshJobState:
    def __init__(self) -> None:
        self._status: Literal["idle", "running", "success", "error"] = "idle"
        self._error: Exception | None = None
        self._lock = Lock()
        self._done = Event()
        self._thread: Thread | None = None
        self._buffer = ThreadSafeBuffer()

    def _set_state(
        self,
        status: Literal["idle", "running", "success", "error"],
        error: Exception | None,
    ) -> None:
        with self._lock:
            self._status = status
            self._error = error

    def start(self) -> bool:
        if self.is_running:
            return False
        QR_STORE.clear()
        self._buffer = ThreadSafeBuffer()
        self._set_state("running", None)
        self._done.clear()

        def _worker() -> None:
            try:
                with redirect_stdout(self._buffer):
                    backend._CLIENT_CONFIG = None  # noqa: SLF001 - reset before run
                    backend.update()
            except Exception as exc:  # noqa: BLE001 - surface upstream failure
                self._set_state("error", exc)
            else:
                self._set_state("success", None)
            finally:
                QR_STORE.clear()
                self._done.set()

        thread = Thread(target=_worker, daemon=True)
        self._thread = thread
        thread.start()
        return True

    @property
    def is_running(self) -> bool:
        return (
            self._status == "running"
            and self._thread is not None
            and self._thread.is_alive()
        )

    @property
    def has_result(self) -> bool:
        return self._status in {"success", "error"}

    def wait(self, timeout: float) -> bool:
        return self._done.wait(timeout)

    def get_state(self) -> tuple[str, Exception | None]:
        with self._lock:
            return self._status, self._error

    def get_logs(self) -> str:
        return self._buffer.getvalue()


def _get_refresh_job() -> RefreshJobState:
    if "refresh_job" not in st.session_state:
        st.session_state["refresh_job"] = RefreshJobState()
    return st.session_state["refresh_job"]


class CookieMonitor:
    def __init__(self) -> None:
        self._lock = Lock()
        self._interval_minutes = 5
        self._mode: Literal["interval", "daily"] = "interval"
        self._daily_time: dt_time = dt_time(0, 0)
        self._enabled = False
        self._thread: Thread | None = None
        self._stop_event = Event()
        self._logs: deque[str] = deque(maxlen=COOKIE_MONITOR_MAX_LOG_LINES)
        self._last_status: Literal["unknown", "valid", "invalid", "error"] = "unknown"
        self._last_message = "尚未检测"
        self._last_checked: datetime | None = None
        self._manual_running = False

    def configure(
        self,
        enabled: bool,
        interval_minutes: int,
        mode: Literal["interval", "daily"],
        daily_time: dt_time,
    ) -> None:
        interval_minutes = max(1, interval_minutes)
        with self._lock:
            description_changed = (
                self._enabled != enabled
                or self._interval_minutes != interval_minutes
                or self._mode != mode
                or self._daily_time != daily_time
            )
            self._enabled = enabled
            self._interval_minutes = interval_minutes
            self._mode = mode
            self._daily_time = daily_time
            description = self._describe_schedule_locked()
        if not description_changed:
            return
        self._restart_worker(enabled, description)

    def _describe_schedule_locked(self) -> str:
        if self._mode == "daily":
            return f"每日 {self._daily_time.strftime('%H:%M')} 定时"
        return f"每 {self._interval_minutes} 分钟"

    def _restart_worker(self, should_enable: bool, description: str) -> None:
        self._stop_worker()
        if should_enable:
            self._append_log(f"自动检测已启用（{description}）")
            self._start_worker()
        else:
            self._append_log("自动检测已关闭")

    def _start_worker(self) -> None:
        stop_event = Event()
        self._stop_event = stop_event
        thread = Thread(target=self._worker, args=(stop_event,), daemon=True)
        self._thread = thread
        thread.start()

    def _stop_worker(self) -> None:
        if self._thread and self._thread.is_alive():
            self._stop_event.set()
            self._thread.join(timeout=1)
        self._thread = None
        self._stop_event = Event()

    def _worker(self, stop_event: Event) -> None:
        delay = 0.0
        while not stop_event.is_set():
            if delay > 0 and stop_event.wait(delay):
                break
            self._run_check("auto")
            delay = self._next_delay_seconds()

    def _next_delay_seconds(self) -> float:
        with self._lock:
            mode = self._mode
            interval = self._interval_minutes
            daily_time = self._daily_time
        if mode == "daily":
            return self._compute_daily_delay(daily_time)
        return max(1.0, interval * 60.0)

    @staticmethod
    def _compute_daily_delay(target_time: dt_time) -> float:
        now = datetime.now()
        next_run = now.replace(
            hour=target_time.hour,
            minute=target_time.minute,
            second=0,
            microsecond=0,
        )
        if next_run <= now:
            next_run += timedelta(days=1)
        return max(1.0, (next_run - now).total_seconds())

    def _run_check(self, source: Literal["auto", "manual"]) -> None:
        timestamp = datetime.now()
        try:
            valid, message = backend.check_cookie_status()
        except Exception as exc:  # noqa: BLE001 - surface precise failure
            status: Literal["valid", "invalid", "error"] = "error"
            detail = f"检测失败：{exc}"
        else:
            status = "valid" if valid else "invalid"
            detail = message

        log_prefix = "自动" if source == "auto" else "手动"
        log_line = (
            f"[{timestamp.strftime('%Y-%m-%d %H:%M:%S')}] {log_prefix}检测 -> {detail}"
        )
        with self._lock:
            self._last_status = status
            self._last_message = detail
            self._last_checked = timestamp
            self._logs.append(log_line)

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now()
        entry = f"[{timestamp.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
        with self._lock:
            self._logs.append(entry)

    def trigger_manual_check(self) -> bool:
        with self._lock:
            if self._manual_running:
                return False
            self._manual_running = True

        def _manual() -> None:
            try:
                self._run_check("manual")
            finally:
                with self._lock:
                    self._manual_running = False

        Thread(target=_manual, daemon=True).start()
        return True

    def get_status(self) -> tuple[str, str, datetime | None]:
        with self._lock:
            return self._last_status, self._last_message, self._last_checked

    def get_logs(self) -> str:
        with self._lock:
            return "\n".join(self._logs)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()

    @property
    def is_enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def interval_minutes(self) -> int:
        with self._lock:
            return self._interval_minutes

    @property
    def schedule_mode(self) -> Literal["interval", "daily"]:
        with self._lock:
            return self._mode

    @property
    def daily_time_str(self) -> str:
        with self._lock:
            return self._daily_time.strftime("%H:%M")

    @property
    def manual_running(self) -> bool:
        with self._lock:
            return self._manual_running


def _get_cookie_monitor() -> CookieMonitor:
    if "cookie_monitor" not in st.session_state:
        st.session_state["cookie_monitor"] = CookieMonitor()
    return st.session_state["cookie_monitor"]


def _render_qr_panel(placeholder) -> None:
    data, timestamp = QR_STORE.snapshot()
    if data:
        caption = "Cookies 已失效，请使用手机微信扫码登录"
        if timestamp:
            caption += f"（生成于 {timestamp.strftime('%Y-%m-%d %H:%M:%S')}）"
        placeholder.image(data, caption=caption, width=260)
    else:
        placeholder.info("若 Cookies 失效，将在此处显示登录二维码。")


def _render_finished_qr(placeholder) -> None:
    placeholder.success("登录阶段已完成，当前无需扫码。")


def _read_config() -> tuple[dict[str, Any], str | None]:
    try:
        data = backend.load_client_config()
    except (FileNotFoundError, ValueError) as exc:
        return DEFAULT_CONFIG.copy(), str(exc)
    return data, None


def _write_config(config: dict[str, Any]) -> None:
    with CONFIG_PATH.open("w", encoding="utf-8") as file:
        json.dump(config, file, ensure_ascii=False, indent=2)
    backend._CLIENT_CONFIG = None  # noqa: SLF001 - reset cached config in backend


def _format_mtime(path: Path) -> str:
    if not path.exists():
        return "未找到"
    timestamp = datetime.fromtimestamp(path.stat().st_mtime)
    return timestamp.strftime("%Y-%m-%d %H:%M:%S")


def main() -> None:
    st.set_page_config(page_title="微信公众号文章 API 刷新客户端", layout="wide")
    st.title("微信公众号文章 API 刷新客户端")
    st.caption("基于 Streamlit 的图形界面，用于配置与执行文章刷新任务。")

    config_data, config_error = _read_config()

    with st.sidebar:
        st.header("使用指引")
        st.markdown(
            "1. 在下方表单配置 keyword、接口地址与数量。\n"
            "2. 点击“保存配置”以写入 config.json。\n"
            "3. 点击“开始刷新”执行 update()，必要时完成扫码登录。"
        )
        st.divider()
        st.subheader("本地文件状态")
        st.code(f"config: {CONFIG_PATH}")
        st.write(f"最后修改时间：{_format_mtime(CONFIG_PATH)}")
        st.code(f"cookies: {COOKIE_PATH}")
        st.write(f"最后修改时间：{_format_mtime(COOKIE_PATH)}")
        st.info("命令：streamlit run client/app.py")

    st.subheader("客户端配置")
    if config_error:
        st.warning(f"配置文件异常：{config_error}")

    config_container = st.container()
    with config_container:
        schedule_widget_key = "cookie_monitor_schedule_select"
        schedule_saved_key = "cookie_monitor_schedule_saved_value"
        persisted_schedule = str(config_data.get("cookie_monitor_schedule", "interval"))
        if persisted_schedule not in {"interval", "daily"}:
            persisted_schedule = "interval"
        saved_value = st.session_state.get(schedule_saved_key)
        widget_value = st.session_state.get(schedule_widget_key)
        if saved_value not in {"interval", "daily"}:
            saved_value = persisted_schedule
            st.session_state[schedule_saved_key] = saved_value
        if widget_value not in {"interval", "daily"}:
            widget_value = saved_value
            st.session_state[schedule_widget_key] = widget_value
        if saved_value != persisted_schedule and widget_value == saved_value:
            saved_value = persisted_schedule
            st.session_state[schedule_saved_key] = saved_value
            st.session_state[schedule_widget_key] = saved_value

        keyword = st.text_input("keyword", value=config_data.get("keyword", ""))
        refresh_endpoint = st.text_input(
            "refresh_endpoint", value=config_data.get("refresh_endpoint", "")
        )
        fetch_count = st.number_input(
            "fetch_count",
            min_value=1,
            max_value=20,
            value=int(config_data.get("fetch_count", 5)),
        )
        cookie_monitor_enabled = st.toggle(
            "启用 Cookies 自动检测",
            value=bool(config_data.get("cookie_monitor_enabled", False)),
            help="开启后将按照设定的时间间隔后台检测 cookies 是否仍然有效。",
        )

        schedule_disabled = not cookie_monitor_enabled
        schedule_status_placeholder = st.empty()
        schedule_mode = st.selectbox(
            "检测模式（更改后自动保存）",
            options=("interval", "daily"),
            format_func=lambda value: "固定间隔" if value == "interval" else "每日定时",
            key=schedule_widget_key,
            help="切换检测模式会立即写入 config.json。",
            disabled=schedule_disabled,
        )

        saved_value = st.session_state.get(schedule_saved_key, persisted_schedule)
        if schedule_disabled:
            schedule_status_placeholder.info("启用自动检测后可调整检测模式。")
            schedule_mode = saved_value
            st.session_state[schedule_widget_key] = schedule_mode
        elif schedule_mode != saved_value:
            try:
                config_data["cookie_monitor_schedule"] = schedule_mode
                _write_config(config_data)
            except Exception as exc:  # noqa: BLE001 - surface precise failure
                schedule_status_placeholder.error(f"自动保存检测模式失败：{exc}")
                st.session_state[schedule_widget_key] = saved_value
                schedule_mode = saved_value
                config_data["cookie_monitor_schedule"] = saved_value
            else:
                schedule_status_placeholder.success("检测模式已自动保存")
                st.session_state[schedule_saved_key] = schedule_mode

        cookie_monitor_interval = st.number_input(
            "检测间隔（分钟）",
            min_value=1,
            max_value=720,
            value=int(config_data.get("cookie_monitor_interval_minutes", 5)),
            help="定期检测的时间间隔，仅在开启自动检测并选择固定间隔后生效。",
            disabled=(not cookie_monitor_enabled) or schedule_mode != "interval",
        )
        default_hour = _normalize_hour(config_data.get("cookie_monitor_daily_hour", 0))
        default_minute = _normalize_minute(
            config_data.get("cookie_monitor_daily_minute", 0)
        )
        daily_time_col1, daily_time_col2 = st.columns(2)
        with daily_time_col1:
            daily_hour = st.number_input(
                "每日检测小时",
                min_value=0,
                max_value=23,
                value=default_hour,
                step=1,
                help="每天触发检测的小时数 (0-23)。",
                disabled=(not cookie_monitor_enabled) or schedule_mode != "daily",
            )
        with daily_time_col2:
            daily_minute = st.number_input(
                "每日检测分钟",
                min_value=0,
                max_value=59,
                value=default_minute,
                step=1,
                help="每天触发检测的分钟数 (0-59)。",
                disabled=(not cookie_monitor_enabled) or schedule_mode != "daily",
            )

        save_clicked = st.button("保存配置", type="primary")
        if save_clicked:
            cleaned_config = {
                "keyword": keyword.strip(),
                "refresh_endpoint": refresh_endpoint.strip(),
                "fetch_count": int(fetch_count),
                "cookie_monitor_enabled": bool(cookie_monitor_enabled),
                "cookie_monitor_schedule": schedule_mode,
                "cookie_monitor_interval_minutes": int(cookie_monitor_interval),
                "cookie_monitor_daily_hour": _normalize_hour(daily_hour),
                "cookie_monitor_daily_minute": _normalize_minute(daily_minute),
            }
            if not cleaned_config["keyword"]:
                st.error("keyword 不能为空")
            elif not cleaned_config["refresh_endpoint"]:
                st.error("refresh_endpoint 不能为空")
            else:
                try:
                    _write_config(cleaned_config)
                except Exception as exc:  # noqa: BLE001 - surface precise failure
                    st.error(f"保存失败：{exc}")
                else:
                    st.success("配置已保存")

    monitor = _get_cookie_monitor()
    config_schedule = str(config_data.get("cookie_monitor_schedule", "interval"))
    schedule_mode = (
        config_schedule if config_schedule in {"interval", "daily"} else "interval"
    )
    monitor.configure(
        bool(config_data.get("cookie_monitor_enabled", False)),
        int(config_data.get("cookie_monitor_interval_minutes", 5)),
        cast(Literal["interval", "daily"], schedule_mode),
        _time_from_hour_minute(
            config_data.get("cookie_monitor_daily_hour", 0),
            config_data.get("cookie_monitor_daily_minute", 0),
        ),
    )
    if monitor.is_enabled:
        st_autorefresh(
            interval=COOKIE_MONITOR_REFRESH_INTERVAL_MS,
            key="cookie_monitor_autorefresh",
        )

    job = _get_refresh_job()

    st.subheader("执行刷新")
    trigger = st.button("开始刷新", type="primary", disabled=job.is_running)
    if trigger:
        started = job.start()
        if not started:
            st.warning("刷新任务已经在执行中，请勿重复触发。")

    status_placeholder = st.empty()
    col_logs, col_qr = st.columns([2, 1])

    if job.is_running:
        status_placeholder.info("刷新任务执行中，如提示请扫码登录并耐心等待。")
        st_autorefresh(interval=AUTO_REFRESH_INTERVAL_MS, key="refresh_job_autorefresh")
        _render_qr_panel(col_qr)
        col_logs.text_area(
            "实时日志",
            value=job.get_logs(),
            placeholder="执行中...",
            height=320,
            disabled=True,
        )
    elif job.has_result:
        status, error = job.get_state()
        _render_finished_qr(col_qr)
        if status == "success":
            status_placeholder.success("刷新成功，详见日志输出。")
        else:
            status_placeholder.error(f"刷新失败：{error}")
        col_logs.text_area(
            "执行日志",
            value=job.get_logs(),
            placeholder="无输出",
            height=320,
            disabled=True,
        )
    else:
        status_placeholder.info("尚未执行刷新任务。点击“开始刷新”启动。")
        col_logs.info("尚未执行刷新任务。点击上方按钮开始。")
        _render_qr_panel(col_qr)

    st.subheader("Cookies 状态监控")
    status, message, last_checked = monitor.get_status()
    last_checked_text = (
        last_checked.strftime("%Y-%m-%d %H:%M:%S") if last_checked else "尚未检测"
    )
    if status == "valid":
        st.success(f"Cookies 正常：{message}")
    elif status == "invalid":
        st.error(f"Cookies 已失效：{message}")
    elif status == "error":
        st.warning(f"Cookies 检测失败：{message}")
    else:
        st.info("尚未进行检测，可点击“立即检测”或在配置中开启自动检测。")
    caption_parts = [f"上次检测：{last_checked_text}"]
    if monitor.is_enabled:
        if monitor.schedule_mode == "daily":
            caption_parts.append(f"每日 {monitor.daily_time_str} 自动检测")
        else:
            caption_parts.append(f"每 {monitor.interval_minutes} 分钟自动检测")
    else:
        caption_parts.append("自动检测已关闭")
    st.caption(" | ".join(caption_parts))

    action_cols = st.columns(2)
    if action_cols[0].button("立即检测", disabled=monitor.manual_running):
        if not monitor.trigger_manual_check():
            action_cols[0].warning("上一轮检测仍在执行，请稍候")
    if action_cols[1].button("清空日志"):
        monitor.clear_logs()

    logs = monitor.get_logs() or "暂无检测记录。"
    st.text_area(
        "检测日志",
        value=logs,
        height=220,
        disabled=True,
    )


if __name__ == "__main__":
    main()
