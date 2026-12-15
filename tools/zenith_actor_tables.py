# 【模块职责】只解释角色部位配置、替换索引和网格链接三种原版声明。
# 【上游入口与下游输出】由模型索引按逻辑文件名选中，输出立即读取的默认项和由换装状态决定的候选项。
# 【线程模型与不变量】只读单个 XML 子树；不执行正则，不解释命令，不选择当前服饰。不把候选服饰当成默认外观。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增格式必须先证明字段及顺序，再加正反例。陌生 XML 应留作未知，不应猜测为资源。

from pathlib import PurePosixPath

from zenith_preload_sdb import require


PART = "PartConfigInfo"
LOOKUP = "ReplaceableMeshInfoTable"
VARIANTS = "ReplaceableMeshLink"


def actor_table(path):
    name = PurePosixPath(path)
    if not path.startswith("model/") or name.suffix != ".xml":
        return None
    if name.name == "partani.xml":
        return PART
    if name.name.startswith("replaceablemeshinfo_"):
        return LOOKUP
    if name.name.startswith("replaceablemeshlist_"):
        return VARIANTS
    return None


def shape(node, children):
    fields = [(child.tag, child.get("type")) for child in node]
    require(fields == children, "unsupported actor table fields")


def value(node):
    text = node.get("value")
    require(not len(node) and text and len(text) <= 1024, "ambiguous actor table value")
    require(set(node.attrib) == {"type", "value"}, "unexpected value attribute")
    return text


def unique_label(item, labels):
    key = value(item)
    require(key not in labels, "repeated part or variant name")
    labels.add(key)


def parts(node):
    shape(node, [("PartInfos", "array")])
    fields = [("Name", "wstring"), ("Regex", "wstring"), ("ExcludeList", "array"), ("IncludeList", "array")]
    known = set()
    require(0 < len(node[0]) <= 4096, "part count")
    for row in node[0]:
        require(row.tag == "item" and row.get("type") == "PartInfo", "not a part")
        shape(row, fields)
        unique_label(row[0], known)
        value(row[1])
        require(not len(row[2]) and not len(row[3]), "nonempty part mask requires review")


def pairs(node, suffix):
    require(0 < len(node) <= 4096, "invalid replacement count")
    labels = set()
    entries = set()
    for row in node:
        require(row.tag == "item" and row.get("type") == "pair", "not a replacement")
        shape(row, [("key", "wstring"), ("value", "resource")])
        unique_label(row[0], labels)
        name = value(row[1])
        require(name.casefold().endswith(suffix), "replacement type mismatch")
        entries.add(name)
    return entries


def table_links(node, source, resolve):
    kind = actor_table(source)
    require(kind and node.tag == kind and node.get("type") == kind, "actor table mismatch")
    if kind == PART:
        parts(node)
        return set(), set()
    require(node.get("version") == "(1,0)", "unknown actor table version")
    if kind == LOOKUP:
        shape(node, [("ReplaceableMeshInfoFilenames", "associative_array")])
        tables = {resolve(source, name) for name in pairs(node[0], ".xml")}
        require(all(actor_table(key) == VARIANTS for key in tables), "unexpected mesh link table")
        return tables, set()
    shape(node, [("DefaultMesh", "resource"), ("Meshes", "associative_array")])
    selected = resolve(source, value(node[0]))
    require(selected.endswith(".meshinfo"), "missing default mesh")
    options = {resolve(source, name) for name in pairs(node[1], ".meshinfo")}
    return {selected}, options - {selected}
