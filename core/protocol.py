# /home/mrak/projects/Python/fiona_brain/core/protocol.py
#
# Бинарный протокол Fiona-Net.
# ПРАВКА: 0xAA от ESP теперь парсится по жестким смещениям (offsets) 
# согласно спецификации v1 (52 байта). Все поля проверяются на сентинелы:
# если пришел сентинел (0xFF, 0xFFFF, -128), возвращаем None.

import struct
import logging
from utils.crc8 import calculate_crc8

logger = logging.getLogger(__name__)

MAGIC_STREAM = 0xAA
MAGIC_MODULE = 0xDD
MAGIC_CMD    = 0xBB

ID_HUD       = 0
ID_PC        = 1
ID_UNDERHOOD = 2
ID_CABIN     = 3
ID_BROADCAST = 0xFF

# ============================================================================
# STREAM_MAP — карта полей 0xAA ОТ НОУТА (для отправки модулям).
# ESP шлет свой 0xAA (парсится вручную ниже, размер 52).
# ============================================================================
STREAM_MAP = {
    0:  ("rpm",              "<H", 1,    0),
    1:  ("speed",            "<B", 1,    0),
    2:  ("coolant",          "<B", 1,    40),
    3:  ("voltage",          "<B", 10,   0),
    4:  ("fuel",             "<B", 1,    0),
    5:  ("range_km",         "<H", 1,    0),
    6:  ("odo_km",           "<I", 1,    0),
    7:  ("flags",            "<B", 1,    0),
    8:  ("drive_mode",       "<B", 1,    0),
    9:  ("driving_style",    "<B", 1,    0),
    10: ("maf",              "<H", 100,  0),
    11: ("timestamp",        "<I", 1,    0),
    12: ("nav_arrow",        "<B", 1,    0),
    13: ("climate_cabin_temp",       "<f", 1, 0),
    14: ("climate_humidity",         "<f", 1, 0),
    15: ("climate_ntc_outside",      "<f", 1, 0),
    16: ("climate_ntc_driver_feet",  "<f", 1, 0),
    17: ("climate_ntc_outlet",       "<f", 1, 0),
    18: ("climate_flow_angle",       "<B", 1, 0),
    19: ("climate_temp_angle",       "<B", 1, 0),
    20: ("climate_target_temp",      "<f", 1, 0),
    21: ("heater_pwm",               "<B", 1, 0),
    22: ("climate_auto_mode",        "<B", 1, 0),
    23: ("climate_preset",           "<B", 1, 0),
    24: ("climate_inlet_relay",      "<B", 1, 0),
    25: ("fuel_price",               "<f", 1, 0),
    26: ("trip_distance_m",          "<I", 1, 0),
    27: ("trip_fuel_liters",         "<f", 1, 0),
    28: ("volume",                   "<B", 1, 0),
    29: ("display_mode",             "<B", 1, 0),
    30: ("ambient_light_pct",        "<B", 1, 0),
    31: ("current_gear",             "<B", 1, 0),
    32: ("fuel_consumed_ml",         "<Q", 1, 0),
    33: ("distance_m",               "<Q", 1, 0),
}

MODULE_MAPS = {
    ID_HUD: {
        0: ("ambient_light_raw", "<H", 1, 0),
        1: ("ambient_light_pct", "<B", 1, 0),
        2: ("display_mode",      "<B", 1, 0),
    },
    ID_UNDERHOOD: {
        0: ("rad_temp",     "<b", 1, -40),
        1: ("outside_temp", "<b", 1, -40),
        2: ("fan1_pwm",     "<B", 1, 0),
        3: ("fan2_pwm",     "<B", 1, 0),
    },
    ID_CABIN: {
        0: ("cabin_temp", "<b", 1, -40),
        1: ("humidity",   "<B", 1, 0),
        2: ("door_bits",  "<B", 1, 0),
    },
}


class FionaProtocol:
    @staticmethod
    def pack_stream(data_dict: dict, seq: int,
                    src_id: int = ID_PC,
                    dst_id: int = ID_BROADCAST) -> bytes:
        """Сборка 0xAA от ноута (STREAM_MAP)."""
        mask = bytearray(8)
        payload = bytearray()

        for bit in sorted(STREAM_MAP.keys()):
            name, fmt, scale, offset = STREAM_MAP[bit]
            if name not in data_dict or data_dict[name] is None:
                continue
            mask[bit // 8] |= (1 << (bit % 8))
            val = data_dict[name]
            if scale != 1: val = val * scale
            if offset != 0: val = val + offset
            if fmt == "<f":
                payload.extend(struct.pack(fmt, float(val)))
            else:
                payload.extend(struct.pack(fmt, int(round(val))))

        header = bytearray([MAGIC_STREAM, src_id & 0xFF, dst_id & 0xFF, seq & 0xFF, 8])
        header.extend(mask)
        return bytes(header + payload)

    @staticmethod
    def unpack_stream(data: bytes) -> tuple:
        """
        Разбор 0xAA от ESP (52 байта).
        Возвращает (src_id, seq, dict_полей). Сентинелы -> None.
        """
        if len(data) < 52 or data[0] != MAGIC_STREAM:
            return 0, 0, {}

        src_id = data[1]
        seq = data[3]
        result = {}

        # rpm (13, u16)
        raw = struct.unpack_from('<H', data, 13)[0]
        result['rpm'] = raw if raw != 0xFFFF else None
        # speed (15, u8)
        raw = data[15]
        result['speed'] = raw if raw != 0xFF else None
        # coolant (16, u8)
        raw = data[16]
        result['coolant'] = (raw - 40) if raw != 0xFF else None
        # voltage (17, u8)
        raw = data[17]
        result['voltage'] = (raw / 10.0) if raw != 0xFF else None
        # gear (18, u8)
        raw = data[18]
        result['gear'] = raw if raw != 0xFF else None
        # gear_confidence (19, u8)
        raw = data[19]
        result['gear_confidence'] = raw if raw != 0xFF else None
        # temp_cabin (20, i8)
        raw = struct.unpack_from('<b', data, 20)[0]
        result['temp_cabin'] = raw if raw != -128 else None
        # flags (21, u8)
        result['flags'] = data[21]
        # hum_cabin (22, u8)
        raw = data[22]
        result['hum_cabin'] = raw if raw != 0xFF else None
        # temp_outside (23, i8)
        raw = struct.unpack_from('<b', data, 23)[0]
        result['temp_outside'] = raw if raw != -128 else None
        # maf (24, u16)
        raw = struct.unpack_from('<H', data, 24)[0]
        result['maf'] = (raw / 100.0) if raw != 0xFFFF else None
        # timestamp (26, u32)
        result['timestamp'] = struct.unpack_from('<I', data, 26)[0]
        # hum_outside (30, u8)
        raw = data[30]
        result['hum_outside'] = raw if raw != 0xFF else None
        # temp_glass (31, i8)
        raw = struct.unpack_from('<b', data, 31)[0]
        result['temp_glass'] = raw if raw != -128 else None
        # condensation (32, u8)
        raw = data[32]
        result['condensation'] = (raw == 1) if raw != 0xFF else None
        # fuel_rate_lph (33, u8)
        raw = data[33]
        result['fuel_rate_lph'] = (raw / 5.0) if raw != 0xFF else None
        # fuel_l100_window (34, u8)
        raw = data[34]
        result['fuel_l100_window'] = (raw / 5.0) if raw != 0xFF else None
        # fuel_l100_avg (35, u8)
        raw = data[35]
        result['fuel_l100_avg'] = (raw / 5.0) if raw != 0xFF else None
        # fuel_consumed_ml (36, u64)
        result['fuel_consumed_ml'] = struct.unpack_from('<Q', data, 36)[0]
        # distance_m (44, u64)
        result['distance_m'] = struct.unpack_from('<Q', data, 44)[0]

        return src_id, seq, result

    @staticmethod
    def unpack_module_data(data: bytes) -> tuple:
        if len(data) < 6 or data[0] != MAGIC_MODULE:
            return 0, 0, {}
        src_id, seq, mask_len = data[1], data[3], data[4]
        if len(data) < 5 + mask_len + 1:
            return 0, 0, {}
        if calculate_crc8(data[:-1]) != data[-1]:
            return 0, 0, {}
        mask, payload = data[5:5+mask_len], data[5+mask_len:-1]
        result, payload_idx = {}, 0
        module_map = MODULE_MAPS.get(src_id, {})
        for bit in sorted(module_map.keys()):
            name, fmt, scale, offset = module_map[bit]
            if (bit // 8) >= len(mask) or not (mask[bit // 8] & (1 << (bit % 8))):
                continue
            size = struct.calcsize(fmt)
            if payload_idx + size > len(payload):
                break
            raw_val = struct.unpack(fmt, payload[payload_idx:payload_idx+size])[0]
            real_val = raw_val - offset if offset != 0 else raw_val
            real_val = real_val / scale if scale != 1 else real_val
            result[name] = real_val
            payload_idx += size
        return src_id, seq, result

    @staticmethod
    def pack_command(dst_id: int, cmd_id: int, payload: bytes, seq: int) -> bytes:
        header = bytearray([MAGIC_CMD, ID_PC, dst_id & 0xFF, seq & 0xFF, 1, cmd_id & 0xFF])
        packet = header + payload
        packet.append(calculate_crc8(packet))
        return bytes(packet)

    @staticmethod
    def unpack_command(data: bytes) -> tuple:
        if len(data) < 7 or data[0] != MAGIC_CMD:
            return 0, 0, b""
        if calculate_crc8(data[:-1]) != data[-1]:
            return 0, 0, b""
        return data[5], data[3], data[6:-1]