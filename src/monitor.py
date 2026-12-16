# -*- coding: utf-8 -*-
"""监控层：日志、控制台输出、声音提醒、可选 webhook 推送"""
import json
import logging
import os
import time
import urllib.request

import settings as S

try:
    import winsound
except ImportError:
    winsound = None


class Monitor:
    def __init__(self, name: str = "engine"):
        os.makedirs(S.LOG_DIR, exist_ok=True)
        path = os.path.join(S.LOG_DIR, f"{name}_{time.strftime('%Y%m%d')}.log")
        self.log = logging.getLogger(name)
        self.log.setLevel(logging.INFO)
        self.log.handlers.clear()
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
        fh = logging.FileHandler(path, encoding="utf-8")
        fh.setFormatter(fmt)
        self.log.addHandler(fh)
        self.path = path

    # ---------------- 基础输出
    def info(self, msg):
        print(f"[{time.strftime('%H:%M:%S')}] {msg}")
        self.log.info(msg)

    def warn(self, msg):
        print(f"[{time.strftime('%H:%M:%S')}] [警告] {msg}")
        self.log.warning(msg)

    def error(self, msg):
        print(f"[{time.strftime('%H:%M:%S')}] [错误] {msg}")
        self.log.error(msg)

    # ---------------- 业务事件
    def signal(self, sig, name: str = "", board_gain: float = 0.0):
        text = (f"[{sig.t}] 信号 {sig.side} {sig.code}{(' ' + name) if name else ''} "
                f"@ {sig.price:.3f}  {sig.reason}  板块{board_gain * 100:+.2f}%")
        print(text)
        self.log.info(text)
        self._beep(880)
        self._push(text)

    def trade(self, action: str, code: str, price: float, qty: int,
              note: str = "", t: str = ""):
        prefix = f"[{t}] " if t else f"[{time.strftime('%H:%M:%S')}] "
        text = f"{prefix}{action} {code} {qty}张 @ {price:.3f}  {note}"
        print(text)
        self.log.info(text)
        self._push(text)

    def heartbeat(self, risk, marks, board_gain):
        eq = risk.equity(marks)
        pnl = risk.daily_pnl_pct(marks) * 100
        pos = ",".join(risk.pos) or "-"
        self.info(f"心跳 净值 {eq:,.0f} 当日 {pnl:+.2f}% 持仓 {pos} 板块 {board_gain * 100:+.2f}%")

    # ---------------- 通知
    def _beep(self, freq=880):
        if S.SOUND_ALERT and winsound:
            try:
                winsound.Beep(freq, 180)
            except Exception:
                pass

    def _push(self, text: str):
        if not S.WEBHOOK_URL:
            return
        try:
            payload = json.dumps({"msgtype": "text", "text": {"content": text}}).encode()
            req = urllib.request.Request(S.WEBHOOK_URL, data=payload,
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=3)
        except Exception:
            pass



