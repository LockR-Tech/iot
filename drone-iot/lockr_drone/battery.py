"""Ước tính % pin LiPo theo điện áp khi autopilot không tự báo % (F1-G25).

Pixhawk chỉ báo `battery_remaining` khi đã cấu hình BATT_MONITOR + BATT_CAPACITY, và kể cả khi có
thì ArduPilot giả định pin đầy lúc khởi động. Khi không có số đó, Pi tự ước tính từ điện áp pack:
4S = 16,8 V đầy, 14,0 V cạn (3,5 V/cell). Số cell đặt bằng BATTERY_CELLS trong .env.

Điện áp tụt khi drone đang kéo dòng lớn (cất cánh, bay) ⇒ lúc bay số ước tính thấp hơn thực tế;
đo lúc đứng yên mới sát. Vì vậy bản tin luôn ghi rõ `percentSource`.
"""

# Đường cong xả LiPo lúc nghỉ, theo điện áp MỖI CELL (V → %). Nội suy tuyến tính giữa hai mốc.
CELL_CURVE = (
    (3.50, 0), (3.61, 5), (3.69, 10), (3.71, 15), (3.73, 20), (3.75, 25), (3.77, 30),
    (3.79, 35), (3.80, 40), (3.82, 45), (3.84, 50), (3.85, 55), (3.87, 60), (3.91, 65),
    (3.95, 70), (3.98, 75), (4.02, 80), (4.08, 85), (4.11, 90), (4.15, 95), (4.20, 100),
)

# Ngoài khoảng này (mỗi cell) thì số cell đặt sai, pin hỏng hoặc chỉ cắm USB ⇒ không đoán.
MIN_PLAUSIBLE_CELL_V = 3.0
MAX_PLAUSIBLE_CELL_V = 4.35

SOURCE_AUTOPILOT = "AUTOPILOT"
SOURCE_VOLTAGE = "VOLTAGE_ESTIMATE"


def percent_from_voltage(voltage_v: float | None, cells: int) -> int | None:
    """% pin ước tính từ điện áp cả pack; None nếu không đo được hoặc điện áp vô lý với số cell."""
    if voltage_v is None or cells is None or cells < 1:
        return None
    cell_v = voltage_v / cells
    if not MIN_PLAUSIBLE_CELL_V <= cell_v <= MAX_PLAUSIBLE_CELL_V:
        return None
    if cell_v <= CELL_CURVE[0][0]:
        return 0
    if cell_v >= CELL_CURVE[-1][0]:
        return 100
    for (low_v, low_pct), (high_v, high_pct) in zip(CELL_CURVE, CELL_CURVE[1:]):
        if low_v <= cell_v <= high_v:
            ratio = (cell_v - low_v) / (high_v - low_v)
            return round(low_pct + (high_pct - low_pct) * ratio)
    return None


def resolve(autopilot_percent: int | None, voltage_v: float | None, cells: int) -> tuple[int | None, str | None]:
    """(%, nguồn): ưu tiên % autopilot tự báo; không có thì ước tính theo điện áp; không có gì thì (None, None)."""
    if autopilot_percent is not None:
        return autopilot_percent, SOURCE_AUTOPILOT
    estimated = percent_from_voltage(voltage_v, cells)
    return (estimated, SOURCE_VOLTAGE) if estimated is not None else (None, None)
