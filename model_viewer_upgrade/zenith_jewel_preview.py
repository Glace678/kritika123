# 【模块职责】展示原版宝石目录的等级、形状和原始属性，不推导装备可镶嵌性。
# 【上游入口与下游输出】私有只读原 XML 与同版静态库，经工坊配方页输出 JSON 目录。
# 【线程模型与不变量】启动时验证原件与唯一关联；网页不访问库，不更新任何角色状态。
# 【安全修改指南】保持原系数和操作符，禁止根据形状或名字推断槽位、概率或实战数值。
from contextlib import closing
from decimal import Decimal
from hashlib import file_digest, sha256
import json
import sqlite3
import xml.etree.ElementTree as ET

from zenith_recipes import key, read_local, require


XML_SHA = "2818529bdb591e53c1b9000774c3310cea31996e9ae19420cc541ddd7f41d817"
CATALOG_SHA = "8190daa3c526925b9b60be9544ca0968419a3b236e8b2c8e43464814108ef56e"


def configure(path, catalog):
    if path is None and catalog is None:
        return None
    require(path is not None and catalog is not None, "provide both original jewel inputs")
    raw = read_local(path, 256 * 1024)
    require(sha256(raw).hexdigest() == XML_SHA, "different original jewel definition")
    rows = [entry(row) for row in ET.fromstring(raw).findall("./JewelInfo/item")]
    identities = {(row["itemId"], str(row["level"]), row["shape"], row["statusType"]) for row in rows}
    item_ids = {row["itemId"] for row in rows}
    require(len(rows) == len(item_ids) == 289, "duplicate or missing original jewels")
    require(matches(catalog, identities), "original catalogue join differs")
    return json.dumps({
        "schema": "zenith.jewel-catalog.v2", "entries": rows,
        "xmlSha256": XML_SHA, "catalogSha256": CATALOG_SHA, "compatibleSlots": None,
    }).encode("utf-8")


def entry(row):
    item = row.find("Id").get("value")
    key(item)
    level = int(row.find("JewelLevel").get("value"))
    shape = row.find("ShapeId").get("value")
    status_type = row.find("StatusTypeId").get("value")
    require(1 <= level <= 8, "unverified jewel level")
    raw_status = row.findall("./Statuses/item")
    require(len(raw_status) == 1, "unsupported jewel status count")
    values = {node.tag: node.get("value") for node in raw_status[0]}
    require(set(values) == {"Id", "IncreaseType", "Value"} and values["IncreaseType"] == "ADD",
            "unsupported jewel status fields")
    require(Decimal(values["Value"]).is_finite(), "nonfinite authored value")
    return {"itemId": item, "level": level, "shape": shape, "statusType": status_type, "status": values}


def matches(catalog, identities):
    path = catalog.resolve(strict=True)
    require(path.stat().st_size == 151207936, "expected reviewed static catalog size")
    with path.open("rb") as source:
        require(file_digest(source, "sha256").hexdigest() == CATALOG_SHA, "different static catalog")
    sql = """
        SELECT j.Id,j.JewelLevel,j.ShapeId,j.StatusTypeId
        FROM JewelInfo j JOIN ItemInfo i ON i.Id=j.Id
        JOIN JewelCategoryInfo c ON c.Id=j.ShapeId
        WHERE j.src_file='Item/JewelInfo.xml' AND i.UsableInfo_UseEffect='JEWEL'
        """
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        rows = connection.execute(sql).fetchmany(290)
        return len(rows) == len(identities) and set(rows) == identities
