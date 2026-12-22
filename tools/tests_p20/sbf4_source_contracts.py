# 【职责】用独立手写夹具区分同文档确证与不可推断的缺省标量类型。
# 【输入输出】同一编译入口接收规范/缺标声明，核对二进制与独立回读；不依赖真实原件。
# 【不变量】不同父型或版本不能补空，同名容器、冲突类型与单个目击均不够。
# 【修改指南】真实原生语义仍由 W07/W10 复验，不因本测试通过宣称全部原包兼容。
from pathlib import Path
import sys
from xml.etree import ElementTree as XML
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_xml_bytes
from sbf4_roundtrip_verify import verify_bytes
from sbf4_source_types import restore_declared_peers


def row(declared="", value="4", version="", container=False):
    flag = ' type="' + declared + '"' if declared else ''
    attr = f' version="{version}"' if version else ''
    cell = f'<Count{flag} value="{value}"/>'
    if container:
        cell = '<Count type="array"><item type="uint32" value="1"/></Count>'
    return f'<item type="Game::Data"{attr}>{cell}</item>'


def document(*rows):
    return ('<allm><Rows type="array">' + ''.join(rows) + '</Rows></allm>').encode()


def test():
    raw = document(row("uint32", "7"), row(), row("uint32", "8"))
    explicit = document(row("uint32", "7"), row("uint32"), row("uint32", "8"))
    binary = compile_xml_bytes(raw)
    assert binary == compile_xml_bytes(explicit)
    verify_bytes(raw, binary, is_action=False)
    negative = [(row("float"),), (row("float"), row("uint32")), (row("float"), row("float", version="(2,0)")),
                (row("float"), row("float"), row(container=True))]
    for records in negative:
        sample = document(row(), *records)
        assert restore_declared_peers(XML.fromstring(sample)) == 0
        try:
            compile_xml_bytes(sample)
        except ValueError as error:
            assert "Untyped leaf" in str(error)
        else:
            raise AssertionError("accepted ambiguous type")
    print("SBF4: same-file typed siblings match byte-for-byte; ambiguous and mixed shapes refused")


if __name__ == "__main__":
    test()
