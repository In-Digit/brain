# /home/mrak/projects/Python/fiona_brain/services/esp_logger.py
#
# Черный ящик для ESP-роутера.
# Читает UART (/dev/ttyUSB0) в фоне, хранит последние 100 строк.
# Если ESP падает (нет UDP или отвалился порт) — сохраняет эти 100 строк
# в файл data/logs/esp_crash_*.log. Как только ESP оживает — буфер очищается.

import time
import os
import serial
import logging
from collections import deque
from datetime import datetime

import config
from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

class EspLogger(ThreadedPlugin):
    name = "esp_logger"

    def __init__(self):
        super().__init__()
        self.state = get_state()
        self._ser = None
        self._buffer = deque(maxlen=config.ESP_LOG_LINES)
        self._crash_saved = False
        self._last_reconnect_attempt = 0.0
        
        # Убедимся, что папка для логов существует
        os.makedirs(config.LOGS_DIR, exist_ok=True)

    def run(self):
        logger.info(f"EspLogger запущен (порт {config.ESP_LOG_PORT}, {config.ESP_LOG_BAUD} бод).")
        while self.running:
            try:
                self._check_serial()
                self._read_lines()
                self._check_crash()
            except Exception as e:
                logger.error(f"EspLogger ошибка: {e}")
            time.sleep(0.1)

    def stop(self):
        if self._ser and self._ser.is_open:
            try:
                self._ser.close()
            except Exception:
                pass
        super().stop()

    def _check_serial(self):
        """Пытается открыть порт, если он закрыт."""
        if self._ser and self._ser.is_open:
            return
            
        now = time.monotonic()
        # Пытаемся переподключиться не чаще раза в 5 секунд
        if now - self._last_reconnect_attempt < 5.0:
            return
        self._last_reconnect_attempt = now

        try:
            self._ser = serial.Serial(
                port=config.ESP_LOG_PORT,
                baudrate=config.ESP_LOG_BAUD,
                timeout=0.1
            )
            logger.info(f"EspLogger: успешно подключен к {config.ESP_LOG_PORT}")
        except serial.SerialException:
            # Порт занят (VS Code) или не существует. Молчим, чтобы не спамить.
            self._ser = None

    def _read_lines(self):
        """Читает доступные данные из порта и кладет в буфер."""
        if not self._ser or not self._ser.is_open:
            return
            
        try:
            in_waiting = self._ser.in_waiting
            if in_waiting:
                data = self._ser.read(in_waiting)
                text = data.decode('utf-8', errors='replace')
                for line in text.splitlines():
                    if line.strip():
                        self._buffer.append(line)
        except (serial.SerialException, OSError) as e:
            logger.warning(f"EspLogger: потеряна связь с {config.ESP_LOG_PORT}: {e}")
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def _check_crash(self):
        """Проверяет, не упала ли ESP, и сохраняет лог при необходимости."""
        with self.state.lock():
            stale = self.state.stale
            
        # Считаем ESP упавшей, если нет UDP (stale) или отвалился физический порт.
        is_down = stale or (self._ser is None)

        if is_down and not self._crash_saved and len(self._buffer) > 0:
            self._save_crash_log()
            self._crash_saved = True
        elif not is_down and self._crash_saved:
            # ESP восстановилась — готовимся ловить следующее падение
            logger.info("EspLogger: ESP ожила. Буфер очищен для следующего цикла.")
            self._crash_saved = False
            self._buffer.clear()

    def _save_crash_log(self):
        """Сохраняет буфер в файл."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"esp_crash_{timestamp}.log"
        filepath = os.path.join(config.LOGS_DIR, filename)
        
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(f"=== ESP CRASH LOG (Last {len(self._buffer)} lines) ===\n")
                f.write(f"Timestamp: {datetime.now().isoformat()}\n")
                f.write("==================================================\n\n")
                for line in self._buffer:
                    f.write(line + "\n")
            logger.warning(f"EspLogger: ПАДЕНИЕ ESP! Лог сохранен в {filepath}")
        except Exception as e:
            logger.error(f"EspLogger: ошибка сохранения лога: {e}")