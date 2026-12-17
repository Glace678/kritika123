# 【模块职责】只补静态界面可辨的控件名和状态名。不推断动态前缀、金额变量、聊天命令或错误参数。
# 【上游入口与下游输出】独立读取固定版本的影片常量，逐项验证引用与术语，再输出给语言覆盖工具。
# 【线程模型与不变量】常量只读；未证明经过翻译函数的直接标签必须单列为候选，不计入真机通过数。
# 【安全修改指南（供人类与轻量 AI 阅读）】版本变化应逐项复核，不删除摘要校验，不改影片或替换命令字符串。

from hashlib import sha256
import re

from .movie import Inventory
from .polish import HANGUL, signature

MOVIE_SHA = "fead4f58e99b058c25e9f40940a92f62a96581d32d8795ff9f60644959e62d21"
NAMES = {
    "UiAs.Common.Unknown": "未知",
    "UiAs.Enum.BankType.BankType.STASH": "储物箱",
    "UiAs.Enum.EquipPartType.EquipPartType.AETHERARTIFACT_CRYSTAL1": "秘藏水晶槽 1",
    "UiAs.Enum.EquipPartType.EquipPartType.AETHERARTIFACT_CRYSTAL2": "秘藏水晶槽 2",
    "UiAs.Enum.EquipPartType.EquipPartType.CATALAPIS_CRYSTAL1": "魔核水晶槽 1",
    "UiAs.Enum.EquipPartType.EquipPartType.CATALAPIS_CRYSTAL2": "魔核水晶槽 2",
    "UiAs.Enum.EquipPartType.EquipPartType.TALISMAN_CRYSTAL1": "护身符水晶槽 1",
    "UiAs.Enum.EquipPartType.EquipPartType.TALISMAN_CRYSTAL2": "护身符水晶槽 2",
    "UiAs.Enum.EquipTabCategory.EquipTabCategory.AVATAR_LOOK": "时装外观",
    "UiAs.Enum.MessageCommandType.MessageCommandType.YELLGM": "管理员喊话",
    "UiAs.Enum.MouseCursorType.MouseCursorType.ESSENCE": "精华",
    "UiAs.Enum.MouseCursorType.MouseCursorType.FIXED_IDENTIFY": "定向鉴定",
    "UiAs.Enum.MouseCursorType.MouseCursorType.IMAGEBOOK": "图鉴",
    "UiAs.Enum.MouseCursorType.MouseCursorType.RIGHT_CLICK": "鼠标右键",
    "UiAs.Enum.QuestStateType.QuestStateType.INACCEPTABLE": "不可接取",
    "UiAs.EquipCategory.GetEquipableClassInfo.FWARRIOR": "女剑士",
    "UiAs.EquipCategory.GetEquipableClassInfo.LOLITA": "次元之女",
    "UiAs.ParallelMazeStageLayer.OnStageEnterFailed": "无法进入平行迷宫",
    "UiAs.PopupWindowType.AUTO_BATTLE_STAGE_CARD_POSITION_LAYER": "自动战斗阵位",
    "UiAs.PopupWindowType.AUTO_BATTLE_STAGE_CARD_SELECT_LAYER": "自动战斗选卡",
    "UiAs.PopupWindowType.AUTO_BATTLE_STAGE_RESULT_LAYER": "自动战斗结算",
    "UiAs.PopupWindowType.AUTO_BATTLE_STAGE_UI": "自动战斗",
    "UiAs.PopupWindowType.GUILD_SIEGE_LOBBY_SCENE": "公会攻城大厅",
    "UiAs.PopupWindowType.GUILD_SIEGE_SCORE_BOARD_LAYER": "公会攻城计分板",
    "UiAs.PopupWindowType.GUILD_SIEGE_STAGE_UI": "公会攻城战",
    "UiAs.PopupWindowType.TalismanPopup": "护身符",
    "UiAs.Protocol_Validate.ValidateUse.INVALID_REQUIRE_ITEM": "所需道具不符合条件",
    "UiAs.Protocol_Validate.ValidateUse.INVALID_TARGET_ITEM": "目标道具不符合条件",
    "UiAs.RaidStateType.CLEAR": "已通关",
    "UiAs.RaidStateType.FAIL": "挑战失败",
    "UiAs.RaidStateType.PLAYING": "战斗中",
    "UiAs.RaidStateType.PLAYING_WAIT": "等待开战",
    "UiAs.RaidStateType.WAIT": "等待中",
    "UiAs.TitleWindow.NpcCondition.FEMALE": "女性",
    "UiAs.TitleWindow.NpcCondition.MALE": "男性",
    "UiAs.TitleWindow.Race.BEAST": "野兽",
    "UiAs.TitleWindow.Race.DEMON": "恶魔",
    "UiAs.TitleWindow.Race.DRAGON": "龙族",
    "UiAs.TitleWindow.Race.GOLEM": "魔像",
    "UiAs.TitleWindow.Race.HUMAN": "人类",
    "UiAs.TitleWindow.Race.INSECT": "昆虫",
    "UiAs.TitleWindow.Race.LYCANTHROPE": "兽化人",
    "UiAs.TitleWindow.Race.MAGICCREATURE": "魔法生物",
    "UiAs.TitleWindow.Race.NATURALMONSTER": "自然系怪物",
    "UiAs.TitleWindow.Race.PLANT": "植物",
    "UiAs.TitleWindow.Race.ROBOT": "机械",
    "UiAs.TitleWindow.Race.SOUL": "灵魂",
    "UiAs.model.constant.ItemCombineType.CREST_TRACE": "纹章印记",
}
DIRECT = {
    "4761d1b6bd1f38d1be8374fe800a6251b7a3dd27908033d764aace73494eff21": "高级特权",
    "b78ec68f498e0863985379d37caf50ba33c0a80cd237bffd063e01ae06dd4745": "会员制",
    "ad7db1b5afb280e9f15aac1a3da3d05b6b97af538a33ea27705996d30e55ef98": "小地图",
    "6471507e62106df93467cb1362cf1723a6f0051362534eecf4e0ab9e8734418b": "特殊任务按钮",
    "daf887ad7df0c716d197a15fdcbbb2beeeed7317e310c338922b73c1318ef2fa": "扩展快捷栏",
    "6ef4c22e839f0a4d4705ce0457a0e8beb19d4b476b48f9a1f94591cb52a0bd63": "技能快捷栏",
    "bc2eda75a1734cd35f93bafe6934a25cf5f86cc3ccc1fcef83050eed96e0717b": "消耗品快捷栏",
    "3fd590ee095b94c15d3543183dbbd6a1c11807c93dc0c9604ab31bef08c460c7": "疲劳值槽",
    "02dd5d96433ee665ee63872c396acdc37ea8dda571b630bd50daaa5d919cc7cd": "魔剑士·魔剑解放",
    "74a48788b1012f49dfbaf1b6bbeb1906ec7e3281605087893f03d7b8fea0900d": "实例进度条",
    "1d361783dd7abb5312a2a0aff1f6f88d488fbd6ac67edb88dade36673928c365": "契约道具图标",
    "435b402d250d6e75aa8651143fb303554d33c7d0f5d1f17b459d3b7e658b9d87": "增益状态栏",
    "785fc63e0312b1306db26ed6fcb33957cec55df0612c4d9a0d2bd75cfb9d9284": "减益状态栏",
    "29985c640ca8bc875763d428e2ed4412c6e3d7607b46c234e3e4549e739b9eed": "感叹号提醒",
    "edfda02cc7fccd521b4b59d5f81c1698300ed4c7a3682520615dea3e3e394027": "图标提醒",
    "764d7c9e1445843e21051868f8d08cbf4940965188fb6b26c7bded4e01db10dd": "技能提醒",
    "1ac0b9c5dc5cc694ca0ce31409fa15840dbb0bcb17685a0271c4eb98f06ca884": "被动技能冷却",
    "668fa7313325536d831ee5bec2b37613196025332cc49a9a093bc8f75af2c7b5": "快捷菜单",
    "0755bb16f998d303d2c60685acddf2dc00d416374950c3936caf99571ed74381": "鼠标",
    "e29840f7b47bf09f8615c86a463aea07152ca71e9073af3e52c923613a8b57f8": "魔核",
    "7ed441436f0973134e53d55c01cf266a3964388bc708bb77f527aad0c20571cc": "任务",
    "8717c4a8b887ab1d430cf59edfc4c60d751d2678dfd2b3ef37225ae03fb311fb": "聊天",
    "d1d7fd9c53896aa47c749f6b88b1b4ff76c22029eaa5c0d0456a337d75b6b175": "公会战",
    "47012e3e27e08b5ce4327191101af66e3a7b12398eecf520fd00efb37853bb62": "对战锦标赛",
    "8cc096f62a2aeac2c96ac2d0346d70f960e13a81ae753a230f27dc9a615a2998": "姿态",
    "6202c9560e0c57425b7a87e88afeecea34ef649a4295f4f7153adfd233343a65": "暴击加成",
    "62d08c54f0033da2bf9ef04bf651d69c4f6b75e11296520002ef28afb5b956d3": "战斗",
    "81abf55e8f1a6093913695c1dba57490df219f197cbab276e6a9252af685f30f": "世界",
    "841c3a46aaf4a5e5e05e58cc2fd7ba13f1ec8bb64d844624edbe0dbcb6d5eca9": "使用限制",
    "83b651b85e13a22556de8bf75e768a0141aa45b58239072aa2d11e3a7ed4172a": "移动",
    "976d37728f17ec718645fd3588a1bb87277c8938c03e29e12f5b81ae2f8ef4a4": "道具",
    "893f3d9463683c71bf5eeca6a25c54fac365b5dbd5d7b69bbc0f5e82f5f72c70": "重置",
    "2a84c94ce3470ab2e486d581aa2f1e5b1f4b831f1b6b092ef6786c16b9d57ee6": "技能",
    "e658be44502565b0239c5c51b0cd99f4f7a8a20b2f0e3b8bc02aca7b92ba62dc": "每日",
    "6b6e1bf0381af41fdf908a4766b92dfdd7620c5394b25da9e56b75c92fbdda3b": "角色信息",
    "ffaff83c1add47ba672f93c291a31f4ca8303eaeb8875917c848b64b266edaba": "网吧",
    "2991f61ced07a61e82f4b66ec330b106efa81d6bd622bcfd0650e8a819554f9a": "其他",
}


def original(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != 1069433:
        raise ValueError("Unexpected interface path or length")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != MOVIE_SHA:
        raise ValueError("Unexpected interface revision")
    return Inventory(raw)


def checked_names(references):
    terms = dict(NAMES)
    if not terms.keys() <= references.keys():
        raise ValueError("Unreferenced labels")
    for key in references:
        digest = sha256(key.encode("utf-8")).hexdigest()
        if digest in DIRECT:
            if not HANGUL.search(key) or not re.fullmatch(r"[\uac00-\ud7a3 A-Z]+", key):
                raise ValueError("Not a literal label")
            terms[key] = DIRECT[digest]
    if len(terms) != len(NAMES) + len(DIRECT):
        raise ValueError("Missing direct labels")
    for key, value in terms.items():
        if key.endswith(".") or signature(value) or HANGUL.search(value) or not value.strip():
            raise ValueError("Invalid UI label")
    return terms


def include(path, xml):
    if path is None:
        return xml, {}
    ui = original(path)
    terms = checked_names(ui.actions.uses)
    if terms.keys() & xml.keys():
        raise ValueError("UI alias conflicts with a data definition")
    report = {
        "sha256": ui.digest, "namedLabels": len(NAMES), "literalCandidates": len(DIRECT),
        "observedStaticReferences": sum(ui.actions.uses[key] for key in terms),
        "limits": "Static names only; no changes to SWF. A string may not be looked up by the native client.",
    }
    return {**xml, **terms}, report
