# /home/mrak/projects/Python/fiona_brain/services/watchdog.py
#
# ELM-watchdog. Работает ТОЛЬКО в fallback (создаётся SourceManager).
# В основном режиме не существует — там UDP-stale детектится в udp_listener.
#
# Смысл: если ELM перестал отвечать (lastElmUpdate устарел) дольше timeout —
# пытаемся reconnect. Если reconnect не удался — ждём следующей попытки
# (backoff на уровне вызова).
#
# Не путать с UDP-watchdog — его нет, stale в udp_listener.

import time
import threading
import logging

from core.state import get_state

logger = logging.getLogger(__name__)


class Watchdog:
    def __init__(self, elm, timeout: float = 10.0):
        self.elm = elm
        self.state = get_state()
        self.timeout = timeout
        self.running = False
        self._thread = None

    def start(self):
        self.running = True
        # Текущее время — чтобы не было ложного срабатывания на старте
        self.state.lastElmUpdate = time.monotonic()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info(f"ELM-watchdog запущен (таймаут {self.timeout} сек).")

    def stop(self):
        self.running = False
        if self._thread:
            self._thread.join(timeout=1.0)

    def _run_loop(self):
        while self.running:
            time.sleep(2.0)

            # Если fallback отключился — завершаемся
            with self.state.lock():
                fallback = self.state.fallback_active
            if not fallback:
                logger.info("ELM-watchdog: fallback неактивен, завершаюсь.")
                break

            now = time.monotonic()
            last_update = getattr(self.state, "lastElmUpdate", 0)

            if now - last_update > self.timeout:
                logger.error(f"ELM-watchdog: ELM молчит {self.timeout} сек! Перезапуск...")
                self.state.lastElmUpdate = now
                try:
                    success = self.elm.reconnect()
                    if success:
                        logger.info("ELM-watchdog: связь восстановлена.")
                    else:
                        logger.critical("ELM-watchdog: не удалось восстановить связь.")
                except Exception as e:
                    logger.error(f"ELM-watchdog: ошибка reconnect: {e}")