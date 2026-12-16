"""从事件库生成可核对的中文研究报告。收益以单次交易为单位。"""
import json

from src.breakout import HORIZONS, RULES


def pct(value):
    return "—" if value is None else f"{value * 100:+.3f}%"


def report(db, filename):
    query = db.execute
    start, end, n, days_ranked, picks, covered = query("""
        SELECT min(day),max(day),count(*),sum(ranked>0),sum(selected),sum(covered) FROM days
    """).fetchone()
    count, bonds, entries, stock, scored = query("""
        SELECT count(*),count(DISTINCT code),count(entry_sec),count(stock_60),count(score) FROM events
    """).fetchone()
    settings = {k: json.loads(v) for k, v in query("SELECT * FROM settings")}
    lines = [
        "# 突破＋爆量事件研究",
        "",
        f"{start} 至 {end} 共 {n} 个缓存日，{bonds} 只债触发 {count} 次，"
        f"其中 {entries} 次有入场参考价，{count-entries} 次未在时限内成交。"
        f"正股一分钟收益覆盖 {stock} 次，可完整评分 {scored} 次。",
        "",
        "## 形态与爆量质量",
        "",
        "下表按固定 3 分钟退出比较。每次机会单独计算，允许重叠。"
        "毛收益使用成交参考价，净收益扣除双边滑点及佣金。所有均值按已配对样本计算。",
        "",
        "| 条件 | 事件 | 有效 | 平均毛收益 | 平均净收益 | 净胜率 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    groups = [
        ("全部", "1"),
        ("A 平台突破", "kind='A'"),
        ("B 回踩再突破", "kind='B'"),
        ("C 连续加速", "kind='C'"),
        ("其他上穿", "kind='other'"),
        ("前 15 秒量速 ≥ 2 倍", "volume_15 >= 2"),
        ("前 15 秒量速 < 2 倍", "volume_15 < 2"),
        ("瞬时量比 < 5", "volume_ratio < 5"),
        ("瞬时量比 5 至不足 10", "volume_ratio >= 5 AND volume_ratio < 10"),
        ("瞬时量比 ≥ 10", "volume_ratio >= 10"),
        ("正股近一分钟上涨", "stock_60 > 0"),
        ("正股近一分钟持平或下跌", "stock_60 <= 0"),
        ("同池其余转债均涨幅为正", "peer_gain > 0"),
        ("盘前入选且有逐笔", "in_pool=1"),
        ("低于 50 分", "score < 50"),
        ("50 至 59 分", "score BETWEEN 50 AND 59"),
        ("60 至 69 分", "score BETWEEN 60 AND 69"),
        ("70 至 79 分", "score BETWEEN 70 AND 79"),
        ("80 至 89 分", "score BETWEEN 80 AND 89"),
        ("90 分以上", "score >= 90"),
    ]
    for label, condition in groups:
        total, valid, gross, net, win = query(f"""
            SELECT count(*), count(net_180), avg(CASE WHEN net_180 IS NOT NULL THEN gross END),
                   avg(net_180), avg(net_180>0)
            FROM events e LEFT JOIN exits x ON x.event_id=e.id AND x.rule='time3'
            WHERE {condition}
        """).fetchone()
        rate = f"{win:.1%}" if valid else "—"
        lines.append(f"| {label} | {total} | {valid} | {pct(gross)} | {pct(net)} | {rate} |")
    lines.extend(["", "## 入场后的净收益", "",
                  "| 持有秒数 | 有效事件 | 全部 | A 平台 | B 回踩 | C 加速 |",
                  "|---:|---:|---:|---:|---:|---:|"])
    for seconds in HORIZONS:
        field = f"net_{seconds}"
        values = query(f"""SELECT count({field}), avg({field}),
                      avg(CASE WHEN kind='A' THEN {field} END),
                      avg(CASE WHEN kind='B' THEN {field} END),
                      avg(CASE WHEN kind='C' THEN {field} END) FROM events""").fetchone()
        lines.append(f"| {seconds} | {values[0]} | " + " | ".join(map(pct, values[1:])) + " |")
    lines.extend(["", "## 退出规则与仓位约束", "",
                  "左侧独立模拟所有可成交事件。右侧只选 A、B 两类，价格 100～200 元，"
                  f"同时最多 {settings['MAX_POSITIONS']} 只，单债每天最多 2 笔。"
                  "同秒优先成交额高者，再按代码排序。同一只债全天同一压力位（±0.1%）只做一次。"
                  f"硬止损或结构失败后冷却 {settings['COOLDOWN_MINUTES']} 个交易分钟。"
                  "已入场但缺离场行情的交易单列，剩余当日占用名额。",
                  "",
                  "| 退出方案 | 独立笔数 | 独立净均值 | A/B 成交 | 未结 | A/B 净均值 | 最差单笔 | 硬止损 / 失败 / 移动 / 到时 |",
                  "|---|---:|---:|---:|---:|---:|---:|---|"])
    names = {"time3": "3 分钟", "hard3": "3 分钟＋硬止损", "fail3": "3 分钟＋硬止损＋失败",
             "trail3": "3 分钟＋硬止损＋移动", "dynamic3": "3 分钟全规则", "dynamic5": "5 分钟全规则"}
    for rule in RULES:
        total, solo = query("SELECT count(*),avg(net) FROM exits WHERE rule=?", (rule.name,)).fetchone()
        stats = query("""SELECT count(net),sum(status='unresolved'),avg(net),min(net),
                      sum(reason='hard'),sum(reason='failure'),sum(reason='trail'),sum(reason='time')
                      FROM decisions d LEFT JOIN exits x USING(event_id,rule)
                      WHERE d.rule=? AND status IN ('traded','unresolved')""", (rule.name,)).fetchone()
        done, unresolved, mean, worst, *counts = stats
        reasons = " / ".join(str(v or 0) for v in counts)
        lines.append(f"| {names[rule.name]} | {total} | {pct(solo)} | {done} | {unresolved or 0} | "
                     f"{pct(mean)} | {pct(worst)} | {reasons} |")
    lines.extend(["", "## 固定同一批入场，比较退出时机", "",
                  "以 3 分钟全规则实际选中的 A/B 事件为基准，逐笔替换退出规则。"
                  "这里不使用提前退出腾出的仓位，便于区分卖点与换手的影响。",
                  "", "| 入场形态 | 配对笔数 | 全规则净均值 | 只按时间 | 时间＋硬止损 | 再加移动止盈 |",
                  "|---|---:|---:|---:|---:|---:|"])
    for kind, n_pairs, full, timed, hard, trail in query("""
        SELECT kind,count(*),avg(a.net),avg(t.net),avg(h.net),avg(m.net)
        FROM decisions d JOIN events e ON e.id=d.event_id
        JOIN exits a ON a.event_id=e.id AND a.rule=d.rule
        JOIN exits t ON t.event_id=e.id AND t.rule='time3'
        JOIN exits h ON h.event_id=e.id AND h.rule='hard3'
        JOIN exits m ON m.event_id=e.id AND m.rule='trail3'
        WHERE d.rule='dynamic3' AND d.status='traded' GROUP BY kind ORDER BY kind
    """):
        lines.append(f"| {kind} | {n_pairs} | " + " | ".join(map(pct, (full, timed, hard, trail))) + " |")
    pairs, better, worse, recovered, diff = query("""
        SELECT count(*),sum(a.net>b.net),sum(a.net<b.net),sum(a.net<=0 AND b.net>0),avg(a.net-b.net)
        FROM decisions d JOIN exits a USING(event_id,rule)
        JOIN exits b ON b.event_id=d.event_id AND b.rule='trail3'
        WHERE d.rule='dynamic3' AND d.status='traded' AND a.reason='failure'
    """).fetchone()
    if pairs:
        lines.extend(["", f"在 {pairs} 笔跌回压力位的配对交易中，提前退出有 {better} 笔改善，"
                      f"{worse} 笔变差，{pairs-better-worse} 笔持平，平均差 {diff*100:+.4f} 个百分点。"
                      f"保留硬止损与移动止盈、取消结构退出后，有 {recovered} 笔由非正转为盈利。"])
    lines.extend(["", "## A/B 全规则按季度复核（3 分钟）", "",
                  "| 季度 | 平仓 | 净均值 | 盈利交易日 / 活跃日 |",
                  "|---|---:|---:|---:|"])
    for q, trades, net, win_days, active in query("""
        WITH daily AS (
            SELECT day, count(*) AS n, sum(net) AS result FROM decisions d
            JOIN exits x USING(event_id,rule) JOIN events e ON e.id=d.event_id
            WHERE d.rule='dynamic3' AND status='traded' GROUP BY day
        )
        SELECT substr(day,1,4)||'Q'||((cast(substr(day,5,2) AS INTEGER)-1)/3+1),
               sum(n),sum(result)/sum(n),sum(result>0),count(*) FROM daily GROUP BY 1 ORDER BY 1
    """):
        lines.append(f"| {q} | {trades} | {pct(net)} | {win_days} / {active} |")
    lines.extend(["", "## 口径与边界", "",
        f"- 事件库位于 [data/{filename}](../data/{filename})。events 记录候选和未来标签，"
        "exits 记录各规则成交，decisions 记录接受与拒绝原因，watchlist 是盘前候选。"
        "sec 为桶起点，signal_time 为桶闭合时刻。收益字段为小数，时间偏移为压缩午休后的交易秒。",
        f"- 时段按配置，使用前 {settings['PIVOT_LOOKBACK']} 根内最近 "
        f"{settings['RESISTANCE_FROM']} 个已确认峰值的最高价作为压力，当前收盘上穿压力上方"
        f" {settings['BREAK_BUFFER']:.2%}。当根成交额至少 {settings['MIN_BAR_AMOUNT']:,.0f} 元，"
        f"量比至少 {settings['VOL_MULT']} 倍，前 {settings['VOL_MA_N']} 根均量至少 "
        f"{settings['MIN_BASE_VOL']} 手。上午和下午分开预热。价格、板块、持仓不影响事件收录。",
        "- B 优先，首个爆量突破后 30～300 秒内回踩原位（最低成交收盘在 −0.3%～+0.1%），再爆量上穿。"
        "A 要求近 3 分钟振幅不超过 0.6% 且后半段收窄，压力附近至少两次有效成交相隔 30 秒。"
        "C 要求突破前两个 30 秒区间都涨，后段涨幅至少 0.3%。其余单独保留。",
        f"- 入场取信号后首个有量桶开价，等待最多 9 秒。买卖各计 {settings['SLIPPAGE']:.2%} 滑点、"
        f"{settings['COMMISSION_RATE']:.2%} 佣金，每笔约 {settings['ORDER_AMOUNT']:,.0f} 元。"
        "固定时距标签超 9 秒缺失，退出模拟则等待同一时段下一有量桶。"
        "止损按入场参考价跌 0.7%，连续两根有成交且相邻的收盘低于原压力位判失败，"
        "上涨 0.8% 后从最高成交收盘回撤 0.3% 触发移动止盈。MFE、MAE 为入场后 5 分钟毛浮盈与浮亏。",
        "- 评分只用于观察，结构、量能、正股、同池、动能、成交活跃度分别占 25、25、20、10、10、10 分。"
        "同池剔除本债。缺少正股一分钟或同池涨幅时总分为空。历史无盘口深度、指数和行业分时，"
        "成交活跃度及同池涨幅仅作代理。价格推动效率为当根收益除以成交额（每十万元）。",
        f"- 盘前筛选有 {days_ranked} 天可排序，累计 {picks} 个入选债日，其中 {covered} 个有 3 秒行情。"
        "按日线缓存中有历史的标的，以昨收乘成交量估算金额取前 30%，昨振幅至少 3%，"
        "近 5 日均额至少 5000 万元，昨收 100～200 元，至多 40 只。缺历史强赎、退市状态，"
        "盘前池仅作观察。历史标的池有幸存者偏差。",
        "- 结果是样本内研究，分组互有重叠，单笔均值与每日等权盈亏符号不等于账户净值。"
        "仓位模拟只约束名额、限次与冷却，未模拟实际委托队列、资金冻结、冲击成本或账户熔断。"])
    return "\n".join(lines) + "\n"
