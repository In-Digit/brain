# /home/mrak/projects/Python/fiona_brain/services/udp_broadcaster.py
#
# Отправитель 0xAA от ноута: интерпретация для HUD/круглого/LIVI.
# Broadcast раз в 100 мс (10 Гц). Сырьё ESP (биты 0,1,2,3,7,10,11,32,33)
# НЕ шлём — это территория ESP. Шлём только интерпретацию (биты 4,5,6,8,9,12..31).
#
# ВАЖНО про flags (бит 7): семантика ноута ОТЛИЧАЕТСЯ от семантики ESP.
# ESP: 0x01 engine, 0x02 ELM, 0x04 ECU, 0x08 emulation, 0x10 ELM stale.
# Ноут: 0x01 engine, 0x02 calibration active, 0x04 calibration frozen,
#       0x08 fuel calib needed, 0x10 odo calib needed,
#       0x20 fuel exact, 0x40 fuel critical.
# HUD должен различать потоки по src_id (ESP=0x00, ноут=ID_PC=0x01).

import threading
import time
import logging

from core.state import get_state
from core.transport import UDPTransport
from core.protocol import FionaProtocol, ID_PC, ID_BROADCAST

logger = logging.getLogger(__name__)

BROADCAST_INTERVAL_SEC = 0.1   # 10 Гц


class UDPBroadcaster:
    def __init__(self, transport: UDPTransport):
        self.transport = transport
        self.state = get_state()
        self.running = False
        self._thread = None
        self._seq = 0

    def start(self):
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info("UDPBroadcaster запущен (10 Гц).")

    def stop(self):
        self.running = False
        if self._thread:
            self._thread.join(timeout=1.0)
        logger.info("UDPBroadcaster остановлен.")

    def _run_loop(self):
        last_send = 0.0
        while self.running:
            now = time.monotonic()
            if now - last_send >= BROADCAST_INTERVAL_SEC:
                last_send = now
                try:
                    self._send_stream()
                except Exception as e:
                    logger.error(f"UDPBroadcaster: ошибка отправки: {e}")
            time.sleep(0.02)

    def _send_stream(self):
        self._seq = (self._seq + 1) & 0xFF

        with self.state.lock():
            flags = 0
            if self.state.rpmValue > 100: flags |= 0x01
            if self.state.calibration_active: flags |= 0x02
            if self.state.calibration_frozen: flags |= 0x04
            if self.state.fuel_calib_needed: flags |= 0x08
            if self.state.odo_calib_needed: flags |= 0x10
            if self.state.fuel_exact: flags |= 0x20
            if self.state.is_fuel_critical(): flags |= 0x40

            data = {
                "fuel": int(round(self.state.fuelValue)),
                "range_km": int(self.state.rangeValue),
                "odo_km": int(self.state.odoKm),
                "drive_mode": int(self.state.drive_mode),
                "driving_style": int(self.state.driving_style),
                "nav_arrow": int(self.state.nav_arrow),

                "climate_cabin_temp": float(self.state.climate_cabin_temp),
                "climate_humidity": float(self.state.climate_humidity),
                "climate_ntc_outside": float(self.state.climate_ntc_outside),
                "climate_ntc_driver_feet": float(self.state.climate_ntc_driver_feet),
                "climate_ntc_outlet": float(self.state.climate_ntc_outlet),
                "climate_flow_angle": int(self.state.climate_flow_angle),
                "climate_temp_angle": int(self.state.climate_temp_angle),
                "climate_target_temp": float(self.state.climate_target_temp),
                "heater_pwm": int(self.state.heater_pwm),
                "climate_auto_mode": int(self.state.climate_auto_mode),
                "climate_preset": int(self.state.climate_preset),
                "climate_inlet_relay": int(self.state.climate_inlet_relay),

                "fuel_price": float(self.state.fuel_price),
                "trip_distance_m": int(self.state.trip_distance_m),
                "trip_fuel_liters": float(self.state.trip_fuel_liters),

                "volume": int(self.state.volume),
                "display_mode": int(self.state.display_mode),
                "ambient_light_pct": int(self.state.ambient_light_pct),
                "current_gear": int(self.state.current_gear),
            }

        packet = FionaProtocol.pack_stream(
            data, self._seq, src_id=ID_PC, dst_id=ID_BROADCAST
        )
        self.transport.send_broadcast(packet)