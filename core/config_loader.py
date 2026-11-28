# /home/mrak/projects/Python/fiona_brain/core/config_loader.py
#
# Загрузчик конфигов: дефолты config.py → мерж config_local.json (аппаратный)
# → мерж ui_config.json (общий UI). Рекурсивный мерж, отсутствие файла/ключа —
# норма, остаётся дефолт. Результат применяется к модулю config через setattr,
# чтобы все `import config` видели обновлённые значения (это тот же объект модуля).

import json
import os
import logging

logger = logging.getLogger(__name__)


def load_json(path: str) -> dict:
    """Читает JSON. Нет файла или битый — возвращает {} (не ошибка, норма)."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            logger.warning(f"Конфиг {path}: не словарь, игнорирую.")
            return {}
        return data
    except Exception as e:
        logger.error(f"Ошибка чтения {path}: {e}")
        return {}


def deep_merge(base: dict, override: dict) -> dict:
    """
    Рекурсивный мерж: override поверх base. Вложенные dict мержатся,
    скаляры и списки заменяются целиком. base не мутируется.
    """
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def apply_to_module(module, data: dict) -> None:
    """Применяет словарь к модулю через setattr (верхний уровень)."""
    for key, value in data.items():
        setattr(module, key, value)


def load_config():
    """
    Собирает итоговый config: дефолты → config_local.json → ui_config.json.
    Возвращает модуль config с обновлёнными глобалами.
    Вызывать один раз в main() до старта сервисов.
    """
    import config

    # 1. Дефолты: только UPPER_CASE-константы (без импортов — config.py чистый)
    defaults = {k: v for k, v in vars(config).items() if k.isupper()}

    # 2. Аппаратный конфиг (per-PC)
    local = load_json(config.CONFIG_LOCAL_FILE)
    if local:
        logger.info(f"Аппаратный конфиг: {len(local)} ключей из {config.CONFIG_LOCAL_FILE}")
    merged = deep_merge(defaults, local)

    # 3. UI-конфиг (общий, настраивается с 15" тача)
    ui = load_json(config.UI_CONFIG_FILE)
    if ui:
        logger.info(f"UI-конфиг: {len(ui)} ключей из {config.UI_CONFIG_FILE}")
    merged = deep_merge(merged, ui)

    # 4. Применяем к модулю config
    apply_to_module(config, merged)
    return config