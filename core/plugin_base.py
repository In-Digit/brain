# /home/mrak/projects/Python/fiona_brain/core/plugin_base.py
#
# Базовый интерфейс плагина.
#
# Правила:
#   - Плагин не вызывает другие плагины напрямую. Только через state.
#   - Плагин идемпотентен при старте: читает state, не сбрасывает.
#   - Падение плагина не роняет ядро и другие плагины (изоляция — в реестре).
#   - Отсутствие плагина — норма: потребители проверяют свежесть полей.
#
# Два класса:
#   PluginBase    — минимальный интерфейс (start/stop/is_alive).
#                   Для плагинов с особым жизненным циклом (web_server и т.п.).
#   ThreadedPlugin — типовой случай: плагин определяет run(), базовый класс
#                   оборачивает его в поток с try/except. Исключение сохраняется
#                   в _last_error, поток завершается — реестр увидит и перезапустит.
#
# Реестр (plugin_registry.py) — автоперезапуск с backoff и пометкой dead.

import threading
import time
import logging

logger = logging.getLogger(__name__)


class PluginBase:
    """
    Минимальный интерфейс плагина.
    Плагины с особым жизненным циклом (собственный ThreadingHTTPServer,
    внешние потоки) наследуют этот класс и переопределяют start/stop/is_alive.
    """

    name = "base_plugin"   # уникальное имя, задаётся в наследнике

    def __init__(self):
        self.running = False
        self._last_error = None
        self._last_error_time = 0.0
        self._start_time = 0.0

    def start(self):
        """Запуск плагина. Переопределяется."""
        raise NotImplementedError

    def stop(self):
        """Остановка плагина. Переопределяется."""
        raise NotImplementedError

    def is_alive(self) -> bool:
        """Жив ли плагин. Переопределяется при необходимости."""
        return self.running

    def get_last_error(self):
        """Последнее исключение или None."""
        return self._last_error

    def get_last_error_time(self) -> float:
        """time.monotonic() последнего исключения (0.0 если не было)."""
        return self._last_error_time

    def get_uptime_sec(self) -> float:
        """Сколько секунд плагин работает с последнего start() (0.0 если не запущен)."""
        if self._start_time == 0.0:
            return 0.0
        return time.monotonic() - self._start_time


class ThreadedPlugin(PluginBase):
    """
    Типовой плагин: определяет run() — тело цикла. Базовый класс:
      - запускает поток в start();
      - оборачивает run() в try/except, сохраняет ошибку, завершает поток;
      - останавливает поток через stop().
    Плагин должен сам проверять self.running в цикле и корректно выходить.
    """

    def run(self):
        """Тело плагина. Переопределяется. Может бросить исключение."""
        raise NotImplementedError

    def start(self):
        if self.is_alive():
            return
        self.running = True
        self._last_error = None
        self._start_time = time.monotonic()
        self._thread = threading.Thread(
            target=self._thread_wrapper,
            daemon=True,
            name=f"plugin-{self.name}",
        )
        self._thread.start()
        logger.info(f"Плагин '{self.name}' запущен.")

    def _thread_wrapper(self):
        try:
            self.run()
        except Exception as e:
            self._last_error = e
            self._last_error_time = time.monotonic()
            logger.exception(f"Плагин '{self.name}' упал: {e}")
        finally:
            self.running = False

    def stop(self):
        self.running = False
        if hasattr(self, "_thread") and self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        logger.info(f"Плагин '{self.name}' остановлен.")

    def is_alive(self) -> bool:
        return (
            hasattr(self, "_thread")
            and self._thread is not None
            and self._thread.is_alive()
        )