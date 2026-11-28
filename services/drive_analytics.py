# /home/mrak/projects/Python/fiona_brain/services/drive_analytics.py
#
# Анализ манеры вождения и режима движения. Логика (окна 60 сек, поправка
# на 4-ю передачу, гистерезисы 30/60 сек, часы пик) перенесена БЕЗ изменений.
# ThreadedPlugin, run() = цикл раз в 1 сек.
#
# ПРАВКА после первого запуска: если мотор не работает (средний rpm в окне
# < 500), не анализируем — drive_mode = 0 (Unknown), driving_style = 0.
# Раньше при выключенном моторе анализатор ошибочно ставил «пробку» (avg_speed=0).

import time
import collections
from datetime import datetime
import logging

import config
from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

RPM_ENGINE_RUNNING_MIN = 500   # ниже — мотор не работает


class DriveAnalyzer(ThreadedPlugin):
    name = "drive_analytics"

    def __init__(self):
        super().__init__()
        self.state = get_state()

        self._window_size = config.ANALYTICS_WINDOW_SEC
        self.history = collections.deque(maxlen=self._window_size)

        self._last_update_time = 0.0
        self._last_process_time = 0.0

        self._pending_drive_mode = 0
        self._pending_mode_time = 0.0
        self._pending_style = 0
        self._pending_style_time = 0.0

    def run(self):
        self._last_process_time = time.monotonic()
        logger.info("DriveAnalyzer запущен.")
        while self.running:
            now_mono = time.monotonic()
            if now_mono - self._last_process_time >= 1.0:
                self._last_process_time = now_mono
                try:
                    self._process_second(now_mono)
                except Exception as e:
                    logger.error(f"Ошибка в DriveAnalyzer: {e}")
            time.sleep(0.1)

    def _process_second(self, now_mono):
        with self.state.lock():
            speed = self.state.speedValue
            lph = self.state.lphValue
            rpm = self.state.rpmValue
            gear = self.state.current_gear

        self.history.append((speed, lph, rpm, gear))

        if now_mono - self._last_update_time >= config.ANALYTICS_UPDATE_INTERVAL:
            self._last_update_time = now_mono
            self._update_statuses(now_mono)

    def _is_in_peak_hours(self):
        now = datetime.now()
        current_time = now.strftime("%H:%M")
        if now.weekday() < 5:
            peaks = config.WEEKDAY_PEAKS
        else:
            peaks = config.WEEKEND_PEAKS
        for start, end, density in peaks:
            if start <= current_time <= end:
                return True, density
        return False, "low"

    def _update_statuses(self, now_mono):
        if not self.history:
            return

        speeds = [h[0] for h in self.history]
        rpms = [h[2] for h in self.history]

        avg_speed = sum(speeds) / len(speeds)
        max_speed = max(speeds)
        avg_rpm = sum(rpms) / len(rpms)

        # --- Мотор не работает: не анализируем, ставим Unknown ---
        if avg_rpm < RPM_ENGINE_RUNNING_MIN:
            if self.state.drive_mode != 0:
                self.state.drive_mode = 0
                logger.info(f"Мотор не работает (avg_rpm={avg_rpm:.0f}) — режим Unknown.")
            if self.state.driving_style != 0:
                self.state.driving_style = 0
            # Сбрасываем pending, чтобы при старте мотора гистерезис начался заново
            self._pending_drive_mode = 0
            self._pending_style = 0
            self._pending_mode_time = now_mono
            self._pending_style_time = now_mono
            return

        # --- LPH-пики с поправкой на 4-ю передачу ---
        lph_peaks = 0
        for h in self.history:
            speed_h, lph_h, _rpm_h, gear_h = h
            if lph_h <= config.AGGRESSIVE_LPH_THRESHOLD:
                continue
            if gear_h == 4 and speed_h > config.STYLE_GEAR4_SPEED_MIN:
                continue
            lph_peaks += 1

        # --- Остановки (переход из >5 в <5) ---
        stops = 0
        for i in range(1, len(speeds)):
            if speeds[i - 1] > 5 and speeds[i] <= 5:
                stops += 1

        # --- Кандидат на drive_mode ---
        in_peak, _ = self._is_in_peak_hours()
        if self.state.manual_jam_mode:
            candidate_mode = 2
        elif max_speed > config.HIGHWAY_SPEED_TRIGGER:
            candidate_mode = 4
        elif in_peak and avg_speed < config.JAM_EXPECT_SPEED_THRESHOLD:
            candidate_mode = 2
        elif not in_peak and avg_speed < config.JAM_NORMAL_SPEED_THRESHOLD:
            candidate_mode = 2
        elif avg_speed >= 70 and stops == 0:
            candidate_mode = 3
        else:
            candidate_mode = 1

        # --- Кандидат на driving_style ---
        candidate_style = 0
        if self.state.manual_hurry_mode:
            candidate_style = 1
        elif lph_peaks >= config.AGGRESSIVE_PEAKS_REQUIRED:
            candidate_style = 1

        # --- Гистерезис режима: магистраль — сразу, остальное через 30 сек ---
        if candidate_mode == 4:
            if self.state.drive_mode != 4:
                logger.info("Режим движения изменён на: 4 (магистраль, сразу)")
            self.state.drive_mode = 4
            self._pending_drive_mode = 4
            self._pending_mode_time = now_mono
        else:
            if candidate_mode != self._pending_drive_mode:
                self._pending_drive_mode = candidate_mode
                self._pending_mode_time = now_mono
            elif (now_mono - self._pending_mode_time) >= 30.0:
                if self.state.drive_mode != candidate_mode:
                    self.state.drive_mode = candidate_mode
                    logger.info(f"Режим движения изменён на: {candidate_mode}")

        # --- Гистерезис стиля (60 сек) ---
        if candidate_style != self._pending_style:
            self._pending_style = candidate_style
            self._pending_style_time = now_mono
        elif (now_mono - self._pending_style_time) >= 60.0:
            if self.state.driving_style != candidate_style:
                self.state.driving_style = candidate_style
                logger.info(f"Манера вождения изменена на: {candidate_style}")