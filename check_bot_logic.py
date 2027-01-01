# 手工脚本（交互式），非 pytest 测试：导入期即 input() 阻塞，故改名 check_*.py 移出
# pytest 采集范围（原先叫 test_bot_logic.py，会被裸跑 pytest 收集）。
# 注意：交互命令 'C' 会真实平掉 OANDA 账户上的全部持仓/挂单。
import json
from datetime import datetime

SIGNAL_FILE = "signal.json"
MAP = {"B": "BUY", "S": "SELL"}


def send(c):
    with open(SIGNAL_FILE, "w") as f:
        json.dump({"signal": MAP[c]}, f)
    print("SENT")


def close_all():
    print("CLOSED")
    try:
        from config_oanda import OANDA_ACCOUNT_ID, api
        from oandapyV20.endpoints import trades, orders
        [
            api.request(trades.TradeClose(OANDA_ACCOUNT_ID, tradeID=t["id"]))
            for t in api.request(
                trades.TradesList(OANDA_ACCOUNT_ID, params={"state": "OPEN"})
            ).get("trades", [])
        ]
        [
            api.request(orders.OrderCancel(OANDA_ACCOUNT_ID, orderID=o["id"]))
            for o in api.request(
                orders.OrderList(OANDA_ACCOUNT_ID, params={"state": "PENDING"})
            ).get("orders", [])
        ]
    except:
        pass


print("B=BUY S=SELL C=CLOSE Q=QUIT")
while True:
    cmd = input("> ").strip().upper()
    if cmd == "Q":
        break
    if cmd == "C":
        close_all()
        continue
    if cmd in MAP:
        send(cmd)
