# /home/mrak/projects/Python/fiona_brain/core/state.py
#
# ПРАВКА: добавлены поля климата из ESP (temp/hum_outside, glass, condensation).
# Убран лишний дубликат, все данные от ESP пишутся в существующие поля.

import threading
from dataclasses import dataclass
from contextlib import contextmanager
import config

# ... (датаклассы TripStats, DayStats, RefuelRecord, DriveCycle без изменений)
@dataclass
class TripStats:
    start_time: int = 0
    status: int = 0
    duration_sec: int = 0
    pause_sec: int = 0
    pause_count: int = 0
    distance_m: int = 0
    fuel_x100: int = 0
    max_speed: int = 0
    max_lph_x100: int = 0
    warmup_sec: int = 0
    avg_throttle_rel_x100: int = 0
    max_throttle_rel: int = 0
    aggressive_count: int = 0
    full_throttle_count: int = 0
    moving_time_sec: int = 0
    valid: bool = False

@dataclass
class DayStats:
    date: int = 0
    valid_flag: int = 0
    engine_sec: int = 0
    distance_m: int = 0
    fuel_x100: int = 0
    max_speed: int = 0
    max_lph_x100: int = 0
    first_start_time: int = 0
    last_stop_time: int = 0
    trip_count: int = 0
    drive_count: int = 0
    avg_throttle_rel_x100: int = 0
    max_throttle_rel: int = 0
    warmup_sec: int = 0
    aggressive_count: int = 0
    full_throttle_count: int = 0
    moving_time_sec: int = 0
    valid: bool = False

@dataclass
class RefuelRecord:
    timestamp: int = 0
    liters: float = 0.0
    price: float = 0.0
    odo_km: int = 0
    cost: float = 0.0
    calibration: bool = False

@dataclass
class DriveCycle:
    start_time: int = 0
    end_time: int = 0
    duration_sec: int = 0
    distance_m: int = 0
    fuel_x100: int = 0
    max_speed: int = 0
    max_lph_x100: int = 0
    avg_throttle_rel_x100: int = 0
    max_throttle_rel: int = 0
    aggressive_count: int = 0
    full_throttle_count: int = 0
    warmup_sec: int = 0
    moving_time_sec: int = 0
    valid: bool = False


class FionaState:
    def __init__(self):
        self._lock = threading.RLock()

        # ... (цвета и пороги из ui_config как в Фазе 1)
        self.colorCyan = config.COLOR_CYAN
        self.colorOrange = config.COLOR_ORANGE
        self.colorRed = config.COLOR_RED
        self.colorGreen = config.COLOR_GREEN
        self.colorBlue = config.COLOR_BLUE
        self.colorYellow = config.COLOR_YELLOW
        self.fuelRedThreshold = config.FUEL_RED_THRESHOLD
        self.fuelYellowThreshold = config.FUEL_YELLOW_THRESHOLD
        self.fuelCriticalThreshold = config.FUEL_CRITICAL_THRESHOLD
        self.battLowThreshold = config.BATT_LOW_THRESHOLD
        self.battHighThreshold = config.BATT_HIGH_THRESHOLD
        self.tempCold = config.TEMP_COLD
        self.tempNormal = config.TEMP_NORMAL
        self.tempWarm = config.TEMP_WARM
        self.tempHot = config.TEMP_HOT
        self.speedLow = config.SPEED_LOW
        self.speedMidLow = config.SPEED_MID_LOW
        self.speedMidHigh = config.SPEED_MID_HIGH
        self.speedHighLow = config.SPEED_HIGH_LOW
        self.speedHighHigh = config.SPEED_HIGH_HIGH
        self.speedVHighLow = config.SPEED_VHIGH_LOW
        self.speedVHighHigh = config.SPEED_VHIGH_HIGH
        self.rpmBlueMax = config.RPM_BLUE_MAX
        self.rpmCyanMax = config.RPM_CYAN_MAX
        self.rpmYellowMax = config.RPM_YELLOW_MAX
        self.lphBlueMax = config.LPH_BLUE_MAX
        self.lphCyanMax = config.LPH_CYAN_MAX
        self.lphYellowMax = config.LPH_YELLOW_MAX
        self.fuelMin, self.fuelMax, self.fuelStep = config.FUEL_MIN, config.FUEL_MAX, config.FUEL_STEP
        self.rangeMin, self.rangeMax, self.rangeStep = config.RANGE_MIN, config.RANGE_MAX, config.RANGE_STEP
        self.battMin, self.battMax, self.battStep = config.BATT_MIN, config.BATT_MAX, config.BATT_STEP
        self.tempMin, self.tempMax, self.tempStep = config.TEMP_MIN, config.TEMP_MAX, config.TEMP_STEP
        self.speedMin, self.speedMax, self.speedStep = config.SPEED_MIN, config.SPEED_MAX, config.SPEED_STEP
        self.rpmMin, self.rpmMax, self.rpmStep = config.RPM_MIN, config.RPM_MAX, config.RPM_STEP
        self.tripMMin, self.tripMMax, self.tripMStep = config.TRIPM_MIN, config.TRIPM_MAX, config.TRIPM_STEP
        self.lphMin, self.lphMax, self.lphStep = config.LPH_MIN, config.LPH_MAX, config.LPH_STEP

        # --- Сырые данные ---
        self.mafValue = 0.0
        self.speedValue = 0
        self.speedRaw = 0
        self.rpmValue = 0
        self.rpmRaw = 0
        self.tempValue = 0
        self.batValue = 0.0
        
        self.mafDirty = False
        self.speedDirty = False
        self.rpmDirty = False
        self.tempDirty = False
        self.batDirty = False

        # --- Монотонные счётчики ---
        self.fuel_consumed_ml = 0
        self.distance_m = 0
        self.last_esp_fuel_ml = 0
        self.last_esp_distance_m = 0

        # --- Интерпретация ---
        self.fuelValue = config.FUEL_START_LITERS
        self.rangeValue = 0
        self.l100kmValue = 0.0
        self.lphValue = 0.0
        self.fuel_l100_window = 0.0
        self.lastAvgL100km = 0.0

        self.odoKm = config.ODO_START_MILES * config.MILES_TO_KM
        self.odoMiles = config.ODO_START_MILES
        self.fuelDirty = False
        self.rangeDirty = False
        self.odoDirty = False
        self.lphDirty = False
        self.odo_offset_km = 0.0
        self.fuel_consumed_ml_at_start = 0

        # --- Бак ---
        self.fuel_exact = False
        self.fuel_deficit_l = 0.0
        self.fuel_consumed_ml_at_detection = 0

        # --- Калибровка ---
        self.fuelCalibrationFactor = 1.0
        self.current_fuel_calibration = 1.0
        self.odo_tolerance = 0.10
        self.fuel_tolerance = 0.05
        self.calibration_frozen = True
        self.odo_calib_needed = False
        self.fuel_calib_needed = False
        self.calibration_active = False
        self.calibration_preset = ""
        self.calibration_start_km = 0
        self.calculatedDistanceSinceLastFull = 0.0
        self.totalRefueledSinceLastFull = 0.0
        self.calculatedFuelSinceLastFull = 0.0
        self.fuelPrice = 63.7
        self.fuel_price = 63.7
        self.fuel_calib_flags = config.FUEL_CALIB_NONE
        self.lastFullOdoKm = 0
        self.hasFirstFullTank = False
        self.calibrationNeeded = False

        # --- Источник и старение ---
        self.data_source = "unknown"
        self.emulation_mode = False
        self.stale = False
        self.last_esp_packet_time = 0.0
        self.last_esp_seq = -1
        self.last_esp_uptime = 0
        self.fallback_active = False
        self.fallback_just_ended = False
        self.esp_reboot_pending = False
        self.last_esp_fields = {}
        self.last_esp_flags = 0

        # --- Время и сеть ---
        self.systemTime = 0
        self.lastObdUpdate = 0
        self.time_synced = False
        self.lastElmUpdate = 0
        self.tripAutoStopTimeout = config.TRIP_AUTO_STOP_TIMEOUT
        self.sleepTimeout = config.SLEEP_TIMEOUT
        self.wifiSsid1, self.wifiPass1 = config.WIFI_SSID1, config.WIFI_PASS1
        self.wifiSsid2, self.wifiPass2 = config.WIFI_SSID2, config.WIFI_PASS2
        self.wifiSsid3, self.wifiPass3 = config.WIFI_SSID3, config.WIFI_PASS3
        self.apSsid, self.apPass = config.AP_SSID, config.AP_PASS
        self.btName = config.BT_NAME
        self.btMac = config.BT_MAC
        self.btPin = config.BT_PIN
        self.obdConnected = False
        self.wifiConnected = False
        self.internetAvailable = False
        self.uartArduinoAlive = False
        self.uartEsp32Alive = False
        self.network_status = 0
        self.net_ip = "-"

        # --- Поездки ---
        self.lastTripStats = TripStats()
        self.lastDayStats = DayStats()
        self.lastRefuel = RefuelRecord()
        self.dayOdometerMeters = 0
        self.dayFuelUsed = 0.0
        self.dayDriveSeconds = 0
        self.dayMaxSpeed = 0
        self.trip_active = False
        self.trip_start_time = 0
        self.trip_elapsed_sec = 0
        self.trip_distance_m = 0
        self.trip_fuel_liters = 0.0
        self.trip_max_speed = 0
        self.trip_pause_sec = 0
        self.trip_moving_sec = 0
        self.tripValue = 0
        self.tripPauseValue = 0
        self.tripDistanceKm = 0.0
        self.tripFuelUsed = 0.0

        # --- Климат (ПРАВКА: мапим сюда из ESP) ---
        self.climate_cabin_temp = 22.0
        self.climate_humidity = 50.0
        self.climate_humidity_outside = 50.0 # новое
        self.climate_ntc_outside = 10.0
        self.climate_ntc_glass = 10.0        # новое
        self.condensation = False            # новое
        self.climate_ntc_driver_feet = 25.0
        self.climate_ntc_outlet = 30.0
        self.climate_flow_angle = 90
        self.climate_temp_angle = 90
        self.climate_target_temp = 22.0
        self.heater_pwm = 0
        self.climate_auto_mode = 1
        self.climate_preset = 0
        self.climate_inlet_relay = 0
        self.climateCalibStartPoint = 0
        self.climateCalibStopPoint = 0

        # ... (акселерометр, GPS, отпуск, аналитика, передача, навигация, флаги)
        self.accel_x = 0.0; self.accel_y = 0.0; self.accel_z = 0.0
        self.gyro_x  = 0.0; self.gyro_y  = 0.0; self.gyro_z  = 0.0
        self.tilt_roll  = 0; self.tilt_pitch = 0; self.calib_status = 0
        self.gps_lat = 0.0; self.gps_lon = 0.0; self.gps_speed = 0.0; self.gps_satellites = 0; self.gps_valid = False
        self.ambient_light_raw = 0; self.ambient_light_pct = 100
        self.vac_active = False; self.vac_start_time_utc = 0; self.vac_distance_m = 0; self.vac_fuel_liters = 0.0; self.vac_moving_sec = 0; self.vac_idle_sec = 0; self.vac_max_speed = 0; self.vac_trips_count = 0; self.vac_stops_count = 0; self.vac_last_save_utc = 0
        self.drive_mode = 0; self.driving_style = 0
        self.manual_hurry_mode = False; self.manual_jam_mode = False
        self.current_gear = 0; self.gear_confidence = 0.0
        self.nav_arrow = 0; self.volume = 50; self.display_mode = 0; self.door_bits = 0
        self.configDirty = False; self.requestConfigSync = False; self.apiRequestPending = False; self.apiRequestId = 0; self.apiResponseValid = False

    def lock(self, timeout: float = -1.0):
        return self._lock_context(timeout)

    @contextmanager
    def _lock_context(self, timeout: float):
        acquired = self._lock.acquire(timeout=timeout)
        try:
            yield acquired
        finally:
            if acquired:
                self._lock.release()

    def getFuelColor(self) -> int:
        if self.fuelValue < self.fuelRedThreshold: return self.colorRed
        if self.fuelValue < self.fuelYellowThreshold: return self.colorYellow
        return self.colorGreen

    def is_fuel_critical(self) -> bool:
        return self.fuelValue < self.fuelCriticalThreshold

    def getBatteryColor(self) -> int:
        if self.batValue < self.battLowThreshold or self.batValue > self.battHighThreshold: return self.colorRed
        return self.colorGreen

    def getTempColor(self) -> int:
        if self.tempValue < self.tempCold: return self.colorBlue
        if self.tempValue <= self.tempNormal: return self.colorGreen
        if self.tempValue <= self.tempWarm: return self.colorCyan
        if self.tempValue <= self.tempHot: return self.colorYellow
        return self.colorRed

    def getSpeedColor(self) -> int:
        s = self.speedValue
        if 0 <= s <= self.speedLow: return self.colorBlue
        if (self.speedMidLow <= s <= self.speedMidHigh) or (self.speedHighLow <= s <= self.speedHighHigh): return self.colorOrange
        if self.speedVHighLow <= s <= self.speedVHighHigh: return self.colorYellow
        if s > self.speedVHighHigh: return self.colorRed
        return self.colorCyan

    def getRPMColor(self) -> int:
        if self.rpmValue <= self.rpmBlueMax: return self.colorBlue
        if self.rpmValue <= self.rpmCyanMax: return self.colorCyan
        if self.rpmValue <= self.rpmYellowMax: return self.colorYellow
        return self.colorRed

    def getLPHColor(self) -> int:
        if self.lphValue <= self.lphBlueMax: return self.colorBlue
        if self.lphValue <= self.lphCyanMax: return self.colorCyan
        if self.lphValue <= self.lphYellowMax: return self.colorYellow
        return self.colorRed

    @staticmethod
    def formatTimeHMS(totalSeconds: int) -> str:
        hours = totalSeconds // 3600
        minutes = (totalSeconds % 3600) // 60
        seconds = totalSeconds % 60
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

_instance = FionaState()
def get_state() -> FionaState:
    return _instance