# 【模块职责】给 XML 中直接写入的韩文 locale 字段建立精确中文查表别名，不回写 XML 或 SDB。
# 【上游入口与下游输出】polish 先核对 36 份受影响原件及人工对照表，再在新建的离线字典末尾追加映射。
# 【线程模型与不变量】中文区域文件优先；同名键原翻译优先；数量、标签、数字、百分号与换行均需复核。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增目录须更新来源和术语，不能将读取静态表当成客户端渲染验证。

from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import unicodedata
from xml.parsers import expat

from . import words_descriptions, words_fixtures, words_world
from .catalog import is_sha256_hex, validate_clean_text
from .l155_encoding_audit_pr62 import audit_raw_bytes, check_text_cleanliness
from .l155_encoding_audit_pr65 import (
    assert_placeholder_parity,
    extract_placeholder_signature,
)
from .polish import HANGUL


FILES = {
    "Quest/Quest_Mentoring_CN.xml":
        "49cd24616bbaed9a4b527cca3388cb907a85ef9590da57077bc27e81d1892c09",
    "Buff/DarkstalkerBuff.xml":
        "f029e029e2710123654c2ba5c53c1afd5b3710df815268dea4608d77835f8143",
    "Buff/DoomBladeBuff.xml":
        "504fa0a28afe8bdeddbe362d3bfe40e366c89465d6c74502bddb970f2102ef5d",
    "Buff/ItemUniqueBuff.xml":
        "def10c129cf57c49a911b1b3a3ee8fff027f470d1d6da620d8d57f818ca7068e",
    "Buff/MonsterBuff.xml":
        "421443c26c2e901e13357a39a95eda4465a564062b6607b63f440f8436749dc4",
    "Buff/MonsterDebuff.xml":
        "95687f9826ac99dd98330eff9ae2b2d7a2364970e795e06154cc9ddd4ffce7be",
    "Buff/MonsterPattern.xml":
        "da50bfd6988fd7dfec126c3eaa18a9e53e906c3f4cdda336f94a8a6b0dfcbf9f",
    "Buff/PetBuff.xml":
        "37658161583b5119d313b82ec26b5be16f232ec63c4e2be92875a0cdf0a8ec02",
    "CheatInfo.xml":
        "ae9024b74a0187fdb5dc8f802034cb99e96e4c2114ed01977ddab517b99c008d",
    "EventOption/EventOption_Skill.xml":
        "bc96180d14f97e114dfe2cfe7771511d009f6bf48ebab762c6cda75c5a3eb6a7",
    "Item/Event_Consume.xml":
        "f339f0e8053e35d65e40b7f5fb501e6a8b251dc4ae8964d9d3f73fd854db117a",
    "Item/EventOption_PET.xml":
        "9d5fe109971a93ae9f0eb80eb26c5202f4629265f527637f5f3fc81bffccef5e",
    "Item/PetInfo.xml":
        "7461431dd211b9bd9712143ed6f37506d6db9ef903088c83abea00612012de83",
    "Item/Test_Avatar.xml":
        "bca32fe27d9831b30287b715efef70a563051c5ca01c6a2ce68ddd492b2bb203",
    "Item/Test_Consume.xml":
        "a7e6a4ece02b196f185c294aecdb37dd951b5728a75cbfe578a4fe38e60cf1b9",
    "NpcList/01_NormalNpc/Ep04Npc.xml":
        "5feacfb5092388ac001b5fc923a0bc74100732059a37302135b6ec3caa56cd50",
    "NpcList/04_NamedNpc/NamedBase/OneSector_NamedBase.xml":
        "73bf0ee9d0495d50fbd7b6083fc1e5e6f9baef8d69cc676bb7357621e875483a",
    "NpcList/09_SummonNpc/SummonNpcObject.xml":
        "c1570ca9929733343bf6de7e02c053c6bd427c7642f56a6d6d71aa698b66c15a",
    "NpcList/100_VehicleNpc/VehicleNpc.xml":
        "0fc829ae34a2bea630e4c12a9e4bc2564da7cbd4b2692ecd128a52b13674de9a",
    "NpcList/21_Object/Event_Object.xml":
        "346ac25ef8364d8ed6efede515b35491e7c3fc253bdc253ecba1f6515d7258b5",
    "NpcList/21_Object/Rg01Object.xml":
        "1cf682112acaee68fe908d445bae26fb3a2d00b223571a05c7b715c62a0b2688",
    "NpcList/21_Object/Test_Object.xml":
        "e02f8ce10ab02d055ec2bb50703f5378f0836010a5f079cba9b0dce558aa26a6",
    "NpcList/95_EventNpc/EventMonster.xml":
        "dcb5beaae7fead2579b51ab92a2cbca2bf3fb81ab6451666c1a82e6a6eb4892f",
    "NpcList/95_EventNpc/TransformationNpc.xml":
        "98b090413fea38534f0efdb61dc83e6d6874e770ac6f41689bd738aca6884587",
    "PlantInfo.xml":
        "0e8510c583ea0fdd999d2280f4e7d139b0aff5fe3fd39e124c18a00f017e0076",
    "Skill/TransformationMonster.xml":
        "e6597efc9b5442383f28da881743454d2c72c1c86b047ffcf2952a0902f2ead0",
    "Stage/EpEvent/PopUp/Advent_St02.xml":
        "1a37f1f7981039e3eb11a2ad6cda3123541e89eb6191ab169f62ce0b7ec960b7",
    "Stage/EpEvent/PopUp/Advent_St03.xml":
        "df77fa55aab7199fc747757a6e8a868fe55f5952a7a826b0e12533455eaa6231",
    "Stage/EpEvent/PopUp/Week_St01.xml":
        "a99311057461a13a3b8bb20b4a7c10bb39b533e3f18e4fcd6443e9b59e1ad60f",
    "Stage/EpEvent/PopUp/Week_St02.xml":
        "835665b20f89b33e92cf75e4b82eb638fff70c10674ea33a5c362b67b54eee0d",
    "Stage/EpEvent/PopUp/Week_St03.xml":
        "c048154f6abe9dcbaf06989f0738f1cad126bb2f02ac252ec46b19cb685a581a",
    "Stage/EpEvent/PopUp/Week_St04.xml":
        "065dc6d98a4329c0f43806adfccb7ca241a5241604ab2f69fb30a0afc3309b6e",
    "Stage/EpEvent/PopUp/Week_St05.xml":
        "3cef0d10c8e0c71e5bbd7a53ec24806a79378770ad0fcb5338263c1033c1b6d1",
    "Stage/Rg07/Rg07Stage32.xml":
        "17e0be0cfd90adb10267b3ed57df00605ae84cd295af88f1637c51da0c4ec5e6",
    "Stage/Test_Buff01.xml":
        "eb8c6cccbce179c01119853f958472af6cb8f7d8609201b5189745011661fd3b",
    "Village/RgBrVillage01.xml":
        "51300bacf7f8cc732227194b2a8c01de0d6315144c3d0916d4e79939bd051397",
}


def _validate_entry(key, value):
    if not is_sha256_hex(key):
        raise ValueError(f"Invalid SHA-256 dictionary key: {key!r}")
    validate_clean_text(value, allow_empty=False, allow_quotes=False)
    check_text_cleanliness(value, allow_newline=False)
    if QUESTION_RUN.search(value):
        raise ValueError(f"Untranslated placeholder in direct dictionary entry {key}")
    if _is_punctuation_only(value):
        raise ValueError(f"Punctuation-only degenerate direct dictionary entry {key}")
    sig = extract_placeholder_signature(value)
    if sig.errors:
        raise ValueError(
            f"Malformed placeholder in direct dictionary entry {key}: {'; '.join(sig.errors)}"
        )


def dictionary():
    result = {}
    for module in [words_world, words_fixtures, words_descriptions]:
        if result.keys() & module.WORDS.keys():
            raise ValueError("Overlapping translations")
        for key, value in module.WORDS.items():
            _validate_entry(key, value)
        result.update(module.WORDS)
    if len(result) != 688:
        raise ValueError("Missing translation review")
    return result


def numbers(value):
    return sorted(re.findall(r"[0-9]+(?:\.[0-9]+)?", value))


PERCENTAGE = re.compile(r"(?<![0-9.])([+\-−]?[0-9]+(?:\.[0-9]+)?)\s*[%％]")
QUESTION_RUN = re.compile(r"\?{3}")


def _is_punctuation_only(value):
    stripped = value.strip()
    if not stripped:
        return False
    return all(unicodedata.category(ch)[0] in ("P", "S") for ch in stripped if not ch.isspace())


def percentages(value):
    # Keep decimal precision and a negative sign; accept typographic equivalents across locales.
    return [token.replace("−", "-").removeprefix("+") for token in PERCENTAGE.findall(value)]


def pair(key, values):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Blank or empty direct translation key")
    check_text_cleanliness(key)
    digest = sha256(key.encode("utf-8")).hexdigest()
    text = values.get(digest)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Blank or empty direct translation")
    if QUESTION_RUN.search(text):
        raise ValueError("Untranslated placeholder in direct translation")
    if not _is_punctuation_only(key) and _is_punctuation_only(text):
        raise ValueError("Punctuation-only degenerate direct translation")
    if HANGUL.search(text) or any(symbol in key + text for symbol in ('"', "\r", "\n", "\t", "\0")):
        raise ValueError("Unsupported direct translation")
    check_text_cleanliness(text)
    if numbers(key) != numbers(text):
        raise ValueError("Numeric meaning drift")
    original = percentages(key.replace("프로보상", "%"))
    translated = percentages(text)
    if original != translated:
        raise ValueError("Changed percentage")
    assert_placeholder_parity(key, text)
    return text


def priority(name):
    # Deterministic CN-first traversal. A direct value has one exact hash, not a fuzzy fallback.
    return (not name.casefold().endswith("_cn.xml"), name)


def checked(root, name):
    path = root / name
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Original XML is missing")
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Review resource bounds")
    data = path.read_bytes()
    if sha256(data).hexdigest() != FILES[name]:
        raise ValueError("Review XML revision before adding aliases")
    audit = audit_raw_bytes(data, allow_leading_utf8_bom=True)
    if not audit["ok"]:
        raise ValueError(f"Encoding audit failed for {name}: {audit['issues']}")
    return data


class Direct:
    def __init__(self):
        self.values = dictionary()
        self.translations = {}
        self.counts = Counter()

    def element(self, tag, attributes):
        if attributes.get("type") != "locale":
            return
        value = attributes.get("value", "")
        if not HANGUL.search(value):
            return
        self.translations[value] = pair(value, self.values)
        self.counts[self.name] += 1

    def load(self, root):
        for name in sorted(FILES, key=priority):
            self.name = name
            data = checked(root, name)
            parser = expat.ParserCreate()
            parser.StartElementHandler = self.element
            parser.Parse(data, True)
        if self.counts.total() != 918 or self.counts.keys() != FILES.keys():
            report = self.diff_report()
            raise ValueError(
                f"XML corpus field count changed "
                f"(fields={report['xml_fields_total']}, files={report['xml_files_count']}, "
                f"missing={report['missing_count']}, orphan={report['orphan_count']})"
            )
        if len(self.values) != len(self.translations):
            report = self.diff_report()
            raise ValueError(
                f"Direct key coverage changed "
                f"(missing={report['missing_count']}, orphan={report['orphan_count']}, "
                f"missing_sample={report['missing_hashes'][:5]}, orphan_sample={report['orphan_hashes'][:5]})"
            )
        return self.translations

    def diff_report(self):
        expected_hashes = set(self.values.keys())
        translated_hashes = {sha256(key.encode("utf-8")).hexdigest() for key in self.translations}
        missing_hashes = sorted(translated_hashes - expected_hashes)
        orphan_hashes = sorted(expected_hashes - translated_hashes)
        by_source = {name: self.counts[name] for name in sorted(self.counts)}
        return {
            "dictionary_total": len(self.values),
            "translated_unique": len(self.translations),
            "xml_fields_total": self.counts.total(),
            "xml_files_count": len(self.counts),
            "missing_count": len(missing_hashes),
            "orphan_count": len(orphan_hashes),
            "missing_hashes": missing_hashes,
            "orphan_hashes": orphan_hashes,
            "by_source": by_source,
        }

    def evidence(self):
        return {
            "files": len(self.counts), "fields": self.counts.total(),
            "unique": len(self.translations), "bySource": self.counts,
            "testFields": sum(count for key, count in self.counts.items() if "test" in Path(key).name.casefold()),
            "scope": "Exact locale aliases only. No XML rewrite. Not proof of client rendering.",
        }
