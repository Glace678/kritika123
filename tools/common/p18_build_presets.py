"""【模块职责】按明文表逐职业生成可追溯教学参考，不把登记顺序或装备等级当毕业最优解。
【上下游】本地原表投影→32 职业各一份可分享的三阶段 JSON；所有候选显式按职业和等级筛选。
【不变量】前置技能先于目标，未给格子时用确定性职业可用候选；没有证据时装备或刻印栏留空。
【修改指南】推荐规则是教学编辑策略，不是原版收益或经济承诺；只接受注册的装备定义。
"""

import json

LEVELS = (15, 45, 70)
SKILLS = """
SELECT s.id,s.src,s.min_level,s.max_rank,s.learn_interval,s.owner,
 EXISTS(SELECT 1 FROM class_link k WHERE k.class_id=? AND k.kind='quick' AND k.target=s.id) quick
FROM skill s JOIN usable u ON u.id=s.id AND u.src=s.src
WHERE u.class_id=? AND s.kind='ACTIVE' AND (s.owner!='UNKNOWN' OR
 EXISTS(SELECT 1 FROM class_link k WHERE k.class_id=? AND k.kind='quick' AND k.target=s.id))
AND s.min_level<=? AND (SELECT count(*) FROM skill q WHERE q.id=s.id)=1
ORDER BY quick DESC,s.owner=? DESC,s.min_level DESC,s.id
"""
GEAR = """
SELECT i.id,i.src,i.min_level FROM item i
JOIN class_link c ON c.kind='category' AND c.target=i.category AND c.class_id=?
WHERE i.part='MAIN_WEAPON' AND i.min_level<=? AND i.max_level>=?
AND (SELECT count(*) FROM item x WHERE x.id=i.id)=1
AND i.src IN ('/Database/Item/Equipment_Default.xml','/Database/Item/Equipment_Quest.xml',
              '/Database/Item/Equipment_Shop.xml')
ORDER BY (i.id IN (SELECT target FROM class_link WHERE class_id=? AND kind='item'))=? DESC,
 i.min_level DESC,i.id LIMIT 1
"""


def skill_row(db, key, role):
    return db.execute(
        """SELECT s.src,s.min_level,s.max_rank,s.learn_interval FROM skill s
    JOIN usable u ON u.id=s.id AND u.src=s.src WHERE s.id=? AND u.class_id=?
    AND (SELECT count(*) FROM skill v WHERE v.id=s.id)=1""",
        (key, role),
    ).fetchone()


def add_tree(db, key, rank, role, level, learned, visiting):
    if learned.get(key, 0) >= rank:
        return True
    row = skill_row(db, key, role)
    if not row or key in visiting or len(visiting) > 20 or len(learned) > 22:
        return False
    src, minimum, maximum, interval = row
    if rank < 1 or rank > maximum or minimum + (rank - 1) * (interval or 0) > level:
        return False
    for prior, n in db.execute(
        "SELECT prior,rank FROM prerequisite WHERE id=? AND src=? ORDER BY rowid", (key, src)
    ):
        if not add_tree(db, prior, n, role, level, learned, visiting | {key}):
            return False
    learned[key] = rank
    return True


def select_skills(db, role, level, learned, early):
    r = list(db.execute(SKILLS, (role, role, role, level, role)))
    if not early:
        r.sort(key=lambda t: (t[5] != role, -t[2], t[0]))
    original = learned.copy()
    choices = 0
    for key, *_ in r:
        if key in learned:
            continue
        candidate = learned.copy()
        if add_tree(db, key, 1, role, level, candidate, set()) and len(candidate) <= 22:
            learned.clear()
            learned.update(candidate)
            choices += 1
        if choices == 2:
            break
    return [[k, n] for k, n in learned.items() if n > original.get(k, 0)]


def marks(db, role, skills, used):
    for key, _ in reversed(skills):
        row = db.execute(
            """SELECT i.id FROM imprint i WHERE target_class=? AND target_skill=?
            AND (SELECT count(*) FROM imprint x WHERE x.id=i.id)=1 ORDER BY i.id LIMIT 1""",
            (role, key),
        ).fetchone()
        if row and row[0] not in used:
            used.add(row[0])
            return [row[0]]
    return []


def quest_set(db, role, level):
    q = """SELECT m.set_id,i.id,i.part FROM set_member m JOIN item i ON i.id=m.item_id
    JOIN class_link c ON c.kind='category' AND c.target=i.category AND c.class_id=?
    WHERE i.src='/Database/Item/Equipment_Quest.xml' AND i.min_level<=? AND i.max_level>=?
    AND (SELECT count(*) FROM item dup WHERE dup.id=i.id)=1
    ORDER BY m.set_id,i.part,i.min_level,i.id"""
    sets = {}
    for name, key, slot in db.execute(q, (role, level, level)):
        sets.setdefault(name, {}).setdefault(slot, key)
    for name, slots in sets.items():
        n = db.execute(
            "SELECT min(pieces) FROM set_threshold WHERE set_id=? AND pieces>0", (name,)
        ).fetchone()[0]
        if n and len(slots) >= n:
            return list(slots.values())[:n], [name]
    return [], []


def preset(db, role):
    learned = {}
    previous = set()
    imprints = set()
    stages = []
    for n, level in enumerate(LEVELS):
        picks = select_skills(db, role, level, learned, n == 0)
        eq = db.execute(GEAR, (role, level, level, role, int(n == 0))).fetchone()
        gear = [eq[0]] if eq and eq[0] not in previous else []
        sets = []
        if n == 1:
            extra, sets = quest_set(db, role, level)
            gear += extra
        previous.update(gear)
        stages.append([level, picks, gear, marks(db, role, picks, imprints), sets])
    return [1, role, "原表三阶段参考", stages]


def generate(db):
    q = "SELECT id FROM native_class GROUP BY id HAVING count(*)=1 ORDER BY id"
    for (role,) in db.execute(q).fetchall():
        card = preset(db, role)
        raw = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
        db.execute("INSERT INTO preset VALUES(?,?)", (role, raw))
