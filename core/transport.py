# /home/mrak/projects/Python/fiona_brain/core/transport.py
#
# UDP-транспорт Fiona-Net.
# ПРАВКА: 
# 1. Убран SO_REUSEPORT. Он позволяет другим процессам слушать порт 5000
#    и "воровать" пакеты. SO_REUSEADDR достаточно для перезапуска.
# 2. По умолчанию RX-сокет привязывается к интерфейсу Fiona-net (SO_BINDTODEVICE),
#    если передан interface_name. Это гарантирует, что пакеты от ESP приходят
#    и не фильтруются ядром из-за нескольких сетевых карт.

import socket
import logging

logger = logging.getLogger(__name__)


class UDPTransport:
    def __init__(self, port: int, interface_name: str = None):
        self.port = port
        self.interface_name = interface_name
        self._tx_sock = None
        self._rx_sock = None
        self._open_sockets()

    def _open_sockets(self):
        # --- TX (broadcast) ---
        self._tx_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._tx_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        # --- RX ---
        self._rx_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._rx_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        
        # Привязка к интерфейсу (если указан), чтобы слушать только Fiona-net
        if self.interface_name:
            try:
                # Требует root (sudo). Если скрипт запущен через sudo, сработает.
                self._rx_sock.setsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_BINDTODEVICE,
                    self.interface_name.encode("utf-8") + b"\x00",
                )
                logger.info(f"UDPTransport: RX привязан к интерфейсу {self.interface_name}")
            except (OSError, AttributeError) as e:
                logger.warning(f"UDPTransport: не удалось привязаться к {self.interface_name}: {e}")

        self._rx_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._rx_sock.bind(("", self.port))
        self._rx_sock.setblocking(False)
        logger.info(f"UDPTransport готов: TX broadcast, RX bind :{self.port}")

    def send_broadcast(self, packet: bytes) -> None:
        try:
            self._tx_sock.sendto(packet, ("255.255.255.255", self.port))
        except OSError as e:
            logger.warning(f"send_broadcast failed: {e}")

    def send_to(self, packet: bytes, ip: str, port: int = None) -> None:
        if port is None:
            port = self.port
        try:
            self._tx_sock.sendto(packet, (ip, port))
        except OSError as e:
            logger.warning(f"send_to({ip}:{port}) failed: {e}")

    def recv(self):
        try:
            data, addr = self._rx_sock.recvfrom(2048)
            return data, addr
        except BlockingIOError:
            return None
        except OSError as e:
            logger.warning(f"recv failed: {e}")
            return None

    def close(self) -> None:
        if self._tx_sock is not None:
            try:
                self._tx_sock.close()
            except OSError:
                pass
            self._tx_sock = None
        if self._rx_sock is not None:
            try:
                self._rx_sock.close()
            except OSError:
                pass
            self._rx_sock = None
        logger.info("UDPTransport закрыт.")