# 【模块职责】核对双词库中用于隐去身份、战力的问号，不以战斗门槛冒充推荐值。
# 【上游入口与下游输出】将两份 XML 的实际字段、源词库 SHA 与中文词条键交叉匹配，不改 XML。
# 【线程模型与不变量】只读固定修订版；精确匹配区域、说话人、字段类型与键值。
# 【安全修改指南（供人类与轻量 AI 阅读）】若出现对应 _CN 文件，必须优先审查地区数据，未经核对不得复用旧范围。

from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree


CONTROL = {
    "FontConfig.txt": "69c87a113450f830e90b937b2172aa68b8d4ad57364b3f1c39991dab5cddb33c",
    "ArenaInfo.xml": "73a954e42d700be43a2c729d885762c73302a925b2ea14271066c6d9e898a6be",
    "CinematicDialogInfo.xml": "99dbcb41b3d6ef20676f38ed073bab2505931312cfb362bd506d0abc82c6ff91",
}
SPEAKER = "CinematicDialogInfo.CD_Rg09Village01_001.TellerName_3"


def stage_key(index):
    return f"Stage.RgEx_Arena.Sector{index:02d}.RecommandDPS"


def expected():
    keys = {SPEAKER}
    keys.update(stage_key(index) for index in range(1, 21))
    keys.update(stage_key(index) for index in range(100, 181))
    return keys


def required(source, name):
    path = source / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular source file")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != CONTROL[name]:
        raise ValueError("Source revision needs review")
    return raw


def xml_source(source, name):
    cn = Path(name).stem.casefold() + "_cn.xml"
    if any(item.name.casefold() == cn for item in source.iterdir()):
        raise ValueError("Regional source has priority, review new revision")
    return ElementTree.fromstring(required(source, name))


def arena(source):
    root = xml_source(source, "ArenaInfo.xml")
    stage = root.findall("ArenaInfo/StageId")
    if len(stage) != 1 or stage[0].get("value") != "RgEx_Arena":
        raise ValueError("Arena identity")
    references = {}
    for item in root.findall("ArenaInfo/SectorInfos/item"):
        if item.get("type") != "Apple::Sdb::ArenaInfo::SectorInfo":
            raise ValueError("Unexpected sector type")
        sector = item.find("SectorId").get("value")
        node = item.find("Name")
        key = node.get("value")
        if node.get("type") != "locale" or key != "Stage.RgEx_Arena." + sector + ".RecommandDPS":
            raise ValueError("Arena locale field")
        if key in references:
            raise ValueError("Repeated arena locale field")
        references[key] = int(item.find("RequiredDPS").get("value"))
    if set(references) != {stage_key(i) for i in range(1, 21)}:
        raise ValueError("New arena sector range")
    return references


def speaker(source):
    root = xml_source(source, "CinematicDialogInfo.xml")
    nodes = [node for node in root.iter("TellerName") if node.get("value") == SPEAKER]
    if len(nodes) != 1 or nodes[0].get("type") != "locale":
        raise ValueError("Unexpected speaker field")


def controls(source):
    speaker(source)
    referenced = arena(source)
    raw = required(source, "FontConfig.txt")
    targets = expected()
    by_key = {}
    for line in raw.decode("utf-8-sig").splitlines():
        if not line.startswith('tr "'):
            continue
        key, _, rest = line[4:].partition('" = "')
        if key in targets:
            if key in by_key or rest != '???"':
                raise ValueError("Ambiguous source meaning")
            by_key[key] = "推荐战斗力：未知"
    if set(by_key) != targets:
        raise ValueError("Incomplete parallel dictionary")
    by_key[SPEAKER] = "神秘人"
    evidence = {
        "controlSha256": CONTROL, "unknownSpeaker": 1,
        "arenaXmlReferences": len(referenced),
        "arenaWithoutDirectArenaXmlReference": len(targets - referenced.keys() - {SPEAKER}),
        "requiredDpsDistinct": len(set(referenced.values())),
        "recommendedPowerGuessed": False,
    }
    return by_key, evidence
