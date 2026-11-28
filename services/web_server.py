# /home/mrak/projects/Python/fiona_brain/services/web_server.py
#
# HTTP-ЧЕРНОВИК веб-API. Эндпоинты:
#   GET  /api/telemetry   — базовая телеметрия
#   GET  /api/plugins     — статусы плагинов
#   GET  /api/status      — data_source, stale, счётчики, fuel_exact
#   GET  /api/state       — сырые ключевые поля state
#   GET  /api/esp         — ПРАВКА: сырой стрим ESP (маска, поля, flags)
#   POST /api/refuel      — заправка
#   POST /api/set_fuel    — ручная установка остатка
#   POST /api/calib       — {action: "toggle_freeze"|"cancel"}

import http.server
import socketserver
import json
import threading
import time
import logging
from functools import partial

import config
from core.state import get_state
from core.plugin_base import PluginBase

logger = logging.getLogger(__name__)

WEB_PORT = 8000   # временный, до ТЗ Алексея


class WebRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, fuel_manager=None, storage=None, registry=None, **kwargs):
        self.fuel_manager = fuel_manager
        self.storage = storage
        self.registry = registry
        super().__init__(*args, directory=config.WEB_DIR, **kwargs)

    def do_GET(self):
        if self.path == "/api/telemetry":
            self._handle_telemetry()
        elif self.path == "/api/plugins":
            self._handle_plugins()
        elif self.path == "/api/status":
            self._handle_status()
        elif self.path == "/api/state":
            self._handle_state()
        elif self.path == "/api/esp":
            self._handle_esp()
        else:
            super().do_GET()

    def do_POST(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(content_length) if content_length else b""
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            self._send_json({"status": "error", "message": "Invalid JSON"}, 400)
            return

        if self.path == "/api/refuel":
            self._handle_refuel(data)
        elif self.path == "/api/set_fuel":
            self._handle_set_fuel(data)
        elif self.path == "/api/calib":
            self._handle_calib(data)
        else:
            self._send_json({"status": "error", "message": "Unknown endpoint"}, 404)

    def _handle_telemetry(self):
        state = get_state()
        with state.lock():
            data = {
                "rpm": int(state.rpmValue),
                "speed": int(state.speedValue),
                "coolant": int(state.tempValue),
                "voltage": round(state.batValue, 1),
                "fuel_liters": round(state.fuelValue, 2),
                "range_km": int(state.rangeValue),
                "lph": round(state.lphValue, 2),
                "odo_km": round(state.odoKm, 1),
                "odo_miles": round(state.odoMiles, 1),
                "gear": int(state.current_gear),
                "gear_conf": round(state.gear_confidence, 2),
                "drive_mode": int(state.drive_mode),
                "driving_style": int(state.driving_style),
                "fuel_exact": state.fuel_exact,
                "fuel_critical": state.is_fuel_critical(),
                "fuel_deficit_l": round(state.fuel_deficit_l, 2),
                "emulation_mode": state.emulation_mode,
                "stale": state.stale,
                "data_source": state.data_source,
            }
        self._send_json(data)

    def _handle_plugins(self):
        if self.registry is None:
            self._send_json({"plugins": []})
            return
        self._send_json({"plugins": self.registry.status()})

    def _handle_status(self):
        state = get_state()
        with state.lock():
            data = {
                "data_source": state.data_source,
                "fallback_active": state.fallback_active,
                "emulation_mode": state.emulation_mode,
                "stale": state.stale,
                "network_status": state.network_status,
                "net_ip": state.net_ip,
                "last_esp_packet_time": state.last_esp_packet_time,
                "last_esp_uptime": state.last_esp_uptime,
                "fuel_consumed_ml": state.fuel_consumed_ml,
                "distance_m": state.distance_m,
                "last_esp_fuel_ml": state.last_esp_fuel_ml,
                "last_esp_distance_m": state.last_esp_distance_m,
                "fuel_exact": state.fuel_exact,
                "fuel_calib_needed": state.fuel_calib_needed,
                "calibration_active": state.calibration_active,
                "calibration_frozen": state.calibration_frozen,
            }
        self._send_json(data)

    def _handle_state(self):
        state = get_state()
        with state.lock():
            data = {
                "fuelValue": state.fuelValue,
                "odoKm": state.odoKm,
                "odoMiles": state.odoMiles,
                "odo_offset_km": state.odo_offset_km,
                "fuel_consumed_ml": state.fuel_consumed_ml,
                "distance_m": state.distance_m,
                "last_esp_fuel_ml": state.last_esp_fuel_ml,
                "last_esp_distance_m": state.last_esp_distance_m,
                "fuel_consumed_ml_at_start": state.fuel_consumed_ml_at_start,
                "fuel_consumed_ml_at_detection": state.fuel_consumed_ml_at_detection,
                "fuel_exact": state.fuel_exact,
                "fuel_deficit_l": state.fuel_deficit_l,
                "current_fuel_calibration": state.current_fuel_calibration,
                "calibration_active": state.calibration_active,
                "calibration_frozen": state.calibration_frozen,
                "calculatedFuelSinceLastFull": state.calculatedFuelSinceLastFull,
                "totalRefueledSinceLastFull": state.totalRefueledSinceLastFull,
            }
        self._send_json(data)

    def _handle_esp(self):
        """Сырой стрим ESP: что реально пришло в последнем 0xAA."""
        state = get_state()
        now = time.monotonic()
        with state.lock():
            sec_ago = (now - state.last_esp_packet_time) if state.last_esp_packet_time > 0 else None
            data = {
                "stale": state.stale,
                "data_source": state.data_source,
                "sec_since_last_packet": round(sec_ago, 2) if sec_ago is not None else None,
                "last_esp_seq": state.last_esp_seq,
                "last_esp_uptime_sec": state.last_esp_uptime,
                "emulation_mode": state.emulation_mode,
                "last_esp_flags_hex": f"0x{state.last_esp_flags:02X}",
                "last_esp_flags_bin": f"0b{state.last_esp_flags:08b}",
                "last_esp_fields": state.last_esp_fields,
                "speedRaw": state.speedRaw,
                "rpmRaw": state.rpmRaw,
                "tempValue": state.tempValue,
                "batValue": round(state.batValue, 1),
                "mafValue": round(state.mafValue, 2),
                "fuel_consumed_ml_virtual": state.fuel_consumed_ml,
                "distance_m_virtual": state.distance_m,
                "last_esp_fuel_ml": state.last_esp_fuel_ml,
                "last_esp_distance_m": state.last_esp_distance_m,
            }
        self._send_json(data)

    def _handle_refuel(self, data):
        try:
            liters = float(data.get("liters", 0))
            is_full = bool(data.get("is_full", False))
            odo_miles = float(data.get("odo_miles", 0))
            price = float(data.get("price", 0.0))
            alias = str(data.get("alias", "default"))
        except (ValueError, TypeError):
            self._send_json({"status": "error", "message": "Bad params"}, 400)
            return

        if liters <= 0:
            self._send_json({"status": "error", "message": "liters must be > 0"}, 400)
            return
        if odo_miles <= 0:
            self._send_json({"status": "error", "message": "odo_miles must be > 0"}, 400)
            return
        if self.fuel_manager is None:
            self._send_json({"status": "error", "message": "fuel_manager missing"}, 500)
            return

        self.fuel_manager.handle_refuel(liters, is_full, odo_miles, price, alias)
        if self.storage is not None:
            self.storage.request_save()
        self._send_json({"status": "ok",
                         "message": f"Заправка {liters:.1f} л ({alias}) обработана"})

    def _handle_set_fuel(self, data):
        try:
            liters = float(data.get("liters", -1))
        except (ValueError, TypeError):
            self._send_json({"status": "error", "message": "Bad liters"}, 400)
            return
        if liters < 0:
            self._send_json({"status": "error", "message": "liters must be >= 0"}, 400)
            return
        if self.fuel_manager is None:
            self._send_json({"status": "error", "message": "fuel_manager missing"}, 500)
            return
        self.fuel_manager.set_fuel_level_direct(liters)
        if self.storage is not None:
            self.storage.request_save()
        self._send_json({"status": "ok", "message": f"Остаток установлен: {liters:.1f} л"})

    def _handle_calib(self, data):
        action = data.get("action")
        state = get_state()
        if action == "toggle_freeze":
            with state.lock():
                state.calibration_frozen = not state.calibration_frozen
                frozen = state.calibration_frozen
            self._send_json({"status": "ok", "frozen": frozen})
        elif action == "cancel":
            if self.fuel_manager is not None:
                self.fuel_manager.cancel_calibration()
            self._send_json({"status": "ok", "message": "Калибровка отменена"})
        else:
            self._send_json({"status": "error", "message": "Unknown action"}, 400)

    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class WebServer(PluginBase):
    name = "web_server"

    def __init__(self, fuel_manager=None, storage=None, registry=None):
        super().__init__()
        self.fuel_manager = fuel_manager
        self.storage = storage
        self.registry = registry
        self._server = None
        self._thread = None

    def start(self):
        if self.is_alive():
            return
        try:
            handler = partial(WebRequestHandler,
                              fuel_manager=self.fuel_manager,
                              storage=self.storage,
                              registry=self.registry)
            self._server = ReusableTCPServer(("", WEB_PORT), handler)
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                daemon=True,
                name="plugin-web_server",
            )
            self._thread.start()
            self.running = True
            self._start_time = time.monotonic()
            logger.info(f"WebServer (HTTP-черновик) запущен на :{WEB_PORT}")
        except OSError as e:
            logger.error(f"WebServer: не удалось занять порт {WEB_PORT}: {e}")
            self.running = False

    def stop(self):
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.running = False
        logger.info("WebServer остановлен.")

    def is_alive(self) -> bool:
        return (self._thread is not None and self._thread.is_alive())