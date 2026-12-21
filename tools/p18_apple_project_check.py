"""【模块职责】在无 Apple SDK 的环境逐个核对 Xcode 工程源和内置资源。
【上游入口与下游输出】读取本仓工程的 plist、scheme、OpenStep 工程及 Swift 语法树，输出仅静态证据。
【线程模型与不变量】不启动模拟器、不签名、不推断上机行为，不请求苹果开发者凭据。
【安全修改指南】语法树通过并非编译通过；实际安装、传感器、减亮和 Taptic 必须另测。
"""
import argparse
import json
from pathlib import Path
import plistlib
import xml.etree.ElementTree as ET

from openstep_parser import OpenStepDecoder
from tree_sitter import Language, Parser
import tree_sitter_swift

ROOT = Path(__file__).resolve().parents[1] / "cross_platform_runtimes"


def references(objects, phase):
    return [objects[objects[key]["fileRef"]]["path"] for key in phase["files"]]


def inspect():
    app = ROOT / "ios/input/Practice"
    project = app / "P18Practice.xcodeproj"
    with (project / "project.pbxproj").open() as source:
        doc = OpenStepDecoder.ParseFromFile(source)
    objects = doc["objects"]
    root = objects[doc["rootObject"]]
    target = objects[root["targets"][0]]
    phases = {objects[key]["isa"]: objects[key] for key in target["buildPhases"]}
    files = references(objects, phases["PBXSourcesBuildPhase"])
    if sorted(files) != ["AppDelegate.swift", "PracticeAssets.swift", "PracticeView.swift"]:
        raise ValueError("Swift source membership mismatch")
    folders = references(objects, phases["PBXResourcesBuildPhase"])
    if len(folders) != 1 or (app / folders[0]).resolve() != (ROOT / "mobile/touch_practice").resolve():
        raise ValueError("bundle folder is not the shared touch source")
    scheme = ET.parse(project / "xcshareddata/xcschemes/P18Practice.xcscheme")
    if any(b.attrib["BlueprintIdentifier"] != root["targets"][0] for b in scheme.iter("BuildableReference")):
        raise ValueError("scheme references another target")
    prefs = plistlib.loads((app / "Info.plist").read_bytes())
    grammar = Parser(Language(tree_sitter_swift.language()))
    for name in files:
        if grammar.parse((app / name).read_bytes()).root_node.has_error:
            raise ValueError("Swift parse error: " + name)
    return {
        "scope": "Linux static project and Swift grammar only; not Apple SDK typecheck, simulator, signing, or device",
        "swift_sources": sorted(files),
        "project_objects": len(objects),
        "scheme": "P18Practice",
        "shared_bundle_files": sorted(p.name for p in (app / folders[0]).iterdir() if p.is_file()),
        "phone_orientations": prefs["UISupportedInterfaceOrientations"],
        "ipad_orientations": prefs["UISupportedInterfaceOrientations~ipad"],
        "motion_permission_explanation": bool(prefs.get("NSMotionUsageDescription")),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = inspect()
    with args.output.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
