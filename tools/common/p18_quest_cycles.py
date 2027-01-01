"""【模块职责】只分析启用任务之间的结构环，不把 OR 备选环错当强制死锁。
【上游入口与下游输出】读静态图的节点及 AND/OR 边；给编年史汇总已知节点的环数量。
【线程模型与不变量】迭代排序，不递归、不预测职业等级、奖励、人物可接取状态。
【安全修改指南】结构环与生产端的最小不动点可达标志分开报告。
"""

from collections import defaultdict


def finishing(start, edges, seen, order):
    stack = [(start, False)]
    while stack:
        node, finished = stack.pop()
        if finished:
            order.append(node)
            continue
        if node in seen:
            continue
        seen.add(node)
        stack.append((node, True))
        stack.extend((parent, False) for parent in edges.get(node, ()) if parent not in seen)


def component(start, incoming, assigned):
    group = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in assigned:
            continue
        assigned.add(node)
        group.add(node)
        stack.extend(incoming.get(node, ()))
    return group


def count_cycles(db):
    reachable = dict(db.execute("SELECT id,reachable FROM quest"))
    edges = defaultdict(set)
    reverse = defaultdict(set)
    for child, parent in db.execute("SELECT child,parent FROM requirement"):
        if child in reachable and parent in reachable:
            edges[child].add(parent)
            reverse[parent].add(child)
    order = []
    seen = set()
    for node in sorted(reachable):
        if node not in seen:
            finishing(node, edges, seen, order)
    assigned = set()
    cycle_count = cycle_nodes = reachable_cycle_nodes = 0
    for node in reversed(order):
        if node in assigned:
            continue
        group = component(node, reverse, assigned)
        if len(group) == 1 and node not in edges.get(node, ()):
            continue
        cycle_count += 1
        cycle_nodes += len(group)
        reachable_cycle_nodes += sum(reachable[item] for item in group)
    return {
        "known_node_cycle_components": cycle_count,
        "nodes_in_known_cycles": cycle_nodes,
        "reachable_nodes_in_cycles": reachable_cycle_nodes,
    }
