# /home/mrak/projects/Python/fiona_brain/core/engine.py
#
# DataEngine — опрос ELM327 в FALLBACK. В основном режиме не создаётся
# (SourceManager активирует только при отсутствии Fiona-net).
#
# Эталон — C-прошивка (data_engine.cpp + fuel_counter.c). Контракт:
#   - Интервалы PID: 0110/010D/010C/0105/ATRV = 300/300/500/15000/15000 мс.
#   - Выбор PID: «гарантия MAF» (если 0110 просрочен — он), иначе max elapsed.
#   - НЕ сглаживает. Пишет в state.speedRaw/rpmRaw/mafValue/tempValue/batValue.
#     Сглаживание — единственный источник — services/smoothing.py.
#   - Накапливает виртуальные монотонные счётчики (как fuel_counter.c):
#       fuel_consumed_ml += lph × 1000/3600 × dt   (lph = maf × 0.32653)
#       distance_m       += speed / 3.6 × dt
#     С защитами: MIN_DT=100, MAX_DT=5000, STALE_DATA=5000.
#   - Обновляет state.lastElmUpdate при любом ответе ELM.

import time
import logging

import config
from core.state import get_state
from hardware.parser import FordFocus2001Parser

logger = logging.getLogger(__name__)

# Интервалы PID (C-эталон, не менять без причины)
PID_INTERVALS_MS = {
    "0110": 300,    # MAF
    "010D": 300,    # Speed
    "010C": 500,    # RPM
    "0105": 15000,  # Coolant
    "ATRV": 15000,  # Voltage
}

# Интеграция (C-эталон fuel_counter.c)
MAF_TO_LPH = 0.32653
MIN_DT_MS = 100
MAX_DT_MS = 5000
STALE_DATA_MS = 5000


class DataEngine:
    def __init__(self, elm):
        self.elm = elm
        self.state = get_state()

        # Очередь PID'ов
        self.pids = {
            pid: {"interval": interval_ms, "last_req": 0.0}
            for pid, interval_ms in PID_INTERVALS_MS.items()
        }

        # Для интеграции счётчиков
        self._last_integration_ms = 0

    def process(self):
        """Вызывается из elm_worker раз в ~50 мс. Один такт опроса + интеграция."""
        now_ms = time.monotonic() * 1000.0

        # --- 1. Выбор PID: «гарантия MAF» + max elapsed ---
        best_pid = None

        # Гарантия MAF
        maf_elapsed = now_ms - self.pids["0110"]["last_req"]
        if maf_elapsed >= self.pids["0110"]["interval"]:
            best_pid = "0110"
        else:
            max_missed = 0
            for pid, data in self.pids.items():
                if pid == "0110":
                    continue
                elapsed = now_ms - data["last_req"]
                missed = elapsed - data["interval"]
                if missed > max_missed:
                    max_missed = missed
                    best_pid = pid

        if best_pid is None:
            self._integrate_counters(now_ms)
            return

        # --- 2. Обновляем таймер ДО запроса (если ЭБУ спит — перейдём к следующему) ---
        self.pids[best_pid]["last_req"] = now_ms

        # --- 3. Запрос ---
        raw_response = self.elm.send_command(best_pid, timeout=0.5)

        if raw_response:
            with self.state.lock():
                self.state.lastElmUpdate = time.monotonic()

            if "NO DATA" not in raw_response and "SEARCHING" not in raw_response:
                value = FordFocus2001Parser.parse_elm327_response(raw_response, best_pid)

                with self.state.lock():
                    self.state.lastObdUpdate = time.monotonic()
                    self.state.obdConnected = True

                    if best_pid == "0110":
                        self.state.mafValue = round(value, 2)
                        self.state.lphValue = round(value * MAF_TO_LPH, 2)
                    elif best_pid == "010D":
                        self.state.speedRaw = int(value)
                    elif best_pid == "010C":
                        self.state.rpmRaw = int(value)
                    elif best_pid == "0105":
                        self.state.tempValue = int(value)
                    elif best_pid == "ATRV":
                        if 8.0 <= value <= 16.0:
                            self.state.batValue = round(value, 1)

        # --- 4. Интеграция счётчиков (раз в такт) ---
        self._integrate_counters(now_ms)

    def _integrate_counters(self, now_ms: float):
        """
        Накапливает fuel_consumed_ml и distance_m (C-эталон fuel_counter.c).
        Первый такт — инициализация таймера, без интеграции.
        """
        if self._last_integration_ms == 0:
            self._last_integration_ms = now_ms
            return

        dt_ms = now_ms - self._last_integration_ms
        if dt_ms < MIN_DT_MS:
            return
        if dt_ms > MAX_DT_MS:
            # ESP спала/зависла — не интегрируем «задним числом»
            logger.warning(f"engine: dt={dt_ms:.0f} ms too large, skip integration")
            self._last_integration_ms = now_ms
            return

        self._last_integration_ms = now_ms
        dt_sec = dt_ms / 1000.0

        with self.state.lock():
            last_elm = self.state.lastElmUpdate
            stale = (time.monotonic() - last_elm) * 1000.0 > STALE_DATA_MS if last_elm > 0 else True

            if not stale:
                # Топливо: MAF → LPH → mL/s
                if self.state.rpmRaw > 0 and self.state.mafValue > 0:
                    lph = self.state.mafValue * MAF_TO_LPH
                    ml_per_sec = lph * 1000.0 / 3600.0
                    self.state.fuel_consumed_ml += int(ml_per_sec * dt_sec)

                # Пробег: speed → m/s
                if self.state.speedRaw > 0:
                    m_per_sec = self.state.speedRaw / 3.6
                    self.state.distance_m += int(m_per_sec * dt_sec)