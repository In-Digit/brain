# /home/mrak/projects/Python/fiona_brain/services/smoothing.py
#
# Smoothing 2.0 — интерполятор для отображения (DLSS для глаз).
# Берёт state.speedRaw / rpmRaw и плавно ведёт к state.speedValue / rpmValue
# через линейный тренд по трём последним реальным отсчётам.
#
# Работает ВСЕГДА — и в основном режиме (ESP), и в fallback (ELM).
# Потребители логики (drive_analytics) читают speedValue/rpmValue.

import time
import logging

from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

SMOOTH_INTERVAL_MS = 50.0


class Smoothing(ThreadedPlugin):
    name = "smoothing"

    def __init__(self):
        super().__init__()
        self.state = get_state()

        self._speed_raw_history = [0.0, 0.0, 0.0]
        self._speed_times = [0.0, 0.0, 0.0]
        self._speed_history_idx = 0
        self._speed_smoothed = 0.0
        self._last_speed_smooth_time = 0.0

        self._rpm_raw_history = [0.0, 0.0, 0.0]
        self._rpm_times = [0.0, 0.0, 0.0]
        self._rpm_history_idx = 0
        self._rpm_smoothed = 0.0
        self._last_rpm_smooth_time = 0.0

        self._last_seen_speed_raw = -1
        self._last_seen_rpm_raw = -1

    def run(self):
        logger.info("Smoothing запущен.")
        self._last_speed_smooth_time = time.monotonic() * 1000.0
        self._last_rpm_smooth_time = time.monotonic() * 1000.0
        while self.running:
            try:
                self._process()
            except Exception as e:
                logger.error(f"Smoothing ошибка: {e}")
            time.sleep(SMOOTH_INTERVAL_MS / 1000.0)

    def _process(self):
        with self.state.lock():
            if self.state.speedRaw != self._last_seen_speed_raw:
                self._last_seen_speed_raw = self.state.speedRaw
                self._add_speed_sample(float(self.state.speedRaw),
                                       time.monotonic() * 1000.0)
            if self.state.rpmRaw != self._last_seen_rpm_raw:
                self._last_seen_rpm_raw = self.state.rpmRaw
                self._add_rpm_sample(float(self.state.rpmRaw),
                                     time.monotonic() * 1000.0)

            self._interpolate_speed()
            self._interpolate_rpm()

    def _add_speed_sample(self, value, timestamp):
        self._speed_raw_history[self._speed_history_idx] = value
        self._speed_times[self._speed_history_idx] = timestamp
        self._speed_history_idx = (self._speed_history_idx + 1) % 3
        self._speed_smoothed = value

    def _add_rpm_sample(self, value, timestamp):
        self._rpm_raw_history[self._rpm_history_idx] = value
        self._rpm_times[self._rpm_history_idx] = timestamp
        self._rpm_history_idx = (self._rpm_history_idx + 1) % 3
        self._rpm_smoothed = value

    def _calculate_trend_step(self, history, times, idx):
        i0 = (idx + 2) % 3
        i1 = (idx + 1) % 3
        i2 = (idx + 0) % 3
        if times[i1] == 0 or times[i2] == 0:
            return 0.0
        if times[i0] != 0:
            diff1 = history[i1] - history[i0]
            diff2 = history[i2] - history[i1]
            if diff1 * diff2 < 0:
                return 0.0
            return (diff1 + diff2) / 2.0 / 5.0
        return (history[i2] - history[i1]) / 5.0

    def _interpolate_speed(self):
        now = time.monotonic() * 1000.0
        if now - self._last_speed_smooth_time < SMOOTH_INTERVAL_MS:
            return
        step = self._calculate_trend_step(
            self._speed_raw_history, self._speed_times, self._speed_history_idx
        )
        if abs(step) > 0.001:
            self._speed_smoothed += step
            last_real = self._speed_raw_history[(self._speed_history_idx + 2) % 3]
            if (step > 0 and self._speed_smoothed > last_real) or \
               (step < 0 and self._speed_smoothed < last_real):
                self._speed_smoothed = last_real
            new_speed = int(round(self._speed_smoothed))
            if new_speed != self.state.speedValue:
                self.state.speedValue = new_speed
                self.state.speedDirty = True
        self._last_speed_smooth_time = now

    def _interpolate_rpm(self):
        now = time.monotonic() * 1000.0
        if now - self._last_rpm_smooth_time < SMOOTH_INTERVAL_MS:
            return
        step = self._calculate_trend_step(
            self._rpm_raw_history, self._rpm_times, self._rpm_history_idx
        )
        if abs(step) > 0.001:
            self._rpm_smoothed += step
            last_real = self._rpm_raw_history[(self._rpm_history_idx + 2) % 3]
            if (step > 0 and self._rpm_smoothed > last_real) or \
               (step < 0 and self._rpm_smoothed < last_real):
                self._rpm_smoothed = last_real
            new_rpm = int(round(self._rpm_smoothed))
            if new_rpm != self.state.rpmValue:
                self.state.rpmValue = new_rpm
                self.state.rpmDirty = True
        self._last_rpm_smooth_time = now