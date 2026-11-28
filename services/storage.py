# /home/mrak/projects/Python/fiona_brain/services/storage.py
#
# Сохранение состояния на диск. Атомарно (tmp → rename).
#
# Защита от записи: по state.emulation_mode (флаг 0x08 в 0xAA от ESP),
# не по конфигу. Если клон ESP сигналит «эмуляция» — не пишем ничего.
#
# Новые поля 2.0 (обязательны для переживания перезапуска ноута):
#   last_esp_fuel_ml, last_esp_distance_m — последние СЫРЫЕ от ESP;
#   fuel_exact, fuel_consumed_ml_at_start, fuel_consumed_ml_at_detection,
#   odo_offset_km, fuel_deficit_l — интерпретация бака и одометра.
# Без них при рестарте первый пакет удвоит виртуальные счётчики.

import json
import os
import time
import logging

import config
from core.state import get_state

logger = logging.getLogger(__name__)


class StorageManager:
    def __init__(self):
        self._last_save_time = 0.0
        self._save_interval = 10.0
        self._dirty = False
        os.makedirs(config.DATA_DIR, exist_ok=True)

    # ========================================================================
    # ЗАГРУЗКА
    # ========================================================================

    def load_state(self) -> bool:
        """Загружает state.json при старте. Отсутствие файла — норма (дефолты)."""
        if not os.path.exists(config.STATE_FILE):
            logger.info("state.json не найден. Используем дефолты.")
            return False

        try:
            with open(config.STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)

            state = get_state()
            with state.lock():
                # --- Интерпретация: бак и одометр ---
                state.fuelValue = float(data.get("fuelValue", state.fuelValue))
                state.odoKm = float(data.get("odoKm", state.odoKm))
                state.odoMiles = float(data.get("odoMiles", state.odoMiles))

                # Защита: если одометр нулевой — ставим дефолт из config
                if state.odoKm <= 0:
                    state.odoKm = config.ODO_START_MILES * config.MILES_TO_KM
                    state.odoMiles = config.ODO_START_MILES
                    logger.info(f"Одометр был 0, установлен дефолт: "
                                f"{config.ODO_START_MILES} миль = {state.odoKm:.1f} км")

                # --- Виртуальные счётчики и последние сырые от ESP ---
                state.fuel_consumed_ml = int(data.get("fuel_consumed_ml", 0))
                state.distance_m = int(data.get("distance_m", 0))
                state.last_esp_fuel_ml = int(data.get("last_esp_fuel_ml", 0))
                state.last_esp_distance_m = int(data.get("last_esp_distance_m", 0))

                # --- Точки привязки ---
                saved_offset = data.get("odo_offset_km", None)
                if saved_offset is None:
                    # Первый запуск с новым форматом: offset = odoKm − distance_m/1000
                    state.odo_offset_km = state.odoKm - state.distance_m / 1000.0
                else:
                    state.odo_offset_km = float(saved_offset)

                state.fuel_consumed_ml_at_start = int(
                    data.get("fuel_consumed_ml_at_start", 0)
                )
                state.fuel_consumed_ml_at_detection = int(
                    data.get("fuel_consumed_ml_at_detection", 0)
                )

                # --- Состояние бака ---
                state.fuel_exact = bool(data.get("fuel_exact", False))
                state.fuel_deficit_l = float(data.get("fuel_deficit_l", 0.0))

                # --- Калибровка ---
                state.fuelCalibrationFactor = float(
                    data.get("fuelCalibrationFactor", 1.0)
                )
                state.current_fuel_calibration = float(
                    data.get("current_fuel_calibration", 1.0)
                )
                state.odo_tolerance = float(data.get("odo_tolerance", 0.10))
                state.fuel_tolerance = float(data.get("fuel_tolerance", 0.05))
                state.lastAvgL100km = float(data.get("lastAvgL100km", 0.0))

                state.calibration_frozen = bool(data.get("calibration_frozen", True))
                state.odo_calib_needed = bool(data.get("odo_calib_needed", False))
                state.fuel_calib_needed = bool(data.get("fuel_calib_needed", False))

                state.calibration_active = bool(data.get("calibration_active", False))
                state.calibration_preset = str(data.get("calibration_preset", ""))
                state.calibration_start_km = int(data.get("calibration_start_km", 0))

                state.calculatedDistanceSinceLastFull = float(
                    data.get("calculatedDistanceSinceLastFull", 0.0)
                )
                state.totalRefueledSinceLastFull = float(
                    data.get("totalRefueledSinceLastFull", 0.0)
                )
                state.calculatedFuelSinceLastFull = float(
                    data.get("calculatedFuelSinceLastFull", 0.0)
                )

                state.lastFullOdoKm = int(data.get("lastFullOdoKm", 0))
                state.hasFirstFullTank = bool(data.get("hasFirstFullTank", False))
                state.calibrationNeeded = bool(data.get("calibrationNeeded", False))
                state.fuel_calib_flags = int(
                    data.get("fuel_calib_flags", config.FUEL_CALIB_NONE)
                )

            logger.info(f"State загружен: бак {state.fuelValue:.1f} л "
                        f"(exact={state.fuel_exact}), одометр {state.odoKm:.1f} км "
                        f"({state.odoMiles:.0f} миль), вирт. счётчики "
                        f"{state.fuel_consumed_ml} мл / {state.distance_m} м")
            return True

        except Exception as e:
            logger.error(f"Ошибка загрузки state.json: {e}")
            return False

    # ========================================================================
    # СОХРАНЕНИЕ
    # ========================================================================

    def request_save(self):
        """Помечает состояние как изменённое (для отложенного сохранения)."""
        self._dirty = True

    def save_state(self, force: bool = False):
        """
        Сохраняет состояние на диск. Атомарно: state.tmp → state.json.
        Защита: если state.emulation_mode — не пишем ничего.
        """
        state = get_state()
        with state.lock():
            if state.emulation_mode:
                return

        now = time.time()
        if not force and not self._dirty and (now - self._last_save_time < self._save_interval):
            return

        data = {}
        with state.lock():
            data = {
                # Интерпретация
                "fuelValue": state.fuelValue,
                "odoKm": state.odoKm,
                "odoMiles": state.odoMiles,
                # Виртуальные счётчики и последние сырые
                "fuel_consumed_ml": state.fuel_consumed_ml,
                "distance_m": state.distance_m,
                "last_esp_fuel_ml": state.last_esp_fuel_ml,
                "last_esp_distance_m": state.last_esp_distance_m,
                # Точки привязки
                "odo_offset_km": state.odo_offset_km,
                "fuel_consumed_ml_at_start": state.fuel_consumed_ml_at_start,
                "fuel_consumed_ml_at_detection": state.fuel_consumed_ml_at_detection,
                # Состояние бака
                "fuel_exact": state.fuel_exact,
                "fuel_deficit_l": state.fuel_deficit_l,
                # Калибровка
                "fuelCalibrationFactor": state.fuelCalibrationFactor,
                "current_fuel_calibration": state.current_fuel_calibration,
                "lastAvgL100km": state.lastAvgL100km,
                "odo_tolerance": state.odo_tolerance,
                "fuel_tolerance": state.fuel_tolerance,
                "calibration_frozen": state.calibration_frozen,
                "odo_calib_needed": state.odo_calib_needed,
                "fuel_calib_needed": state.fuel_calib_needed,
                "calibration_active": state.calibration_active,
                "calibration_preset": state.calibration_preset,
                "calibration_start_km": state.calibration_start_km,
                "calculatedDistanceSinceLastFull": state.calculatedDistanceSinceLastFull,
                "totalRefueledSinceLastFull": state.totalRefueledSinceLastFull,
                "calculatedFuelSinceLastFull": state.calculatedFuelSinceLastFull,
                "lastFullOdoKm": state.lastFullOdoKm,
                "hasFirstFullTank": state.hasFirstFullTank,
                "calibrationNeeded": state.calibrationNeeded,
                "fuel_calib_flags": state.fuel_calib_flags,
            }

        try:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            with open(config.TEMP_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(config.TEMP_FILE, config.STATE_FILE)
            self._last_save_time = now
            self._dirty = False
            logger.debug("state.json сохранён.")
        except Exception as e:
            logger.error(f"Ошибка сохранения state.json: {e}")

    # ========================================================================
    # ПРЕСЕТЫ
    # ========================================================================

    def load_presets(self) -> dict:
        if not os.path.exists(config.PRESETS_FILE):
            return {}
        try:
            with open(config.PRESETS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Ошибка загрузки пресетов: {e}")
            return {}

    def save_presets(self, presets: dict):
        state = get_state()
        with state.lock():
            if state.emulation_mode:
                return
        try:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            with open(config.PRESETS_FILE, "w", encoding="utf-8") as f:
                json.dump(presets, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Ошибка сохранения пресетов: {e}")