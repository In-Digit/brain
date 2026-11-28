# /home/mrak/projects/Python/fiona_brain/hardware/elm327.py
#
# ELM327 (Bluetooth SPP через rfcomm). Используется ТОЛЬКО в fallback.
# В основном режиме ELM держит ESP-роутер, ELM327 на ноуте не создаётся.
#
# Правка после первого запуска: disconnect() обёрнут в try/except OSError —
# self.ser.close() может бросить Input/output error, если SPP-канал
# захвачен другим мастером (ESP). Раньше это пробрасывалось наружу.

import serial
import time
import logging
import subprocess
import os

import config

logger = logging.getLogger(__name__)


class ELM327:
    def __init__(self, port: str = "/dev/rfcomm0", baudrate: int = 38400,
                 timeout: float = 2.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.ser = None

    def _setup_bluetooth(self, force: bool = False) -> bool:
        mac = getattr(config, "BT_MAC", "00:1D:A5:07:05:17")

        if not force and os.path.exists(self.port):
            return True

        logger.info(f"Настройка Bluetooth для {mac} (force={force})...")

        try:
            subprocess.run(["sudo", "rfcomm", "unbind", self.port],
                           capture_output=True, timeout=5)
        except Exception:
            pass

        bt_script = f"disconnect {mac}\nconnect {mac}\nexit\n"
        try:
            subprocess.run(
                ["bluetoothctl"], input=bt_script, text=True,
                capture_output=True, timeout=10
            )
        except Exception as e:
            logger.warning(f"bluetoothctl не ответил: {e}")

        time.sleep(0.5)

        try:
            res = subprocess.run(
                ["sudo", "rfcomm", "bind", self.port, mac, "1"],
                capture_output=True, text=True, timeout=5
            )
            if res.returncode != 0:
                logger.error(f"Ошибка rfcomm bind: {res.stderr}")
                return False
        except Exception as e:
            logger.error(f"Ошибка вызова rfcomm: {e}")
            return False

        time.sleep(0.5)
        return os.path.exists(self.port)

    def connect(self) -> bool:
        if not self._setup_bluetooth(force=False):
            logger.error("Не удалось подготовить порт ELM327.")
            return False

        try:
            self.ser = serial.Serial(
                port=self.port, baudrate=self.baudrate,
                bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.timeout, write_timeout=self.timeout,
                rtscts=False, dsrdtr=False,
            )
            logger.info(f"Порт {self.port} успешно открыт на {self.baudrate} бод.")
            return True
        except serial.SerialException as e:
            logger.error(f"Ошибка открытия порта {self.port}: {e}")
            return False

    def reconnect(self) -> bool:
        logger.warning("ELM327: Попытка переподключения...")
        self.disconnect()
        time.sleep(1.0)

        if not self._setup_bluetooth(force=True):
            logger.error("ELM327: Не удалось пересоздать порт.")
            return False

        if not self.connect():
            return False

        if not self.initialize():
            logger.error("ELM327: Инициализация не удалась.")
            return False

        if not self.test_connection():
            logger.error("ELM327: Не отвечает на ATRV.")
            return False

        logger.info("ELM327: Успешно переподключен.")
        return True

    def disconnect(self):
        """Правка: close() обёрнут в try/except OSError."""
        if self.ser and self.ser.is_open:
            try:
                self.ser.close()
            except OSError as e:
                logger.warning(f"ELM327: ошибка закрытия порта: {e}")
            self.ser = None
            logger.info("Порт закрыт.")

    def send_command(self, cmd: str, wait_prompt: bool = True,
                     timeout: float = None) -> str:
        if not self.ser or not self.ser.is_open:
            return ""

        if timeout is None:
            timeout = self.timeout

        try:
            self.ser.reset_input_buffer()
            time.sleep(0.05)
            self.ser.write(f"{cmd}\r".encode("ascii"))
        except serial.SerialException as e:
            logger.error(f"Ошибка записи в ELM327: {e}")
            return ""

        start_time = time.monotonic()
        response = b""

        while (time.monotonic() - start_time) < timeout:
            try:
                if self.ser.in_waiting:
                    chunk = self.ser.read(self.ser.in_waiting)
                    response += chunk
                    if wait_prompt and b">" in response:
                        break
                else:
                    time.sleep(0.01)
            except serial.SerialException as e:
                logger.error(f"Ошибка чтения из ELM327: {e}")
                return ""

        raw_str = response.decode("ascii", errors="ignore")
        return self._clean_response(raw_str, cmd)

    def _clean_response(self, raw: str, cmd: str) -> str:
        clean = raw.replace("\r", "").replace("\n", "").replace(">", "")
        if clean.upper().startswith(cmd.upper()):
            clean = clean[len(cmd):]
        clean = clean.replace(" ", "").strip()
        return clean

    def initialize(self) -> bool:
        res = self.send_command("ATZ", timeout=4.0)
        if "ELM327" not in res:
            res = self.send_command("ATZ", timeout=4.0)
            if "ELM327" not in res:
                return False
        self.send_command("ATE0")
        time.sleep(0.1)
        self.send_command("ATS0")
        time.sleep(0.1)
        self.send_command("ATL0")
        time.sleep(0.1)
        self.send_command("ATSP0")
        time.sleep(0.1)
        return True

    def test_connection(self) -> bool:
        res = self.send_command("ATRV", timeout=1.5)
        if res and ("V" in res or "." in res):
            return True
        return False