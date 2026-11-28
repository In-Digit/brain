# /home/mrak/projects/Python/fiona_brain/services/udp_server.py

import socket
import threading
import time
import logging
from core.state import get_state
from core.protocol import (
    FionaProtocol, MAGIC_STREAM, MAGIC_MODULE, MAGIC_CMD,
    ID_PC, ID_BROADCAST, ID_HUD, ID_UNDERHOOD, ID_CABIN
)
import config

logger = logging.getLogger(__name__)

PORT_LISTEN = 5000
PORT_BROADCAST = 5000

class UDPServer:
    def __init__(self, fuel_manager=None): # Принимаем fuel_manager для обработки команд
        self.state = get_state()
        self.fuel_manager = fuel_manager
        self.running = False
        self._thread = None
        self._seq = 0

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, 'SO_REUSEPORT'):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.bind(('', PORT_LISTEN))
        self.sock.setblocking(False)

    def start(self):
        if self.running: return
        self.running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info(f"UDP-сервер запущен на порту {PORT_LISTEN}")

    def stop(self):
        self.running = False
        if self._thread:
            self._thread.join(timeout=1.0)
        self.sock.close()
        logger.info("UDP-сервер остановлен.")

    def _run_loop(self):
        last_stream_time = 0.0
        while self.running:
            try:
                try:
                    data, addr = self.sock.recvfrom(1024)
                    self._process_incoming_packet(data, addr)
                except BlockingIOError:
                    pass

                now = time.monotonic()
                if now - last_stream_time >= 0.1:
                    last_stream_time = now
                    self._send_stream()
            except Exception as e:
                logger.error(f"Ошибка в UDP-цикле: {e}")
                time.sleep(0.1)

    def _process_incoming_packet(self, data: bytes, addr: tuple):
        if not data: return
        magic = data[0]

        # 1. ДАННЫЕ ОТ МОДУЛЕЙ (0xDD)
        if magic == MAGIC_MODULE:
            src_id, seq, parsed_data = FionaProtocol.unpack_module_data(data)
            if src_id > 0 and parsed_data:
                with self.state.lock():
                    if src_id == ID_HUD:
                        if "ambient_light_raw" in parsed_data: self.state.ambient_light_raw = parsed_data["ambient_light_raw"]
                        if "ambient_light_pct" in parsed_data: self.state.ambient_light_pct = parsed_data["ambient_light_pct"]
                        if "display_mode" in parsed_data: self.state.display_mode = parsed_data["display_mode"]

                    elif src_id == ID_UNDERHOOD:
                        if "rad_temp" in parsed_data: self.state.climate_ntc_outlet = parsed_data["rad_temp"]
                        if "outside_temp" in parsed_data: self.state.climate_ntc_outside = parsed_data["outside_temp"]
                        if "fan1_pwm" in parsed_data: self.state.heater_pwm = parsed_data["fan1_pwm"]

                    elif src_id == ID_CABIN:
                        if "cabin_temp" in parsed_data: self.state.climate_cabin_temp = parsed_data["cabin_temp"]
                        if "humidity" in parsed_data: self.state.climate_humidity = parsed_data["humidity"]
                        if "door_bits" in parsed_data: self.state.door_bits = parsed_data["door_bits"]

        # 2. КОМАНДЫ ОТ HUD (0xBB)
        elif magic == MAGIC_CMD:
            cmd_id, seq, payload = FionaProtocol.unpack_command(data)
            if cmd_id == 0: return # Ошибка парсинга

            # Обработка команд (сначала обновляем FionaState)
            with self.state.lock():
                if cmd_id == 0x41 and len(payload) >= 1: # Установка темп.
                    self.state.climate_target_temp = float(payload[0])
                elif cmd_id == 0x42 and len(payload) >= 1: # Авто-режим
                    self.state.climate_auto_mode = payload[0]
                elif cmd_id == 0x44 and len(payload) >= 1: # ШИМ вентилятора
                    self.state.heater_pwm = payload[0]
                elif cmd_id == 0x45 and len(payload) >= 1: # Угол потока
                    self.state.climate_flow_angle = payload[0]
                elif cmd_id == 0x46 and len(payload) >= 1: # Угол температуры
                    self.state.climate_temp_angle = payload[0]
                elif cmd_id == 0x55 and len(payload) >= 1: # Громкость
                    self.state.volume = payload[0]

            # Команды топлива отправляем в FuelManager (вне state.lock)
            if cmd_id in [0x50, 0x51, 0x53, 0x54] and self.fuel_manager:
                self._handle_fuel_commands(cmd_id, payload)

    def _handle_fuel_commands(self, cmd_id, payload):
        """
        Обработка команд заправки от HUD.
        Форматы payload:
        0x50 (Заправка): [liters_x10_L, liters_x10_H, price_x100_L, price_x100_H, is_full]
        0x51 (Одометр полный): [odo_km_L, odo_km_H, odo_km_...]
        0x53 (Уровень топлива): [fuel_level_x10_L, fuel_level_x10_H]
        0x54 (Одометр): [odo_km_L, odo_km_H, ...]
        """
        logger.info(f"Получена топливная команда 0x{cmd_id:02X} от HUD (длина: {len(payload)})")

        if cmd_id == 0x50 and len(payload) >= 5:
            # Распаковка: литры * 10 (uint16), цена * 100 (uint16), полный бак (uint8)
            liters = (payload[0] | (payload[1] << 8)) / 10.0
            price = (payload[2] | (payload[3] << 8)) / 100.0
            is_full = bool(payload[4])

            # Вызываем метод FuelManager (пробег берем из state)
            self.fuel_manager.handle_refuel(liters, is_full, self.state.odoMiles, price, "HUD_Refuel")

        elif cmd_id == 0x53 and len(payload) >= 2:
            # Ручная установка топлива
            level_liters = (payload[0] | (payload[1] << 8)) / 10.0
            self.fuel_manager.set_fuel_level_direct(level_liters)

        # TODO: Добавить обработку 0x51 и 0x54 (установка одометра),
        # когда определим точный формат и логику сохранения.

    def _send_stream(self):
        self._seq = (self._seq + 1) & 0xFF

        with self.state.lock():
            # Формируем битовую маску состояния
            flags = 0
            if self.state.rpmValue > 500: flags |= (1 << 0) # Двигатель
            if self.state.calibration_active: flags |= (1 << 1) # Калибровка активна
            if self.state.calibration_frozen: flags |= (1 << 2) # Калибровка заморожена
            if self.state.fuel_calib_needed: flags |= (1 << 3) # Нужна калибровка топлива
            if self.state.odo_calib_needed: flags |= (1 << 4) # Нужна калибровка одометра

            # Собираем словарь со всеми полями, которые есть в STREAM_MAP
            data_to_send = {
                "rpm": self.state.rpmValue,
                "speed": self.state.speedValue,
                "coolant": self.state.tempValue,
                "voltage": self.state.batValue,
                "fuel": self.state.fuelValue,
                "range_km": self.state.rangeValue,
                "odo_km": self.state.odoKm,
                "flags": flags,
                "drive_mode": self.state.drive_mode,
                "driving_style": self.state.driving_style,
                "maf": self.state.mafValue,
                "timestamp": int(time.time()),

                # Новые поля
                "nav_arrow": self.state.nav_arrow,
                "climate_cabin_temp": self.state.climate_cabin_temp,
                "climate_humidity": self.state.climate_humidity,
                "climate_ntc_outside": self.state.climate_ntc_outside,
                "climate_ntc_driver_feet": self.state.climate_ntc_driver_feet,
                "climate_ntc_outlet": self.state.climate_ntc_outlet,
                "climate_flow_angle": self.state.climate_flow_angle,
                "climate_temp_angle": self.state.climate_temp_angle,
                "climate_target_temp": self.state.climate_target_temp,
                "heater_pwm": self.state.heater_pwm,
                "climate_auto_mode": self.state.climate_auto_mode,
                "climate_preset": self.state.climate_preset,
                "climate_inlet_relay": self.state.climate_inlet_relay,
                "fuel_price": self.state.fuel_price,
                "trip_distance_m": self.state.trip_distance_m,
                "trip_fuel_liters": self.state.trip_fuel_liters,
                "volume": self.state.volume,
                "display_mode": self.state.display_mode,
                "ambient_light_pct": self.state.ambient_light_pct,

                # Трансмиссия
                "current_gear": self.state.current_gear,
            }

        packet = FionaProtocol.pack_stream(data_to_send, self._seq)
        try:
            self.sock.sendto(packet, ('255.255.255.255', PORT_BROADCAST))
        except Exception:
            pass
