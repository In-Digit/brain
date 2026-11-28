# /home/mrak/projects/Python/fiona_brain/services/udp_listener.py
#
# ПРАВКА: Новый парсер ESP (52 байта). Все поля проверяются на None.
# Если None, в state не пишем (оставляем последнее известное).
# Мапим климат и передачу напрямую.

import threading
import time
import logging

import config
from core.state import get_state
from core.transport import UDPTransport
from core.protocol import (
    FionaProtocol, MAGIC_STREAM, MAGIC_MODULE, MAGIC_CMD
)

logger = logging.getLogger(__name__)

class UDPListener:
    def __init__(self, transport: UDPTransport):
        self.transport = transport
        self.state = get_state()
        self.running = False
        self._thread = None
        with self.state.lock():
            self._last_esp_fuel_ml = self.state.last_esp_fuel_ml
            self._last_esp_distance_m = self.state.last_esp_distance_m
        self._reboot_logged_this_packet = False
        self._last_wrong_ip_log = 0.0

    def start(self):
        if self.running: return
        self.running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info("UDPListener запущен.")

    def stop(self):
        self.running = False
        if self._thread: self._thread.join(timeout=1.0)
        logger.info("UDPListener остановлен.")

    def _run_loop(self):
        last_stale_check = 0.0
        while self.running:
            try:
                result = self.transport.recv()
                if result is not None:
                    self._process_packet(*result)
                else:
                    time.sleep(0.005)
                now = time.monotonic()
                if now - last_stale_check >= 0.5:
                    last_stale_check = now
                    self._update_stale(now)
            except Exception as e:
                logger.error(f"UDPListener: ошибка: {e}")
                time.sleep(0.1)

    def _process_packet(self, data: bytes, addr: tuple):
        if not data: return
        magic, src_ip = data[0], addr[0]
        if magic == MAGIC_STREAM: self._handle_stream(data, src_ip)
        elif magic == MAGIC_MODULE: self._handle_module_data(data, src_ip)
        elif magic == MAGIC_CMD: self._handle_command(data, src_ip)

    def _handle_stream(self, data: bytes, src_ip: str):
        if src_ip != config.ESP_IP:
            now = time.monotonic()
            if now - self._last_wrong_ip_log > 10.0:
                logger.warning(f"Пакет 0xAA от неожиданного IP: {src_ip} (ожидался {config.ESP_IP})")
                self._last_wrong_ip_log = now
            return

        src_id, seq, fields = FionaProtocol.unpack_stream(data)
        if not fields: return

        now = time.monotonic()
        self._reboot_logged_this_packet = False

        with self.state.lock():
            self.state.last_esp_packet_time = now
            self.state.stale = False
            self.state.last_esp_seq = seq
            if not self.state.fallback_active:
                self.state.data_source = "esp"
            self.state.last_esp_fields = dict(fields)

            new_uptime = int(fields.get("timestamp", 0))
            if new_uptime < self.state.last_esp_uptime:
                self._log_reboot("timestamp уменьшился")
            self.state.last_esp_uptime = new_uptime

            if "flags" in fields:
                flags = int(fields["flags"])
                self.state.last_esp_flags = flags
                self.state.emulation_mode = bool(flags & 0x08)

            # --- Сырые поля ---
            if fields.get("rpm") is not None: self.state.rpmRaw = fields["rpm"]
            if fields.get("speed") is not None: self.state.speedRaw = fields["speed"]
            if fields.get("coolant") is not None: self.state.tempValue = fields["coolant"]
            if fields.get("voltage") is not None: self.state.batValue = fields["voltage"]
            if fields.get("maf") is not None: self.state.mafValue = fields["maf"]
            if fields.get("gear") is not None: self.state.current_gear = fields["gear"]
            if fields.get("gear_confidence") is not None: self.state.gear_confidence = fields["gear_confidence"] / 100.0

            # --- Расход ---
            if fields.get("fuel_rate_lph") is not None:
                self.state.lphValue = fields["fuel_rate_lph"]
            elif fields.get("maf") is not None:
                self.state.lphValue = round(self.state.mafValue * 0.32653, 2)
            
            if fields.get("fuel_l100_window") is not None:
                self.state.fuel_l100_window = fields["fuel_l100_window"]
            if fields.get("fuel_l100_avg") is not None:
                self.state.lastAvgL100km = fields["fuel_l100_avg"]

            # --- Климат ---
            if fields.get("temp_cabin") is not None: self.state.climate_cabin_temp = fields["temp_cabin"]
            if fields.get("hum_cabin") is not None: self.state.climate_humidity = fields["hum_cabin"]
            if fields.get("temp_outside") is not None: self.state.climate_ntc_outside = fields["temp_outside"]
            if fields.get("hum_outside") is not None: self.state.climate_humidity_outside = fields["hum_outside"]
            if fields.get("temp_glass") is not None: self.state.climate_ntc_glass = fields["temp_glass"]
            if fields.get("condensation") is not None: self.state.condensation = fields["condensation"]

            self._accumulate_counters(fields)

    def _accumulate_counters(self, fields: dict):
        if self.state.fallback_just_ended:
            if "fuel_consumed_ml" in fields:
                self._last_esp_fuel_ml = fields["fuel_consumed_ml"]
                self.state.last_esp_fuel_ml = fields["fuel_consumed_ml"]
            if "distance_m" in fields:
                self._last_esp_distance_m = fields["distance_m"]
                self.state.last_esp_distance_m = fields["distance_m"]
            self.state.fallback_just_ended = False
            return

        if "fuel_consumed_ml" in fields:
            new_fuel = fields["fuel_consumed_ml"]
            delta = new_fuel - self._last_esp_fuel_ml
            if delta < 0:
                self._log_reboot("fuel_consumed_ml уменьшился")
                delta = 0
            self.state.fuel_consumed_ml += delta
            self.state.last_esp_fuel_ml = new_fuel
            self._last_esp_fuel_ml = new_fuel

        if "distance_m" in fields:
            new_dist = fields["distance_m"]
            delta = new_dist - self._last_esp_distance_m
            if delta < 0:
                self._log_reboot("distance_m уменьшился")
                delta = 0
            self.state.distance_m += delta
            self.state.last_esp_distance_m = new_dist
            self._last_esp_distance_m = new_dist

    def _log_reboot(self, reason: str):
        if not self._reboot_logged_this_packet:
            logger.warning(f"ESP reboot: {reason}.")
            self.state.esp_reboot_pending = True
            self._reboot_logged_this_packet = True

    def _handle_module_data(self, data: bytes, src_ip: str):
        src_id, seq, fields = FionaProtocol.unpack_module_data(data)
        if fields: logger.debug(f"0xDD от {src_id}: {fields}")

    def _handle_command(self, data: bytes, src_ip: str):
        cmd_id, seq, payload = FionaProtocol.unpack_command(data)
        if cmd_id: logger.debug(f"0xBB cmd 0x{cmd_id:02X}")

    def _update_stale(self, now: float):
        with self.state.lock():
            if self.state.last_esp_packet_time == 0: return
            if now - self.state.last_esp_packet_time > config.STALE_TIMEOUT_SEC:
                if not self.state.stale:
                    logger.warning(f"STALE: 0xAA не было {config.STALE_TIMEOUT_SEC} сек")
                self.state.stale = True