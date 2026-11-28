# /home/mrak/projects/Python/fiona_brain/services/fuel.py
#
# ПРАВКА: В _update_range приоритет отдается fuel_l100_window от ESP.
# Если оно есть, range считается по нему. Если нет - старый расчет.

import time
import logging

import config
from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

class FuelManager(ThreadedPlugin):
    name = "fuel"
    def __init__(self):
        super().__init__()
        self.state = get_state()
        self.presets = {}
        self.tank_mix = {}
        self._last_process_time = 0.0
        self._last_fuel_consumed_ml = 0
        self._first_process_done = False

    def run(self):
        self._begin()
        logger.info(f"FuelManager запущен. Бак {self.state.fuelValue:.1f} л")
        while self.running:
            now = time.monotonic()
            if now - self._last_process_time >= 1.0:
                dt = now - self._last_process_time
                self._last_process_time = now
                try:
                    self._process(dt)
                except Exception as e:
                    logger.error(f"FuelManager: {e}")
            time.sleep(0.1)

    def _begin(self):
        self.presets = self._load_presets()
        with self.state.lock():
            self._last_fuel_consumed_ml = self.state.fuel_consumed_ml
            if self.state.fuelValue > 0 and not self.tank_mix:
                self.tank_mix["default"] = self.state.fuelValue
            self._update_mixed_calibration(self.state)
        self._last_process_time = time.monotonic()

    def _process(self, dt: float):
        with self.state.lock():
            delta_ml = self.state.fuel_consumed_ml - self._last_fuel_consumed_ml
            if delta_ml < 0: delta_ml = 0
            calibration = self.state.current_fuel_calibration
            delta_l_calibrated = (delta_ml / 1000.0) * calibration

            if not self._first_process_done:
                self._handle_first_process(delta_l_calibrated)
            else:
                self._subtract_fuel(delta_l_calibrated, delta_ml)

            self._last_fuel_consumed_ml = self.state.fuel_consumed_ml
            self.state.odoKm = self.state.odo_offset_km + self.state.distance_m / 1000.0
            self.state.odoMiles = self.state.odoKm / config.MILES_TO_KM

            self._update_range(self.state)

            if not self.state.fuel_exact and self.state.fuel_deficit_l >= 0 and self.state.fuel_consumed_ml_at_detection > 0:
                self.state.fuel_deficit_l = (self.state.fuel_consumed_ml - self.state.fuel_consumed_ml_at_detection) / 1000.0

    def _handle_first_process(self, delta_l_calibrated: float):
        self._first_process_done = True
        gap_l = delta_l_calibrated
        if self.state.fuelValue - gap_l < 0:
            logger.warning(f"Сценарий А: перерасход {gap_l:.1f} л при остатке {self.state.fuelValue:.1f} л.")
            self.state.fuelValue = 0.0
            self.state.fuel_exact = False
            self.state.fuel_deficit_l = 0.0
            self.state.fuel_consumed_ml_at_detection = self.state.fuel_consumed_ml
            self.state.fuel_calib_needed = True
        else:
            logger.info(f"Сценарий Б: без ноута сожжено {gap_l:.1f} л. Остаток {self.state.fuelValue:.1f} → {self.state.fuelValue - gap_l:.1f} л")
            self.state.fuelValue = round(self.state.fuelValue - gap_l, 2)
        self.state.fuelDirty = True

    def _subtract_fuel(self, delta_l_calibrated: float, delta_ml: int):
        if self.state.fuel_exact:
            if self.state.fuelValue - delta_l_calibrated < 0:
                logger.warning(f"Бак ушёл в минус. Калибровка неточна.")
                self.state.fuelValue = 0.0
                self.state.fuel_exact = False
                self.state.fuel_calib_needed = True
            else:
                self.state.fuelValue = round(self.state.fuelValue - delta_l_calibrated, 2)
        else:
            self.state.fuelValue = max(0.0, round(self.state.fuelValue - delta_l_calibrated, 2))
        self.state.fuelDirty = True
        if self.state.calibration_active and delta_ml > 0:
            self.state.calculatedFuelSinceLastFull += delta_ml / 1000.0

    def _update_range(self, state):
        range_val = 0
        # ПРАВКА: Приоритет - окно от ESP
        if state.fuel_l100_window > 0:
            range_val = int(state.fuelValue / state.fuel_l100_window * 100.0)
        elif (state.fuel_consumed_ml > 1000 and state.distance_m > 1000 and state.fuelValue > 0):
            range_val = int(state.fuelValue * state.distance_m / state.fuel_consumed_ml)
        elif state.fuelValue > 0:
            range_val = int(state.fuelValue / 10.0 * 100.0)
        
        range_val = max(0, min(500, range_val))
        if range_val != state.rangeValue:
            state.rangeValue = range_val
            state.rangeDirty = True

    # ... (методы handle_refuel, set_fuel_level_direct, cancel_calibration, 
    #      _load_presets, _save_presets, _update_mixed_calibration, 
    #      _start_calibration_cycle, _finish_calibration_cycle, 
    #      _apply_calibration_math остаются без изменений, как в Фазе 5)
    def _load_presets(self) -> dict:
        import json, os
        if not os.path.exists(config.PRESETS_FILE): return {}
        try:
            with open(config.PRESETS_FILE, "r", encoding="utf-8") as f: return json.load(f)
        except: return {}

    def _save_presets(self):
        with self.state.lock():
            if self.state.emulation_mode: return
        import json, os
        try:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            with open(config.PRESETS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.presets, f, indent=2, ensure_ascii=False)
        except Exception as e: logger.error(f"Ошибка сохранения пресетов: {e}")

    def _update_mixed_calibration(self, state):
        total = sum(self.tank_mix.values())
        if total <= 0: state.current_fuel_calibration = 1.0; return
        weighted = sum(liters * self.presets.get(alias, {}).get("calibration_factor", 1.0) for alias, liters in self.tank_mix.items())
        state.current_fuel_calibration = weighted / total

    def handle_refuel(self, liters: float, is_full_tank: bool, odo_miles: int, fuel_price: float, alias: str):
        entered_odo_km = odo_miles * config.MILES_TO_KM
        with self.state.lock():
            self.state.odoMiles = odo_miles
            self.state.odoKm = entered_odo_km
            self.state.odo_offset_km = entered_odo_km - self.state.distance_m / 1000.0
            self.state.odoDirty = True
            if is_full_tank:
                self.state.fuelValue = config.USEFUL_TANK_LITERS
                self.state.fuel_exact = True
                self.state.fuel_deficit_l = 0.0
                self.state.fuel_consumed_ml_at_detection = 0
                self.tank_mix = {alias: config.USEFUL_TANK_LITERS}
                if not self.state.calibration_frozen:
                    if not self.state.calibration_active: self._start_calibration_cycle(self.state, alias, entered_odo_km)
                    else: self._finish_calibration_cycle(self.state, alias, entered_odo_km, liters)
                self.state.calibration_start_km = entered_odo_km
                self.state.totalRefueledSinceLastFull = 0.0
            else:
                if self.state.calibration_active: self.state.totalRefueledSinceLastFull += liters
                new_level = self.state.fuelValue + liters
                if new_level > config.USEFUL_TANK_LITERS: new_level = config.USEFUL_TANK_LITERS; self.state.fuel_calib_needed = True
                self.state.fuelValue = round(new_level, 2)
                self.state.fuel_exact = False
                current_mix = sum(self.tank_mix.values())
                if current_mix + liters > config.USEFUL_TANK_LITERS:
                    scale = ((config.USEFUL_TANK_LITERS - liters) / current_mix) if current_mix > 0 else 0
                    for k in list(self.tank_mix.keys()): self.tank_mix[k] *= scale
                self.tank_mix[alias] = self.tank_mix.get(alias, 0.0) + liters

            self.state.fuel_consumed_ml_at_start = self.state.fuel_consumed_ml
            self._last_fuel_consumed_ml = self.state.fuel_consumed_ml
            self.state.fuelPrice = fuel_price
            self.state.fuel_price = fuel_price
            self.state.fuelDirty = True
            self._update_mixed_calibration(self.state)
            self._save_presets()
            logger.info(f"Заправка ({alias}): +{liters:.1f} л, полный={is_full_tank}. Бак: {self.state.fuelValue:.1f} л")

    def _start_calibration_cycle(self, state, alias, start_odo_km):
        state.calibration_active = True; state.calibration_preset = alias; state.calibration_start_km = start_odo_km
        state.calculatedDistanceSinceLastFull = 0.0; state.calculatedFuelSinceLastFull = 0.0; state.totalRefueledSinceLastFull = 0.0
        logger.info(f"=== СТАРТ КАЛИБРОВКИ ({alias}) ===")

    def _finish_calibration_cycle(self, state, alias, end_odo_km, final_liters):
        state.totalRefueledSinceLastFull += final_liters
        fact_dist_km = end_odo_km - state.calibration_start_km
        fact_fuel_l = state.totalRefueledSinceLastFull
        k_raw = fact_fuel_l / state.calculatedFuelSinceLastFull if state.calculatedFuelSinceLastFull > 0 and fact_fuel_l > 0 else 1.0
        self._apply_calibration_math(state, k_raw, alias)
        state.odo_tolerance = max(0.01, state.odo_tolerance * 0.75)
        state.fuel_tolerance = max(0.01, state.fuel_tolerance * 0.75)
        state.calibration_active = False; state.odo_calib_needed = False; state.fuel_calib_needed = False
        state.calibration_frozen = True; state.calibration_preset = ""

    def _apply_calibration_math(self, state, k_raw, alias):
        preset_data = self.presets.get(alias, {"calibration_factor": 1.0, "system_stars": 0, "user_stars": 0})
        k_old = preset_data["calibration_factor"]
        if abs(k_raw - k_old) < state.fuel_tolerance: return
        k_new = max(0.7, min(1.3, k_old + 0.2 * (k_raw - k_old)))
        logger.info(f"Калибровка '{alias}': {k_old:.3f} -> {k_new:.3f}")
        if alias not in self.presets:
            self.presets[alias] = {"calibration_factor": 1.0, "system_stars": 0, "user_stars": 0, "total_liters": 0.0, "total_km": 0.0}
        self.presets[alias]["calibration_factor"] = k_new
        self.presets[alias]["total_liters"] += state.totalRefueledSinceLastFull

    def set_fuel_level_direct(self, fuel_liters: float):
        with self.state.lock():
            self.state.fuelValue = min(config.USEFUL_TANK_LITERS, max(0.0, fuel_liters))
            self.state.fuel_exact = False
            self.state.fuel_deficit_l = 0.0
            self.state.fuel_consumed_ml_at_detection = 0
            self.tank_mix = {"default": self.state.fuelValue}
            self.state.fuel_consumed_ml_at_start = self.state.fuel_consumed_ml
            self._last_fuel_consumed_ml = self.state.fuel_consumed_ml
            self.state.fuelDirty = True
            self._update_mixed_calibration(self.state)
            logger.info(f"Уровень топлива установлен вручную: {self.state.fuelValue:.1f} л")

    def cancel_calibration(self):
        with self.state.lock():
            if self.state.calibration_active:
                self.state.calibration_active = False; self.state.calibration_preset = ""; self.state.calibration_frozen = True
                logger.warning("Калибровка отменена пользователем.")