"""【模块职责】把两个语言实现与原 XML 的独立 XPath 结果逐行比对，并读回真实隔离业务时钟。
【上下游】受许可的本地明文目录或经独立摘要核验的小包、工程自己的 JDK 产物；输出不含原始表或玩家记录的证据。
【不变量】只导出两个批准文件到新私有根。权重用十进制精确比，不用近似和代替每个奖励。
【修改指南】实测仅验证现有单机派遣/保留和早到拒绝；没有领取奖励或访问线上账号。
"""

import argparse
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
from time import monotonic
from types import SimpleNamespace
from lxml import etree as E
from common import p18_pet_expedition as ops
from common.p18_npc_sources import catalog_input_options


def independent(root):
    rules = E.parse(
        str(root / "Common/Database/PetExplorationInfo.xml"),
        E.XMLParser(no_network=True, resolve_entities=False),
    ).getroot()[0]
    get = lambda e, key: e.xpath("./" + key + "/@value")[0]
    values = ["META\t" + get(rules, "RepeatFactor") + "\t" + get(rules, "ReceiveSpecialRewardNeedItem")]
    costs = sorted(
        (get(p, "key"), get(p, "value")) for p in rules.xpath("./ReceiveSpecialRewardNeedItemCount/item")
    )
    values += ["COST\t" + k + "\t" + v for k, v in costs]
    for pair in sorted(rules.xpath("./Areas/item"), key=lambda p: int(get(p, "key"))):
        r = pair.find("value")
        duration = int(get(r, "Duration"))
        unit = r.xpath("./Duration/following-sibling::node()[self::comment()][1]")[0]
        assert unit.text.strip() == "분"
        values.append(
            "\t".join(
                map(
                    str,
                    (
                        "AREA",
                        get(pair, "key"),
                        duration,
                        60 * duration,
                        get(r, "NeedCharm"),
                        get(r, "RewardTableId"),
                        get(r, "Name"),
                    ),
                )
            )
        )
    for pair in sorted(rules.xpath("./RewardTable/item"), key=lambda p: get(p, "key")):
        for index, r in enumerate(pair.xpath("./value/item"), 1):
            parts = [
                "ROW",
                get(pair, "key"),
                index,
                get(r, "ItemId"),
                get(r, "Count"),
                format(Decimal(get(r, "Probability")), "f"),
            ]
            for tag in ("IsSpecial", "IsShowing"):
                raw = r.xpath("./" + tag + "/@value")
                parts.append(raw[0] if raw else "null")
            values.append("\t".join(map(str, parts)))
    return values


def jrun(args, klass, argv):
    cp = os.pathsep.join(str(x) for x in (args.jar, args.test_classes, args.libs / "*"))
    p = subprocess.run(
        [str(args.java), "-cp", cp, klass, *map(str, argv)], capture_output=True, text=True, timeout=6
    )
    if p.returncode:
        raise ValueError("Java native expedition verification failed: " + (p.stderr + p.stdout)[-850:])
    return p.stdout.splitlines()


def main():
    p = argparse.ArgumentParser()
    catalog_input_options(p)
    for key in ("java", "jar", "libs", "test-classes", "out", "evidence"):
        p.add_argument("--" + key, type=Path, required=True)
    args = p.parse_args()
    start = monotonic()
    args.out.mkdir()
    root = args.out / "Resource"
    name = "CN_PET_Nor_Piyoko_01_Bind"
    opts = SimpleNamespace(**vars(args), area=1, pet=name, list_rewards=True, export_clock_root=root)
    view = ops.inspect(opts)
    hashes = view["source_sha256"]
    args0 = [root, hashes[ops.REG], hashes[ops.PET]]
    canon = independent(root)
    actual = jrun(args, "org.jfzr.feature.StockPetInspector", args0)
    assert actual == canon
    ready = jrun(args, "org.jfzr.feature.Phase18PetClockProof", [args.out / "new-owner.sqlite", *args0])
    assert "P18-PET-CLOCK\t600\t72000\t300\t0\treopened" in ready
    assert [a["duration_seconds"] for a in view["areas"]] == [72_000] * 5
    assert [a["required_charm"] for a in view["areas"]] == [0, 40, 80, 120, 160]
    assert view["charm"]["cn_pet_rows"] == 455 and view["charm"]["base_charm"] == 0
    result = {k: v for k, v in view.items() if k != "reward_rows"}
    result.update(
        native_area_and_reward_rows_exact=len(canon),
        canonical_rows_sha256=hashlib.sha256(("\n".join(canon) + "\n").encode()).hexdigest(),
        reward_rows=sum(t["rows"] for t in view["table_summaries"].values()),
        listed_area1_rows=len(view["reward_rows"]),
        legacy_existing_ready_seconds=600,
        new_native_ready_seconds=72000,
        reopened_timers_identical=True,
        synthetic_owner_gold_before_after=[300, 300],
        granted_items=0,
        legacy_reward_still_not_native=True,
        original_client_ran=False,
        smoke_seconds=round(monotonic() - start, 3),
    )
    with args.evidence.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "native_area_and_reward_rows_exact",
                    "reward_rows",
                    "table_summaries",
                    "canonical_rows_sha256",
                    "synthetic_owner_gold_before_after",
                    "granted_items",
                    "smoke_seconds",
                )
            }
        )
    )


if __name__ == "__main__":
    main()
