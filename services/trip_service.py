# /home/mrak/projects/Python/fiona_brain/services/trip_service.py
#
# TripService 2.0.
# ПРАВКА: Файловые операции (json.dump) вынесены из-под state.lock().
# Раньше при старте/конце заезда запись на диск блокировала udp_listener,
# что приводило к ложным STALE.

import time
import json
import os
import logging

import config
from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

os.makedirs(config.RUNS_DIR, exist_ok=True)
os.makedirs(config.TRIPS_DIR, exist_ok=True)
os.makedirs(config.VACATIONS_DIR, exist_ok=True)


class RunManager:
    def __init__(self):
        self.style_segments = []
        self._current_style_segment = None
        self._style_change_start = None
        self.reset()
        self.current_file = None
        self._last_distance_m = 0
        self._last_fuel_consumed_ml = 0
        self._first_call = True
        self.pending_save_data = None  # ПРАВКА: данные для сохранения вне lock

    def reset(self):
        self.active = False
        self.start_time_utc = 0
        self.distance_m = 0
        self.fuel_liters = 0.0
        self.moving_sec = 0
        self.idle_sec = 0
        self.max_speed = 0
        self.last_save_utc = 0
        self.style_segments = []
        self._current_style_segment = None
        self._style_change_start = None

    def process(self, state, dt, now_utc):
        if self._first_call:
            self._last_distance_m = state.distance_m
            self._last_fuel_consumed_ml = state.fuel_consumed_ml
            self._first_call = False
            return

        delta_dist_m = state.distance_m - self._last_distance_m
        delta_fuel_ml = state.fuel_consumed_ml - self._last_fuel_consumed_ml
        self._last_distance_m = state.distance_m
        self._last_fuel_consumed_ml = state.fuel_consumed_ml

        if not self.active:
            if state.rpmValue > 500 and state.speedValue > 0:
                self.active = True
                self.start_time_utc = now_utc
                self.last_save_utc = now_utc
                logger.info(f"=== СТАРТ ЗАЕЗДА ({time.strftime('%H:%M:%S', time.localtime(now_utc))}) ===")
                self._create_new_file()
                self._current_style_segment = {
                    "start": now_utc, "style": state.driving_style, "reason": "initial",
                }
            return

        self.distance_m += delta_dist_m
        if state.speedValue > self.max_speed:
            self.max_speed = state.speedValue

        self.fuel_liters += delta_fuel_ml / 1000.0

        if state.speedValue > 0:
            self.moving_sec += dt
        else:
            self.idle_sec += dt

        self._update_style_segments(state, now_utc)

        if state.rpmValue < 250:
            self.active = False
            logger.info(f"=== КОНЕЦ ЗАЕЗДА (Пробег: {self.distance_m/1000:.1f}км, Расход: {self.fuel_liters:.2f}л) ===")
            self._prepare_save(now_utc)

    def _update_style_segments(self, state, now_utc):
        if self._current_style_segment is None:
            return
        current_style = state.driving_style
        segment_style = self._current_style_segment["style"]
        if current_style == segment_style:
            self._style_change_start = None
            return
        if self._style_change_start is None:
            self._style_change_start = now_utc
            return
        if now_utc - self._style_change_start < config.STYLE_SEGMENT_MIN_DURATION_SEC:
            return
        self._current_style_segment["end"] = now_utc
        self._current_style_segment["duration_sec"] = now_utc - self._current_style_segment["start"]
        self.style_segments.append(self._current_style_segment)
        self._current_style_segment = {
            "start": now_utc, "style": current_style, "reason": "style_changed",
        }
        self._style_change_start = None
        logger.info(f"Сегмент стиля: {segment_style} → {current_style}")

    def _create_new_file(self):
        date_str = time.strftime("%Y-%m-%d", time.localtime(self.start_time_utc))
        time_str = time.strftime("%H-%M-%S", time.localtime(self.start_time_utc))
        filename = f"run_{date_str}_{time_str}_{int(self.start_time_utc)}.json"
        self.current_file = os.path.join(config.RUNS_DIR, filename)

    def _prepare_save(self, now_utc):
        """Подготавливает данные для записи. Сама запись будет вне lock."""
        if not self.current_file:
            return
        segments_to_save = list(self.style_segments)
        if self._current_style_segment is not None:
            last = dict(self._current_style_segment)
            last["end"] = now_utc
            last["duration_sec"] = now_utc - last["start"]
            segments_to_save.append(last)
        
        self.pending_save_data = {
            "utc_timestamp": now_utc,
            "start_time_utc": self.start_time_utc,
            "duration_total_sec": now_utc - self.start_time_utc,
            "distance_m": self.distance_m,
            "fuel_liters": round(self.fuel_liters, 3),
            "moving_sec": self.moving_sec,
            "idle_sec": self.idle_sec,
            "max_speed": self.max_speed,
            "style_segments": segments_to_save,
        }

    def flush_save(self):
        """Вызывается вне state.lock()."""
        if self.pending_save_data and self.current_file:
            try:
                with open(self.current_file, "w", encoding="utf-8") as f:
                    json.dump(self.pending_save_data, f, indent=2)
            except Exception as e:
                logger.error(f"Ошибка сохранения заезда: {e}")
            finally:
                self.pending_save_data = None


class TripManager:
    def __init__(self):
        self.reset()
        self.standby_start_time = 0
        self.manual_stop_time = 0
        self.current_file = None
        self.STANDBY_TIMEOUT = 40 * 60
        self.AUTO_START_BLOCK = 8 * 3600
        self._last_distance_m = 0
        self._last_fuel_consumed_ml = 0
        self._first_call = True
        self.pending_save_data = None

    def reset(self):
        self.active = False
        self.state = "IDLE"
        self.start_time_utc = 0
        self.distance_m = 0
        self.fuel_liters = 0.0
        self.moving_sec = 0
        self.idle_sec = 0
        self.stops_count = 0
        self.max_speed = 0

    def process(self, state, dt, now_utc, run_active):
        if self._first_call:
            self._last_distance_m = state.distance_m
            self._last_fuel_consumed_ml = state.fuel_consumed_ml
            self._first_call = False
            return

        delta_dist_m = state.distance_m - self._last_distance_m
        delta_fuel_ml = state.fuel_consumed_ml - self._last_fuel_consumed_ml
        self._last_distance_m = state.distance_m
        self._last_fuel_consumed_ml = state.fuel_consumed_ml

        if not self.active:
            if run_active and (now_utc - self.manual_stop_time > self.AUTO_START_BLOCK):
                self.active = True
                self.state = "ACTIVE"
                self.start_time_utc = now_utc
                logger.info("=== АВТО-СТАРТ ПОЕЗДКИ ===")
                self._create_new_file()
            return

        if run_active:
            if self.state == "STANDBY":
                self.stops_count += 1
                self.state = "ACTIVE"
                logger.info("Поездка продолжается после стоянки.")

            self.distance_m += delta_dist_m
            self.fuel_liters += delta_fuel_ml / 1000.0

            if state.speedValue > 0:
                self.moving_sec += dt
            else:
                self.idle_sec += dt

            if state.speedValue > self.max_speed:
                self.max_speed = state.speedValue
        else:
            if self.state == "ACTIVE":
                self.state = "STANDBY"
                self.standby_start_time = now_utc
                logger.info("=== ПАУЗА ПОЕЗДКИ ===")
            elif self.state == "STANDBY":
                if now_utc - self.standby_start_time > self.STANDBY_TIMEOUT:
                    logger.info("=== АВТО-СТОП ПОЕЗДКИ ===")
                    self._prepare_save(now_utc)

    def _create_new_file(self):
        date_str = time.strftime("%Y-%m-%d", time.localtime(self.start_time_utc))
        time_str = time.strftime("%H-%M-%S", time.localtime(self.start_time_utc))
        filename = f"trip_{date_str}_{time_str}_{int(self.start_time_utc)}.json"
        self.current_file = os.path.join(config.TRIPS_DIR, filename)

    def _prepare_save(self, now_utc):
        self.active = False
        self.state = "IDLE"
        if self.current_file:
            self.pending_save_data = {
                "utc_timestamp": now_utc,
                "start_time_utc": self.start_time_utc,
                "duration_total_sec": now_utc - self.start_time_utc,
                "distance_m": self.distance_m,
                "fuel_liters": round(self.fuel_liters, 3),
                "moving_sec": self.moving_sec,
                "idle_sec": self.idle_sec,
                "stops_count": self.stops_count,
                "max_speed": self.max_speed,
            }

    def flush_save(self):
        if self.pending_save_data and self.current_file:
            try:
                with open(self.current_file, "w", encoding="utf-8") as f:
                    json.dump(self.pending_save_data, f, indent=2)
            except Exception as e:
                logger.error(f"Ошибка сохранения поездки: {e}")
            finally:
                self.pending_save_data = None


class VacationManager:
    def __init__(self):
        self.active = False
        self.start_time_utc = 0
        self.distance_m = 0
        self.fuel_liters = 0.0
        self.moving_sec = 0
        self.idle_sec = 0
        self.max_speed = 0
        self.trips_count = 0
        self._last_distance_m = 0
        self._last_fuel_consumed_ml = 0
        self._first_call = True
        self.pending_save_data = None

    def toggle(self, now_utc):
        if not self.active:
            self.active = True
            self.start_time_utc = now_utc
            logger.info("=== СТАРТ ОТПУСКА ===")
        else:
            self.active = False
            logger.info("=== КОНЕЦ ОТПУСКА ===")
            self._prepare_save(now_utc)

    def process(self, state, dt, now_utc):
        if self._first_call:
            self._last_distance_m = state.distance_m
            self._last_fuel_consumed_ml = state.fuel_consumed_ml
            self._first_call = False
            return

        delta_dist_m = state.distance_m - self._last_distance_m
        delta_fuel_ml = state.fuel_consumed_ml - self._last_fuel_consumed_ml
        self._last_distance_m = state.distance_m
        self._last_fuel_consumed_ml = state.fuel_consumed_ml

        if not self.active:
            return

        with state.lock():
            state.vac_active = True
            state.vac_distance_m = self.distance_m
            state.vac_fuel_liters = self.fuel_liters

        self.distance_m += delta_dist_m
        self.fuel_liters += delta_fuel_ml / 1000.0
        if state.speedValue > self.max_speed:
            self.max_speed = state.speedValue
        if state.speedValue > 0:
            self.moving_sec += dt
        else:
            self.idle_sec += dt

    def _prepare_save(self, now_utc):
        date_str = time.strftime("%Y-%m-%d", time.localtime(self.start_time_utc))
        filename = f"vacation_{date_str}_{int(self.start_time_utc)}.json"
        filepath = os.path.join(config.VACATIONS_DIR, filename)
        self.pending_save_data = {
            "filepath": filepath,
            "data": {
                "utc_timestamp": now_utc,
                "start_time_utc": self.start_time_utc,
                "duration_total_sec": now_utc - self.start_time_utc,
                "distance_m": self.distance_m,
                "fuel_liters": round(self.fuel_liters, 3),
                "moving_sec": self.moving_sec,
                "idle_sec": self.idle_sec,
                "max_speed": self.max_speed,
            }
        }

    def flush_save(self):
        if self.pending_save_data:
            try:
                with open(self.pending_save_data["filepath"], "w", encoding="utf-8") as f:
                    json.dump(self.pending_save_data["data"], f, indent=2)
            except Exception as e:
                logger.error(f"Ошибка сохранения отпуска: {e}")
            finally:
                self.pending_save_data = None


class TripService(ThreadedPlugin):
    name = "trip_service"

    def __init__(self):
        super().__init__()
        self.state = get_state()
        self.run_mgr = RunManager()
        self.trip_mgr = TripManager()
        self.vac_mgr = VacationManager()
        self._last_process_time = 0.0

    def run(self):
        self._last_process_time = time.monotonic()
        logger.info("TripService запущен.")
        while self.running:
            now_mono = time.monotonic()
            now_utc = int(time.time())
            dt = now_mono - self._last_process_time
            if dt >= 1.0:
                self._last_process_time = now_mono
                dt = min(dt, 5.0)
                try:
                    # 1. Обработка под lock
                    with self.state.lock():
                        self.run_mgr.process(self.state, dt, now_utc)
                        self.trip_mgr.process(self.state, dt, now_utc, self.run_mgr.active)
                        self.vac_mgr.process(self.state, dt, now_utc)

                        self.state.trip_active = self.trip_mgr.active
                        self.state.trip_distance_m = self.trip_mgr.distance_m
                        self.state.trip_fuel_liters = self.trip_mgr.fuel_liters
                        self.state.trip_moving_sec = self.trip_mgr.moving_sec
                        self.state.trip_pause_sec = self.trip_mgr.idle_sec
                        self.state.trip_max_speed = self.trip_mgr.max_speed

                    # 2. Сохранение на диск ВНЕ lock (ПРАВКА)
                    self.run_mgr.flush_save()
                    self.trip_mgr.flush_save()
                    self.vac_mgr.flush_save()

                except Exception as e:
                    logger.error(f"TripService ошибка: {e}")
            time.sleep(0.1)