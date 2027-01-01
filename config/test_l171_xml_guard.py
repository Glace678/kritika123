"""【模块职责】提供 L171 离线门禁共用的安全 XML 解析与大小写折叠重复子节点检测原语。
【上游入口与下游输出】被 test_l171_config_schema_gate、test_l171_physx_envelope、test_l171_p9_profile_parity 统一调用，输出 ElementTree 根节点。
【线程模型与不变量】纯无状态只读解析；对 <!DOCTYPE>/<!ENTITY>、全部 Expat DTD/外部实体回调及同父节点大小写折叠重复子节点零容忍抛 ValueError。
【安全修改指南】运行 python3 -m unittest discover -s config -p "test_l171_*.py" -v 复核；严禁放宽 DTD/XXE 或大小写折叠去重检查。
"""

from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

EXPAT_FORBIDDEN_HANDLERS = (
    "StartDoctypeDeclHandler",
    "EntityDeclHandler",
    "UnparsedEntityDeclHandler",
    "ExternalEntityRefHandler",
    "NotationDeclHandler",
    "ElementDeclHandler",
    "AttlistDeclHandler",
)


def parse_safe_xml(raw: bytes, source: str) -> ET.Element:
    collapsed = raw.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in collapsed or b"<!ENTITY" in collapsed:
        raise ValueError(f"{source}: forbidden DTD/XXE declaration in byte stream")
    parser, stack = expat.ParserCreate(), []

    def reject_dtd(*_args):
        raise ValueError(f"{source}: forbidden DTD/XXE handler triggered")

    def on_start(name, _attrs):
        if not stack:
            stack.append((name, {}))
            return
        parent_path, seen = stack[-1]
        folded = name.casefold()
        if folded in seen:
            raise ValueError(
                f"{source}: duplicate XML child <{name}> (conflicts with <{seen[folded]}>) under {parent_path}"
            )
        seen[folded] = name
        stack.append((f"{parent_path}/{name}", {}))

    for handler in EXPAT_FORBIDDEN_HANDLERS:
        setattr(parser, handler, reject_dtd)
    parser.StartElementHandler = on_start
    parser.EndElementHandler = lambda _name: stack.pop()
    try:
        parser.Parse(raw, True)
        return ET.fromstring(raw)
    except (expat.ExpatError, ET.ParseError) as exc:
        raise ValueError(f"{source}: malformed XML ({exc})") from exc


def parse_safe_xml_file(path: Path, source: str | None = None) -> ET.Element:
    return parse_safe_xml(path.read_bytes(), source or str(path))


def require_xml_attrs(node: ET.Element, expected: frozenset[str], ctx: str):
    actual = set(node.attrib)
    if actual != expected:
        raise ValueError(f"{ctx}: attribute mismatch missing={sorted(expected - actual)} extra={sorted(actual - expected)}")
