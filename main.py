# /home/mrak/projects/Python/fiona_brain/main.py
#
# Тонкий оркестратор. Плагины запускаются в порядке зависимости.
# Передача и NetworkSetup удалены (передача на ESP, сеть на NetworkManager).
# EspLogger читает UART ESP (черный ящик).

import time
import logging
import signal

import config
from core.config_loader import load_config
from core.state import get_state
from core.transport import UDPTransport
from core.plugin_registry import PluginRegistry

from services.storage import StorageManager
from services.udp_listener import UDPListener
from services.udp_broadcaster import UDPBroadcaster
from services.smoothing import Smoothing
from services.fuel import FuelManager
from services.trip_service import TripService
from services.drive_analytics import DriveAnalyzer
from services.telemetry import TelemetrySender
from services.web_server import WebServer
from services.source_manager import SourceManager
from services.esp_logger import EspLogger


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
        datefmt="%H:%M:%S",
    )


def main():
    setup_logging()
    logger = logging.getLogger("main")

    load_config()
    logger.info("Конфиг загружен.")

    state = get_state()
    storage = StorageManager()
    storage.load_state()

    transport = UDPTransport(config.UDP_PORT, interface_name="wlx3c33008062dc")

    udp_listener = UDPListener(transport)
    udp_broadcaster = UDPBroadcaster(transport)

    registry = PluginRegistry()
    smoothing = Smoothing()
    fuel_manager = FuelManager()
    trip_service = TripService()
    drive_analyzer = DriveAnalyzer()
    telemetry_sender = TelemetrySender()
    web_server = WebServer(fuel_manager=fuel_manager,
                           storage=storage,
                           registry=registry)
    source_manager = SourceManager()
    esp_logger = EspLogger()

    registry.register(smoothing)
    registry.register(fuel_manager)
    registry.register(trip_service)
    registry.register(drive_analyzer)
    registry.register(telemetry_sender)
    registry.register(web_server)
    registry.register(source_manager)
    registry.register(esp_logger)

    udp_listener.start()
    udp_broadcaster.start()

    registry.start_all()

    logger.info("Все системы запущены. Главный цикл.")

    running = True

    def _shutdown_handler(signum, frame):
        nonlocal running
        logger.info(f"Получен сигнал {signum}, завершаемся.")
        running = False

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)

    try:
        while running:
            storage.save_state()
            time.sleep(0.1)
    except Exception as e:
        logger.exception(f"Критическая ошибка главного цикла: {e}")
    finally:
        logger.info("Завершение работы...")
        running = False
        registry.stop_all()
        udp_broadcaster.stop()
        udp_listener.stop()
        transport.close()
        storage.save_state(force=True)
        logger.info("Программа остановлена.")


if __name__ == "__main__":
    main()