# /home/mrak/projects/Python/fiona_brain/services/source_manager.py
#
# Оркестратор режимов (основной UDP / fallback ELM).
# 
# ПРАВКА: Так как NetworkSetup отключен, network_status всегда 0.
# Теперь "жизнь сети" определяется по наличию UDP-пакетов от ESP.
# Если пакеты приходят (last_esp_packet_time недавно) — сеть жива.
# Если пакетов нет > 10 секунд — сеть считается мертвой, идем в fallback.

import threading
import time
import logging

import config
from core.state import get_state
from core.plugin_base import ThreadedPlugin

logger = logging.getLogger(__name__)

GRACE_MAX_SEC = 15.0          # ждём первые пакеты при старте
CHECK_INTERVAL_SEC = 1.0
FALLBACK_STABLE_SEC = 60.0    # пакетов нет столько подряд -> fallback
FAILED_BACKOFF_SEC = 90.0
ESP_PACKET_TIMEOUT = 120.0     # если пакетов нет 10 сек, считаем сеть упавшей


class SourceManager(ThreadedPlugin):
    name = "source_manager"

    def __init__(self):
        super().__init__()
        self.state = get_state()

        self._elm = None
        self._engine = None
        self._elm_thread = None
        self._elm_watchdog = None

        self._started_at = None
        self._grace_passed = False
        self._no_net_since = 0.0
        self._last_activate_attempt = 0.0

    def run(self):
        self._started_at = time.monotonic()
        logger.info("SourceManager запущен.")
        while self.running:
            try:
                self._check()
            except Exception as e:
                logger.error(f"SourceManager: ошибка: {e}")
            time.sleep(CHECK_INTERVAL_SEC)

    def stop(self):
        self._deactivate_fallback()
        super().stop()

    def _check(self):
        now = time.monotonic()

        # --- Grace: ждём первые пакеты при старте ---
        if not self._grace_passed:
            if (now - self._started_at) < GRACE_MAX_SEC:
                return
            self._grace_passed = True
            logger.info("Grace period истёк, начинаем мониторинг режима.")

        with self.state.lock():
            fallback = self.state.fallback_active
            last_packet = self.state.last_esp_packet_time
            # Сеть считается живой, если пакеты приходили недавно
            net_ok = (last_packet > 0) and ((now - last_packet) < ESP_PACKET_TIMEOUT)

        # --- Возврат в основной режим ---
        if net_ok and fallback:
            logger.info("Пакеты от ESP пошли → переключаемся в основной режим.")
            self._no_net_since = 0.0
            self._deactivate_fallback()
            return

        # --- Уже в fallback ---
        if fallback:
            return

        # --- Кандидат на fallback: пакетов нет ---
        if not net_ok:
            if self._no_net_since == 0.0:
                self._no_net_since = now
                logger.warning("Пакеты от ESP отсутствуют. Ждём стабилизации...")
                return
            if now - self._no_net_since < FALLBACK_STABLE_SEC:
                return
            if now - self._last_activate_attempt < FAILED_BACKOFF_SEC:
                return
            self._last_activate_attempt = now
            logger.warning(f"ESP не отвечает {now - self._no_net_since:.0f} сек → активируем fallback (ELM).")
            self._activate_fallback()
        else:
            if self._no_net_since != 0.0:
                logger.info("Пакеты от ESP появились — счётчик 'нет сети' сброшен.")
                self._no_net_since = 0.0

    def _activate_fallback(self):
        try:
            from hardware.elm327 import ELM327
            from core.engine import DataEngine
            from services.watchdog import Watchdog

            self._elm = ELM327()
            if not self._elm.connect():
                logger.warning("Fallback: не удалось открыть ELM327.")
                self._elm = None
                return

            if not self._elm.initialize():
                logger.warning("Fallback: ELM327 не инициализировался.")
                self._elm.disconnect()
                self._elm = None
                return

            self._engine = DataEngine(self._elm)
            self._elm_watchdog = Watchdog(self._elm, timeout=10.0)
            self._elm_watchdog.start()

            self._elm_thread = threading.Thread(
                target=self._elm_worker, daemon=True, name="elm_worker"
            )
            self._elm_thread.start()

            with self.state.lock():
                self.state.fallback_active = True
                self.state.data_source = "fallback"

            logger.info("Fallback активирован (ELM327).")
        except Exception as e:
            logger.error(f"Fallback: ошибка активации: {e}")
            self._elm = None
            self._engine = None

    def _deactivate_fallback(self):
        with self.state.lock():
            was_active = self.state.fallback_active
            self.state.fallback_active = False
            if self.state.data_source == "fallback":
                self.state.data_source = "esp"
            self.state.fallback_just_ended = True

        if not was_active and self._elm is None:
            return

        if self._elm_watchdog:
            try:
                self._elm_watchdog.stop()
            except Exception:
                pass
            self._elm_watchdog = None

        if self._elm_thread:
            self._elm_thread.join(timeout=2.0)
            self._elm_thread = None

        if self._elm:
            try:
                self._elm.disconnect()
            except Exception:
                pass
            self._elm = None

        self._engine = None
        logger.info("Fallback деактивирован.")

    def _elm_worker(self):
        logger.info("elm_worker: запущен.")
        while self.running:
            with self.state.lock():
                if not self.state.fallback_active:
                    break

            if self._elm is None or self._elm.ser is None or not self._elm.ser.is_open:
                if self._elm is None or not self._elm.reconnect():
                    time.sleep(2.0)
                    continue

            start_time = time.monotonic()
            try:
                self._engine.process()
            except Exception as e:
                logger.error(f"elm_worker: ошибка: {e}")

            elapsed = time.monotonic() - start_time
            sleep_time = 0.05 - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)
        logger.info("elm_worker: завершён.")