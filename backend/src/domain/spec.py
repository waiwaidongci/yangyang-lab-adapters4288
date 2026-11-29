"""CSV contract, model controls, and the replenishment workflow."""

TITLE = "校际科学教具转接头零星补货"
DIRECTION = "间歇需求预测"
METHOD = "Croston SBA"
BASELINE = "Naive trailing rolling mean"
SAMPLE_NAME = "溪桥科学教具共享中心_转接头日需求台账.csv"

SCENARIO = {
    "organization": "溪桥科学教具共享中心为 6 所学校的实验室共管一个备件库。",
    "workflow": "库管合并各校领用申请和仓库库存表，值班分析员回测补货口径，采购员用结果核对待下单数量。",
    "pains": [
        "各校表格漏填日期时，库管很难区分当天零需求与漏报。",
        "集中实验周的突发领用会抬高简单均值。",
        "采购员分开看现货、在途和欠交，容易漏算已经下单的数量。",
    ],
    "shift": [
        "08:30 汇总各校领用申请，包括已登记但未满足的需求。",
        f"08:40 导出 {SAMPLE_NAME}，把确认无需求的日期填为 0。",
        "08:50 核对 ADP-M6-LUER 最新批次的现货 2、在途 1、欠交 2。",
        "09:00 分 SKU 比较 21 天留出期内的 5 天累计需求预测。",
        "09:15 按库存位置和补货点生成采购复核清单。",
        "09:25 采购员核对供应商交期后登记本次补货。",
    ],
}

COLUMNS = ("sku", "date", "demand", "missing", "on_hand", "on_order", "backorders")
LEGACY_COLUMNS = ("sku", "date", "demand", "on_hand", "on_order", "backorders")
MAX_UNITS = 1_000_000_000

PARAMETERS = {
    "alpha": {
        "label": "SBA 平滑系数", "type": "number", "default": 0.2, "min": 0.01, "max": 1.0,
    },
    "baseline_window_days": {
        "label": "基线滚动窗口（天）", "type": "int", "default": 14, "min": 1, "max": 365,
    },
    "holdout_days": {
        "label": "留出期（天）", "type": "int", "default": 21, "min": 1, "max": 365,
    },
    "lead_time_days": {
        "label": "到货提前期（天）", "type": "int", "default": 5, "min": 1, "max": 60,
    },
    "review_period_days": {
        "label": "补货复核周期（天）", "type": "int", "default": 7, "min": 1, "max": 90,
    },
    "service_level": {
        "label": "安全库存经验分位数", "type": "number", "default": 0.9, "min": 0.5, "max": 1.0,
    },
    "course_week_days": {
        "label": "开课周窗口（天）", "type": "int", "default": 7, "min": 1, "max": 60,
    },
    "upper_quantile": {
        "label": "需求上界经验分位数", "type": "number", "default": 0.95, "min": 0.5, "max": 1.0,
    },
}
EXAMPLE_OPTIONS = {key: rule["default"] for key, rule in PARAMETERS.items()}


def resolve_options(options: dict) -> dict:
    """Merge partial options and validate the calendar and numeric constraints."""
    if not isinstance(options, dict):
        raise ValueError("运行参数须为对象。")
    unknown = options.keys() - PARAMETERS.keys()
    if unknown:
        raise ValueError(f"未知运行参数：{', '.join(sorted(map(str, unknown)))}。")

    resolved = {}
    for key, rule in PARAMETERS.items():
        value = options.get(key, rule["default"])
        expected = (int,) if rule["type"] == "int" else (int, float)
        if type(value) not in expected or not rule["min"] <= value <= rule["max"]:
            raise ValueError(f"{key} 须为 {rule['min']} 至 {rule['max']} 之间的{rule['label']}参数值。")
        resolved[key] = value
    if resolved["lead_time_days"] > resolved["holdout_days"]:
        raise ValueError("lead_time_days 不能超过 holdout_days。")
    return resolved
