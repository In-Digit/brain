# /home/mrak/projects/Python/fiona_brain/core/plugin_registry.py
#
# Реестр плагинов с изоляцией ошибок и автоперезапуском.
#
# Логика watchdog'а (раз в CHECK_INTERVAL_SEC):
#   - Плагин жив → если uptime > STABLE_RESET_SEC, сбрасываем restart_count=0.
#   - Плагин умер (is_alive()=False) и не dead:
#       * restart_count >= MAX_RESTARTS → dead, CRITICAL в лог.
#       * now - last_restart < BACKOFF_SEC → ждём.
#       * иначе → restart_count += 1, last_restart = now, plugin.start(), WARNING.
#
# Константы:
#   MAX_RESTARTS     — сколько подряд перезапусков до dead.
#   BACKOFF_SEC      — пауза между перезапусками.
#   STABLE_RESET_SEC — сколько плагин должен прожить, чтобы счётчик сбросился.
#   CHECK_INTERVAL_SEC — частота проверки.
#
# Автоматика невидима для водителя: плагин упал — реестр перезапустил,
# никто не заметил. Если сдох окончательно — водитель видит деградацию
# (нет поля — нет карточки), а не ошибку.

import threading
import time
import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

MAX_RESTARTS      = 5
BACKOFF_SEC       = 10.0
STABLE_RESET_SEC  = 60.0
CHECK_INTERVAL_SEC = 5.0


@dataclass
class PluginRecord:
    """Состояние одного плагина в реестре."""
    plugin: object
    restart_count: int = 0
    last_restart_time: float = 0.0
    dead: bool = False
    started_once: bool = False


class PluginRegistry:
    def __init__(self):
        self._plugins = {}            # name -> PluginRecord
        self._mutex = threading.RLock()
        self._watchdog_thread = None
        self._running = False

    # ========================================================================
    # РЕГИСТРАЦИЯ
    # ========================================================================

    def register(self, plugin) -> None:
        """Регистрирует плагин. name — уникален."""
        with self._mutex:
            name = getattr(plugin, "name", None)
            if not name:
                raise ValueError("Плагин без атрибута 'name'")
            if name in self._plugins:
                raise ValueError(f"Плагин '{name}' уже зарегистрирован")
            self._plugins[name] = PluginRecord(plugin=plugin)
            logger.info(f"Зарегистрирован плагин '{name}'")

    # ========================================================================
    # ЗАПУСК / ОСТАНОВКА
    # ========================================================================

    def start_all(self) -> None:
        """Запускает все плагины и watchdog."""
        with self._mutex:
            if self._running:
                return
            self._running = True

        for name, record in list(self._plugins.items()):
            try:
                record.plugin.start()
                record.started_once = True
            except Exception as e:
                logger.exception(f"Не удалось запустить плагин '{name}': {e}")
                record.plugin._last_error = e
                record.plugin._last_error_time = time.monotonic()

        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop, daemon=True, name="plugin-watchdog"
        )
        self._watchdog_thread.start()
        logger.info(f"Реестр: запущено {len(self._plugins)} плагинов.")

    def stop_all(self) -> None:
        """Останавливает watchdog и все плагины."""
        self._running = False
        if self._watchdog_thread is not None:
            self._watchdog_thread.join(timeout=2.0)
            self._watchdog_thread = None

        for name, record in list(self._plugins.items()):
            try:
                record.plugin.stop()
            except Exception as e:
                logger.warning(f"Ошибка остановки плагина '{name}': {e}")

        logger.info("Реестр: все плагины остановлены.")

    # ========================================================================
    # WATCHDOG — ИЗОЛЯЦИЯ И АВТОПЕРЕЗАПУСК
    # ========================================================================

    def _watchdog_loop(self) -> None:
        while self._running:
            time.sleep(CHECK_INTERVAL_SEC)
            try:
                self._check_all()
            except Exception as e:
                logger.exception(f"Ошибка watchdog'а: {e}")

    def _check_all(self) -> None:
        now = time.monotonic()
        with self._mutex:
            items = list(self._plugins.items())

        for name, record in items:
            plugin = record.plugin
            alive = False
            try:
                alive = plugin.is_alive()
            except Exception as e:
                logger.warning(f"Плагин '{name}': is_alive() бросил: {e}")
                alive = False

            # --- Живой и стабильный: сброс счётчика ---
            if alive:
                if record.restart_count > 0 and plugin.get_uptime_sec() > STABLE_RESET_SEC:
                    logger.info(f"Плагин '{name}': стабилен {STABLE_RESET_SEC:.0f} сек, "
                                f"счётчик перезапусков сброшен.")
                    record.restart_count = 0
                continue

            # --- Не был запущен ни разу: не трогаем (start_all должен был) ---
            if not record.started_once:
                continue

            # --- Dead: больше не трогаем ---
            if record.dead:
                continue

            # --- Лимит подряд ---
            if record.restart_count >= MAX_RESTARTS:
                record.dead = True
                logger.critical(f"Плагин '{name}': DEAD после {MAX_RESTARTS} перезапусков. "
                                f"Последняя ошибка: {plugin.get_last_error()}")
                continue

            # --- Backoff ---
            if now - record.last_restart_time < BACKOFF_SEC:
                continue

            # --- Перезапуск ---
            record.restart_count += 1
            record.last_restart_time = now
            logger.warning(f"Плагин '{name}': перезапуск #{record.restart_count} "
                           f"(последняя ошибка: {plugin.get_last_error()})")
            try:
                plugin.start()
            except Exception as e:
                logger.exception(f"Плагин '{name}': ошибка перезапуска: {e}")

    # ========================================================================
    # СТАТУС (для веб-морды / диагностики)
    # ========================================================================

    def status(self) -> list:
        """
        Возвращает список словарей: {name, alive, dead, restart_count, last_error}.
        Используется веб-мордой; не меняет состояние.
        """
        result = []
        with self._mutex:
            items = list(self._plugins.items())
        for name, record in items:
            plugin = record.plugin
            try:
                alive = plugin.is_alive()
            except Exception:
                alive = False
            last_error = plugin.get_last_error()
            result.append({
                "name": name,
                "alive": alive,
                "dead": record.dead,
                "restart_count": record.restart_count,
                "last_error": str(last_error) if last_error else None,
            })
        return result