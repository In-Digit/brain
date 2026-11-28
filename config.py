# /home/mrak/projects/Python/fiona_brain/config.py
#
# Дефолты и инварианты проекта. Без импортов — только константы и словари.
# Аппаратные переопределения — в data/config_local.json.
# UI-настройки (цвета, шкалы, пороги) — в data/ui_config.json.
# Загрузчик: core/config_loader.py (рекурсивный мерж поверх этих дефолтов).

# ============================================================================
# ПУТИ (абсолютные, одинаковые на всех ПК — по требованию Алексея)
# ============================================================================
PROJECT_DIR = "/home/mrak/projects/Python/fiona_brain"
DATA_DIR    = PROJECT_DIR + "/data"
WEB_DIR     = PROJECT_DIR + "/web"
LOGS_DIR    = DATA_DIR + "/logs"
RUNS_DIR    = DATA_DIR + "/runs"
TRIPS_DIR   = DATA_DIR + "/trips"
VACATIONS_DIR = DATA_DIR + "/vacations"

STATE_FILE  = DATA_DIR + "/state.json"
TEMP_FILE   = DATA_DIR + "/state.tmp"
PRESETS_FILE = DATA_DIR + "/fuel_presets.json"
CONFIG_LOCAL_FILE = DATA_DIR + "/config_local.json"
UI_CONFIG_FILE    = DATA_DIR + "/ui_config.json"

# ============================================================================
# СЕТЬ И ПРОТОКОЛ (инварианты — не менять)
# ============================================================================
ESP_IP   = "192.168.4.1"   # статический IP ESP-роутера в Fiona-net
UDP_PORT = 5000            # порт 0xAA / 0xDD / 0xBB
STALE_TIMEOUT_SEC = 5.0    # нет 0xAA дольше — stale=True (не fallback!)

# ============================================================================
# ESP LOGGER (Черный ящик для UART)
# ============================================================================
ESP_LOG_PORT = "/dev/ttyUSB0"  # Порт UART от ESP32
ESP_LOG_BAUD = 115200          # Скорость порта
ESP_LOG_LINES = 100            # Сколько последних строк хранить в памяти

# ============================================================================
# ЦВЕТА (дефолты; переопределяются ui_config.json)
# ============================================================================
COLOR_CYAN    = 0x00f3ff
COLOR_ORANGE  = 0xff7800
COLOR_RED     = 0xff3333
COLOR_GREEN   = 0x00ff00
COLOR_BLUE    = 0x0000ff
COLOR_YELLOW  = 0xffff00

# ============================================================================
# ПОРОГИ ТОПЛИВА (дефолты; переопределяются ui_config.json)
# ============================================================================
# USEFUL_TANK_LITERS — физический объём «по горловину». Не урезать!
USEFUL_TANK_LITERS        = 55.0
FUEL_YELLOW_THRESHOLD     = 15.0   # «пора подумать о заправке»
FUEL_RED_THRESHOLD        = 7.0    # «срочно»
FUEL_CRITICAL_THRESHOLD   = 5.0    # «АВАРИЙНО НИЗКИЙ ОСТАТОК» (насос хапает воздух)

# ============================================================================
# ОДОМЕТР И БАК — СТАРТОВЫЕ ДЕФОЛТЫ
# ============================================================================
# Приборка машины в МИЛЯХ. Внутри и на показе — КМ. Ввод — МИЛИ.
ODO_START_MILES    = 183583
MILES_TO_KM        = 1.609344
FUEL_START_LITERS  = 20.0          # примерный остаток при первом запуске

# ============================================================================
# НАПРЯЖЕНИЕ / ТЕМПЕРАТУРА / СКОРОСТЬ / ОБОРОТЫ / РАСХОД
# ============================================================================
BATT_LOW_THRESHOLD       = 10.5
BATT_HIGH_THRESHOLD      = 14.7
TEMP_COLD                = 85
TEMP_NORMAL              = 98
TEMP_WARM                = 103
TEMP_HOT                 = 110
SPEED_LOW                = 20
SPEED_MID_LOW            = 35
SPEED_MID_HIGH           = 40
SPEED_HIGH_LOW           = 55
SPEED_HIGH_HIGH          = 60
SPEED_VHIGH_LOW          = 110
SPEED_VHIGH_HIGH         = 130
RPM_BLUE_MAX             = 650
RPM_CYAN_MAX             = 2700
RPM_YELLOW_MAX           = 3300
LPH_BLUE_MAX             = 5
LPH_CYAN_MAX             = 10
LPH_YELLOW_MAX           = 20

# ============================================================================
# ДИАПАЗОНЫ ШКАЛ GUI (дефолты; переопределяются ui_config.json)
# ============================================================================
FUEL_MIN, FUEL_MAX, FUEL_STEP = 0, 50, 1
RANGE_MIN, RANGE_MAX, RANGE_STEP = 0, 500, 1
BATT_MIN, BATT_MAX, BATT_STEP = 7.0, 16.5, 0.1
TEMP_MIN, TEMP_MAX, TEMP_STEP = -30, 130, 1
SPEED_MIN, SPEED_MAX, SPEED_STEP = 0, 220, 1
RPM_MIN, RPM_MAX, RPM_STEP = 0, 7000, 1
TRIPM_MIN, TRIPM_MAX, TRIPM_STEP = 0, 3000, 1
LPH_MIN, LPH_MAX, LPH_STEP = 0, 30, 0.1

# ============================================================================
# ФЛАГИ КАЛИБРОВКИ ТОПЛИВА
# ============================================================================
FUEL_CALIB_NONE          = 0x00
FUEL_CALIB_NO_FIRST_FULL = 0x01
FUEL_CALIB_ACCUMULATING  = 0x02
FUEL_CALIB_DONE          = 0x04
FUEL_CALIB_LIMITED       = 0x08

# ============================================================================
# ЖЕЛЕЗО (дефолты; переопределяются config_local.json)
# ============================================================================
BT_MAC = "00:1D:A5:07:05:17"
BT_PIN = "1234"
FIONA_WIFI_MAC = "3c:33:00:80:62:dc"

WIFI_SSID1, WIFI_PASS1 = "Tri-Al(m)", "Ford-Fiona"
WIFI_SSID2, WIFI_PASS2 = "Tri-AL", "Aq1Sw2De3Fr4"
WIFI_SSID3, WIFI_PASS3 = "KbKb", "1234567890"
AP_SSID, AP_PASS       = "Fiona-WiFi", "Ford-Fiona"
BT_NAME = "Fiona-BT"

TRIP_AUTO_STOP_TIMEOUT = 60
SLEEP_TIMEOUT = 15

# ============================================================================
# АНАЛИТИКА ВОЖДЕНИЯ
# ============================================================================
WEEKDAY_PEAKS = [
    ("07:00", "08:30", "high"),
    ("12:00", "14:00", "medium"),
    ("16:30", "19:00", "high"),
]
WEEKEND_PEAKS = [
    ("10:00", "14:00", "medium"),
    ("18:00", "23:00", "high"),
]
ANALYTICS_WINDOW_SEC = 60
ANALYTICS_UPDATE_INTERVAL = 30
JAM_EXPECT_SPEED_THRESHOLD = 40
JAM_NORMAL_SPEED_THRESHOLD = 20
HIGHWAY_SPEED_TRIGGER = 100
AGGRESSIVE_LPH_THRESHOLD = 17.0
AGGRESSIVE_PEAKS_REQUIRED = 3

# ============================================================================
# АВТОМОБИЛЬ (шины, АКПП, передача, стиль)
# ============================================================================
TIRE_WIDTH = 195
TIRE_ASPECT = 65
TIRE_DIAMETER_INCH = 15
TIRE_LOADED_FACTOR = 0.97

GEAR_RATIOS = {1: 2.816, 2: 1.498, 3: 1.000, 4: 0.726}
FINAL_DRIVE = 3.95

GEAR_STOP_SPEED = 1
GEAR_MIN_SPEED = 10
GEAR_HYSTERESIS_SEC = 2.0
GEAR_1_2_LOW = 0.95
GEAR_1_2_HIGH = 1.60
GEAR_1_2_CENTER = 1.20
GEAR_3_4_TOLERANCE = 0.15
GEAR_CONFIDENCE_MIN = 0.20

STYLE_GEAR4_SPEED_MIN = 70
STYLE_SEGMENT_MIN_DURATION_SEC = 300