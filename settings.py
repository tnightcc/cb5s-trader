# -*- coding: utf-8 -*-
"""自动化层配置（在原有策略参数基础上追加）

系统分层：数据 → 策略 → 风控 → 执行(券商) → 持久化 → 监控
每一层都可以单独替换，策略层不关心底层是纸面撮合还是真实券商。
"""
import os

from config import *  # noqa: F401,F403  继承原策略参数

# ---------------- 运行模式 ----------------
MAX_HOLD_BARS = MAX_HOLD_MINUTES * 60 // BAR_SECONDS   # 按 3 秒 K 自动换算：600 根
BROKER = "paper"          # paper = 纸面撮合（默认，安全）；qmt = 迅投 QMT 实盘
INIT_CASH = 100_000.0     # 纸面账户初始资金
FLATTEN_AT_CLOSE = False  # 是否尾盘强平（可转债 T+0，建议 False，隔夜策略要用）

# ---------------- 下单 ----------------
ORDER_AMOUNT = 20_000.0   # 单笔目标金额（元），按 100 张/手 取整
COMMISSION_RATE = 0.0001  # 转债佣金约万分之一，无印花税
MIN_COMMISSION = 0.0
LOT_SIZE = 10             # 1 手 = 10 张（沪债 10 张起，深债 10 张起）

# ---------------- 风控（事前） ----------------
MAX_DAILY_LOSS_PCT = -0.02   # 当日亏损达 2% 停止开仓（只平不开）
MAX_ORDERS_PER_MIN = 6       # 每分钟最多下单次数，防异常刷单
MIN_ORDER_INTERVAL = 3.0     # 两次下单最小间隔（秒）
MAX_POSITION_PCT = 0.25      # 单只不超过总资产 25%
BLOCK_ST = True              # 正股 ST / 退市 的债不碰

# ---------------- 执行时段 ----------------
ENTRY_CUTOFF = "14:45:00"    # 之后不再开新仓
FLATTEN_TIME = "14:57:00"    # 尾盘强平时间点（FLATTEN_AT_CLOSE=True 时生效）

# ---------------- 持久化 ----------------
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "trading.db")
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")

# ---------------- 监控 ----------------
WEBHOOK_URL = ""             # 可选：钉钉/企业微信机器人，留空不推送
HEARTBEAT_SECONDS = 60       # 心跳打印间隔
CONSOLE_COLOR = True

