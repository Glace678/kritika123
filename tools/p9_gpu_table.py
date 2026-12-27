"""【模块职责】标出硬件 XML 首张表的各厂商插入位置，不重排原文。
【上游入口与下游输出】档位编译器传入归一化 UTF-8；返回同一字节数组的范围和新增行。
【线程模型与不变量】偏移只在本次解析有效，空标签与普通闭合标签各自处理。
【安全修改指南】用含注释、同名旁表、自闭合子节点的输入检查边界。
"""
from xml.parsers import expat


def vendor_closures(data, vendors):
    """Expat reports byte offsets; comments, quoted attributes and unrelated tables are not vendor tags."""
    parser = expat.ParserCreate()
    depth = 0
    first_table_seen = False
    in_first_table = False
    vendor_start = 0
    closures = {}

    def opened(name, _attrs):
        nonlocal depth, first_table_seen, in_first_table, vendor_start
        depth += 1
        if depth == 2 and not first_table_seen:
            first_table_seen = True
            in_first_table = True
        if depth == 3 and in_first_table and name in vendors:
            vendor_start = parser.CurrentByteIndex

    def closed(name):
        nonlocal depth, in_first_table
        if depth == 3 and in_first_table and name in vendors:
            if name in closures:
                raise ValueError("ambiguous vendor " + name)
            end = parser.CurrentByteIndex
            # The offset follows "/>" for an empty tag, but points at "</name>" for a normal element.
            # A preceding child ending in "/>" is not the vendor's own start tag.
            empty_tag = data[end - 2:end] == b"/>" and data.find(b"<", vendor_start + 1, end) == -1
            closures[name] = (end - 2, end) if empty_tag else (end, end)
        if depth == 2:
            in_first_table = False
        depth -= 1

    parser.StartElementHandler = opened
    parser.EndElementHandler = closed
    parser.Parse(data, True)
    return closures


def new_vendor_items(branch, models):
    known = {row.find("key").get("value").casefold() for row in branch}
    added = {name: value for name, value in models.items() if name.casefold() not in known}
    xml = "".join(
        f'<item type="pair"><key value="{name}"/><value value="{value}"/></item>'
        for name, value in sorted(added.items())
    )
    return xml.encode("utf-8"), len(added)
