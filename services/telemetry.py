# /home/mrak/projects/Python/fiona_brain/services/telemetry.py
#
# Мост в LIVI (Socket.IO).
#
# ПРАВКА: В поле ambientC теперь отправляется температура ОЖ (tempValue),
# так как LIVI (Android Auto) не поддерживает проброс coolantC в интерфейс.
# Поле coolantC оставлено для совместимости (если LIVI обновят).

import time
import logging
import socketio

import config
from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

LIVI_URL = "http://127.0.0.1:4000"
SEND_INTERVAL_SEC = 0.1        # 10 Гц
RECONNECT_INTERVAL_SEC = 5.0


class TelemetrySender(ThreadedPlugin):
    name = "telemetry"

    def __init__(self):
        super().__init__()
        self.state = get_state()
        self.sio = socketio.Client(logger=False, engineio_logger=False)
        self._last_send_time = 0.0
        self._last_connect_attempt = 0.0
        self._register_events()

    def _register_events(self):
        @self.sio.event
        def connect():
            logger.info("Telemetry: подключено к LIVI (Socket.IO)")

        @self.sio.event
        def connect_error(data):
            logger.warning(f"Telemetry: ошибка подключения к LIVI: {data}")

        @self.sio.event
        def disconnect():
            logger.info("Telemetry: отключено от LIVI")

    def run(self):
        logger.info("TelemetrySender запущен.")
        while self.running:
            try:
                now = time.monotonic()

                if not self.sio.connected:
                    if now - self._last_connect_attempt >= RECONNECT_INTERVAL_SEC:
                        self._last_connect_attempt = now
                        try:
                            self.sio.connect(LIVI_URL, wait_timeout=2)
                        except Exception as e:
                            logger.debug(f"Telemetry: connect failed: {e}")
                else:
                    if now - self._last_send_time >= SEND_INTERVAL_SEC:
                        self._last_send_time = now
                        self._send_payload()
            except Exception as e:
                logger.warning(f"Telemetry: ошибка в цикле: {e}")
                try:
                    if self.sio.connected:
                        self.sio.disconnect()
                except Exception:
                    pass
            time.sleep(0.05)

    def _send_payload(self):
        with self.state.lock():
            temp_c = float(self.state.tempValue)
            payload = {
                "ts": int(time.time() * 1000),
                "rpm": int(self.state.rpmValue),
                "speedKph": float(self.state.speedValue),
                
                # ПРАВКА: Дублируем ОЖ в ambientC для отображения в Android Auto
                "ambientC": temp_c, 
                "coolantC": temp_c,
                
                "voltage": float(self.state.batValue),
                "maf": float(self.state.mafValue),
                "fuelPct": round(self.state.fuelValue / config.USEFUL_TANK_LITERS * 100.0, 1),
                "rangeKm": int(self.state.rangeValue),
                "odometerKm": int(self.state.odoKm),
                "fuelRateLph": float(self.state.lphValue),
                "gear": int(self.state.current_gear),
                "gear_conf": float(self.state.gear_confidence),
            }
        self.sio.emit("telemetry:push", payload)

    def stop(self):
        if self.sio.connected:
            try:
                self.sio.disconnect()
            except Exception:
                pass
        super().stop()