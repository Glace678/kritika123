# 【模块职责】恢复原始 ActionList 已逐个证明的错误数字，不将普通错误数字解释成零。
# 【上游入口与下游输出】编译器/独立回读器共用原始 XML 树，原文件不改写。
# 【不变量】只有精确原版文件 SHA、类标识及唯一拥有动作匹配时恢复原生值。
# 【安全修改指南】新增条目必须有该类独立原生字段位置和至少两个不同已声明值的对照。
from hashlib import sha256

# 105 independently matched native ClassId/ActionId records, 420 explicit controls.
# PlayTime's float32 is eight bytes before the unique counted DownEnd next-action ID.
# Adjacent bytes and authored controls -1 and 0.1 match in each owning class.
# Pin the complete original bytes so no future version or lookalike is normalized.
NATIVE_PLAYTIME_SOURCES = {
    "Event_Jumping_Stone": "d32dda6193e91bee3bbe430205ac5f28054fb1e7c538415e16bc00536f13ff09",
    "Event_Statue_Gold": "b6a5f4e8e8f832967b9111462b7095c107e441fd2e13f28421d0a007f4ea73b5",
    "Event_Statue_Stone": "6936ed5f8b172eabf63de4e710c9f103ae96f051eb55aecb83dc055c9f144c8a",
    "Event_Statue_Truck": "1a236b04f368f647a1d91a002c7b75c7c5bbc82cfc7a24c7362f3cf89f417de6",
    "Gd_Balista": "c297a981f4b34fe5c6a89d33c022440836e82e25e0b51eb943d479e34390d789",
    "Gd_Balista_L": "480ba4e9646625e17ac89b59e058a46bc577b84d0eb8ea924ef86c4c98083515",
    "Gd_Cannon_02": "21552810fe961ced5a12f384e3fb5ece288d21f422200c16c7f9629b81eef865",
    "Gd_Tank": "3fd8df703d57eaf814e9cae1309c813adade4c5278cca103334666b795c4201d",
    "Gd_Tank_L": "40276abab88f95bc2c9cc49d39e98693e0ee876405c0f208efdb18108eaafd8c",
    "Gd_TempCannon_01": "267c00e36760c9fad1528484cb8835a2f27a1fd72980ade3f65f4fd49348eebc",
    "Gd_WarDoor": "6fdedf6b30b44eca96675fd1616cddb9025a5b98ffce2b2381e363c6803a07df",
    "Rg08Object_Stone": "39c985216dea2fe3a9afb052550e00f68e4f5abea66b58417f0c1297e9626468",
    "Rg08_Ed16_DevilEyeTower": "14489d6eab744f057ca5ebb2356ac22ed2a3c6ca5d7bd75adb63a6368a941e74",
    "Rg08_Ed16_DevilEyeTower_Sec04_0103": "1ce9fdaf9415b3d3eea07bf486c8484086ec6277779cae92e990d18afdd46526",
    "RgSp02_DarkSkeleton_coffin": "33b234b87f6131ac2deef43bb8b3011e0aa4020aba72e68795accde2c323e43f",
    "RgSp02_Statue_Stone": "8199de3120dc7dbacf4c83eec3ba34cfab2c11048d60ff86c462f204954f888b",
    "RgSp02_Statue_Truck": "6f5221709ace97d428ecfee6a4fa29ea018b8730bbdb92089bdbb1bafe25c84b",
    "RgSp02_WildBoar_Meat": "255fee4134738ecc61d6708391f62af51e1692be692ab3c48e173df1dab47c44",
    "Transformation_AirShip": "4bd916b39f2d4a7b1e40371e34fd8817781a36ebd6b76f2413992516fe421dc3",
    "Transformation_Alisha": "9abd4a768e08a2a5429473e7560668849d89e59a74b18646f28393a514dfedc2",
    "Transformation_Alkee": "7458bc69b4eb253caacd8fce53243596b527b07e292198e7a7bc8bb33eb86aad",
    "Transformation_Allmight": "e739466a3ac396f8c4d3d9fcde78568ca6d36c49ea677f03af624fb547619d0c",
    "Transformation_AncientAngel": "76f54ea02c92f946ff16549a8cf9ec5fa89cb57d94a64800c60c78d80c74525b",
    "Transformation_ArchAngel": "be430fd21aa0c4bf86e1bdf2f711939446edece4bf6d7873bfeb38fcd95632d6",
    "Transformation_Archsra": "cb0af37e98390e6cde20ea364573e86a743b99031ebbdaffe915985b9eaf96ae",
    "Transformation_Arendel": "cf16d9354c0a85fea60d69b5793db9bd95bd71367f45d15bb94456aa019b44c7",
    "Transformation_Ayuki": "476f649cdc36ec2418cb76dfe75321d8e55f02523d4bf698a43735568497c1b6",
    "Transformation_Balista": "84ab69292d849b67d64bb3fd0780a9764d405d4784532d8da6dbbfe0d4a57815",
    "Transformation_Baron": "3395086bc370a360b8c1dd995623519a56a1379345765fdd64d451b1897ca44f",
    "Transformation_Beastroid": "e67847a3aeb31edc1b0a19903e41e02c2751aeb597af38bcaf84382c92447ffc",
    "Transformation_Belladonna": "2541b998569eab72e0060fddac07aa739c2a4e32ea53a6a3544860c7943d31a6",
    "Transformation_BigHandBoss": "15d21925b821d55b668213635672adb893cd9201812b4a2243e02bbc1eec7745",
    "Transformation_BigHughTroll": "b16098a3eb1a67f9696e2ce197d2a47593872da7ccca22be0224154e23aac3ea",
    "Transformation_BlockGolem": "dcb08f48db3eb5f316d49f2ffb3e6403ee7683da2b4888a24d13cbeb298e9976",
    "Transformation_BookCase": "4b994d18e11c1f6b835053775e2b75813628af8a22617b17d2b52ad9c9e6a35b",
    "Transformation_Briky": "d3b2eb79ed638271045b3976e27a260e524122dff38489fbc85b804c2c609daa",
    "Transformation_Chrok": "2b761a394424ca30fd14b96c256a624d41ae23f6b00d69ce182bc2fa01b8fab3",
    "Transformation_CodexSpirit": "34a2edabc50785fb0254331ccf5a036e29f64cb6e4199039571613a1e22b6671",
    "Transformation_CrazyLantus": "c53c863848c506d9ac7bb0be46c3fdd38a2479c27820c8319f7ca378e177ab84",
    "Transformation_CrazyLantus_B": "4b728d14c8205ec2cdf88da8f889438df722a7a2036dd22e004c20668a43d601",
    "Transformation_Crocodile": "61688463a22314dd489bb80c18561b41d56f9f7062896dbd1cd0d895417adca1",
    "Transformation_CrocodileBoss": "5b9cf3f1fddc17dd7ab49f9ccc8c65016677a109a4dd359d2c276b644ed6dad6",
    "Transformation_CyborgArm": "f6973501ffe4d82d7ecd47985081a33390daffce9db95cb8b058b09c81f28157",
    "Transformation_DeadWalker": "ed253e161c661e25301bf27c38d5d1efdf9c37e74d7a0894fd01c25b36230b26",
    "Transformation_DeathKnight": "08ad596367241d620532c972cd361a78cc534c275abbbca7b3462fcafb148680",
    "Transformation_DevilAngel": "cfc9aa52742b4ab7b175ae8f53844187ae7c06a287971eafac08004c431efe35",
    "Transformation_Disassembler": "274788b57d16c87bfb55c9c98198767d05afc7e2bb48d154938f0050b0ad6049",
    "Transformation_DragonMonster_A": "e442606b030b58553c313b9c2b20fd9917c13bdc9135bd11afd0f1b331e3738d",
    "Transformation_DragonMonster_B": "9f1cc9159613579a26537ca718665d06eae774621675307d5fbcd97eb5f8f679",
    "Transformation_DragonMonster_C": "5c1f055ae06211b38cc395c8d365c6ed35f0f8ff237633f0baa70a20f43d5763",
    "Transformation_Dragon_01": "d8da8f8490a7e6f85611a780142a610eb7ee0a46bce20f3a1467ff999c110363",
    "Transformation_Dragon_02": "52ead40bf9e5a530f9b98dcc79338a3cbecdec97986e3f3d79a025e88efe60e9",
    "Transformation_Forge": "3ed751f55f5268eb0a7d2ecb122a487cc0b921bb77e7b1fb237e2fab00d34c63",
    "Transformation_FoxyLoli": "cb8027236b510e7ba33ada4847aec523043140d3a0b0540d9a7fb3ed2847d3f8",
    "Transformation_FrogShaman": "0e23e61c823a77835bc4dd82b749b4d0ca2442b4e230294ec8ef833b5a0ec436",
    "Transformation_GiantRat": "37b39d97a4128fa0e28fd788e47f7bbaf04a00faec5d6fc2deb501f96c40a9ec",
    "Transformation_GiantRobotNpc": "63e21d3c0dd1be48336be3a24ca395ba4ca492649fb54d55b42255eaa84ea59f",
    "Transformation_GiantScavengerSewer": "7a8309342dcbb3697487b05118820b7532b577c57d6eb3e066c4f77887a30707",
    "Transformation_GiantSpider": "f039f53edaa08b42702abd2ef08aaeb37a3e983836c220ae7f693852aa6ea79b",
    "Transformation_Glassias": "65eed80217d5be4df185e6b40e61045f6bdc1580eb687b1291e01c45653a1af7",
    "Transformation_GoblinFrontier": "0bdc1250124759d75c70af784dbf77bd9c41a228961d7f61f60ed7384279e93d",
    "Transformation_GoblinKulten": "15626a69505819cab27464d4b56265e1c63b5e7cc60e7cb6da3e7bcc63cf6183",
    "Transformation_GoblinKuyan": "6ae4948b4a2f51567dbbd0edb1bb4b8d79fc6b285c657615ce3af650c08ee9f9",
    "Transformation_GoblinTulzscha_A": "9764ce29a8aa135055f5e710e6a8b719a6433013442b2053f9f5f2951ceb2c69",
    "Transformation_GongMiRoe": "a370281c602e5bf0d1a14187fe216bae6a7874ed74744c0b354a7a1fd2def121",
    "Transformation_HarpyBoss": "e00ff804b393394abd70ed3b9e8a0ee98168ac1072387cbe664f2249fa7fc98a",
    "Transformation_HeavyDroid": "c9ab9fe3007aa426334ad8ac2cfc2d14cfdf808be00b15fce45dd68603143aa6",
    "Transformation_HellBlacksmith": "4159a7c4bde7065334f4ec4e96a649821d048776f0a7a8e7afb4d4f6fce95495",
    "Transformation_HellKnight": "9997bfe47d7a61fd60d817db67db1587454df7b2b20bc01066e132cf41fb1cc3",
    "Transformation_Hokam": "912e73d83601c3e3f2a4e2d4713ee04b73d934400bb2a7f3445889cb78e967ec",
    "Transformation_HolyAngel": "136ec39f3b2434fbe957626ac9578748497e2c3fec6a70a07e01b0b9d934ab20",
    "Transformation_Hotat": "99e67f56eb16b8779d2d7f5a920f5f0176a3db89e028886659993a5c531da22d",
    "Transformation_JecheonDaeseong": "a93b28f96732b1e3a685deec2d31517e8585eed00f25a806f9bde022e28350f4",
    "Transformation_Lava": "6df8aa977e47fead456c25a6d58d8a12094cf47651959d1b02515473b9cea77e",
    "Transformation_Lilith": "f14d6147c4bee99047bf22bf6d71c479f1aeb1106a86640ee77ab339c4f88e54",
    "Transformation_Marie": "a7bc2bbe3684ba65a0ce56ac97c7ba3c904497fcb9ae6c82a0cca981fdc1c448",
    "Transformation_MarionetteBoss": "81fc8c88a0320ba648c52035397cb595197d81cfb01d505da3a1301b088c819c",
    "Transformation_Mole": "e562b3c43c0486d8019c61f7440a7498a44ba7ab4314bc25932c4bb6eceeeddd",
    "Transformation_Mongbat": "1c03037b4630f4e24a868c44441bb2015e8ca7c7b8f93a3255c4aac7fcaecdf4",
    "Transformation_NagaBoss": "b860c7a5ed05da0b4a90e210e1a631dc8560348f56c255771a5d7ef93ad378f1",
    "Transformation_NavigationArrow": "0d17696dff6443ae977309ed01a1c71304a58e5b66667fba1f43183d60933b6a",
    "Transformation_OgreDriller": "64ffe85578058fcdbfc585cb615c5ae0cd06b4a9460d1ee400d293aa423a30dc",
    "Transformation_Paladin": "ebc6260544641757085fdda609b8f40b2cd2fd801532d73269066949b5c6df6b",
    "Transformation_Pig": "9d722b4fe110555edeaba42bac27f09a2cdda80eff0f814a13c91cbe1fcaf7eb",
    "Transformation_PirateBoss": "5b8860834ee0e168017570f1deaf5966fe5a22c72d580ea0ec5763fb2ce1c165",
    "Transformation_PirateGunnerBoss": "80c7ed67c3bab7fde5a0d58fd6584542c7eb031c7e1f38e24f68892629db9c56",
    "Transformation_PirateSkeletonBoss": "622c7961d9a3d471a03b7574bad4fd1d6674ba9e078bb8af995e61de13865bab",
    "Transformation_PyeongcheonDaeseong": "b02b1777b11ecde254f1e006163d020de4e82e3309f01cbba2a9ea2f5a6b752b",
    "Transformation_Rachel": "ed15fb44e7d964954faf62236cd861544798a7cbdb774377f470ec822f856ae6",
    "Transformation_Ribelle": "0ee88cf87f3add2c1ac3300fc132f1bbf6d10381def4f4c26957e63fff665855",
    "Transformation_RibelleGomDoll": "66f88420ed763aaf2986e1ee82ae48166f1804af920cd0a134273b9ce25301d1",
    "Transformation_RoaldTruck": "ca6b7cb8f5b7cfd516bfc08dae3caae5133b14b16fd366ca784a0da2bc0f117f",
    "Transformation_RocketMan": "27cf2fbaaecd35b78516abc6d22cb0ad8b7da6309ba7cf7bbbbc1e5bcf3c207e",
    "Transformation_Ryvius": "e5ffb5e35b10eee049ce2297bf02d498c8d72aa8199536f54c16bad98f95a461",
    "Transformation_SilenceAssassin": "2cb102204049ac74678e9812cbe0991b430f42eac0a5abe14717cccc81e2c8ef",
    "Transformation_SnowMan": "20c0e43be65f132266e4a0a4b93f965f576bef64c23fb5dbdaa6d7dd7b0b905c",
    "Transformation_Tank": "be9352d6c6ddacd8a8721305be178e61d8e15af4d3957c946941559a4a9d104c",
    "Transformation_Train": "d02288f6f2efcb8cb81585b0382fabcc2293c183b8d53c45ac501c94b7e160f8",
    "Transformation_Truck": "ee8ea0a6f6d502cf8ee1ac9be853a4ed70e20a969d13fdd3bdae26c8cf8282b6",
    "Transformation_Udan": "8cdd6ab01122ad864f9159294f3749bb14ef7743b0267469af7ae49faef3daf3",
    "Transformation_VampireKogwheel": "8b4676a8571a5bda9143f69ebd75e8ac2700ae33c2304842e523973b6f3af519",
    "Transformation_WingMan": "1c2e132b04eac098bd493623cd14ab8fb3ef18b11c8795991103a47bc875c5ef",
    "Transformation_WitchWyukia": "b21e2d08ba50d1ba671ee14cabfbeb2bb59d029e71b9be1c28c841ead82b2d73",
    "Transformation_XenoPope": "bdf53fc4481cc49d924e3c09907dbf867934cff32d0bfceffe09378ee53cb8d0",
    "Transformation_ZealotLeaderBoss": "def737c3ce191479e309db54bf7f247348b2277248f086e0f215083c07348128",
}


# Independently matched BlackWidow Counter_Attack: its three exact native controls
# locate float32 0.05 at the same field; only this original malformed stream is eligible.
NATIVE_PLAYTIME_OTHER = {
    "Rg08Boss_BlackWidow_Br": (
        "fcd5abb4e711c8f89c56f0c8dcefb1e79fe0a7a3da0531ed88c3b637800b6fae",
        "Counter_Attack", "0.05wwww", "0.05",
        "native_action_counter_attack_playtime",
    ),
}


# Native state entries also carry two adjacent float32 fields and generated textual
# StartTime/EndTime params. Same-class controls prove shape and exact native +0.
NATIVE_STATE_TIMES = {
    "Rg09_MiniGuardian_C": ("679186987707b4a4a0769b973e0b71118fb6dee4e566eac93d5b6581f587882b",
        (("MiniGuardian_C_Atk03a", "MoveToTargetPlayerFollow", "StartTime", ""),)),
    "Rg09_MiniGuardian_C_Easy": ("f85fc43227b157b9ebfde4dffb077e5b14d498dfee48484ad51ce7fcaf7488fa",
        (("MiniGuardian_C_Atk03a", "MoveToTargetPlayerFollow", "StartTime", ""),)),
    "Bg02Boss_BigHughTroll": ("b313b10d8ae43fcfd2e9016b2e761e77f32967177eab8024ab6f1509b172ff35",
        (("Bg02Boss_BigHughTroll_Atk06b", "MoveToTargetPlayerFollow", "StartTime", "0,5"),)),
    # Exact ClassId/ActionId, counted state ID, two float32 values and generated
    # StartTime/EndTime text independently agree. Other spellings and files remain strict.
    "Bg01Boss_Glassias": ("a2ebec88e6a1a54294ee7be8637332695ab60dd08eb96dba419bb44fcea63fb4",
        (("Bg01Boss_Glassias_Atk04a", "MoveToTargetPlayerFollow", "StartTime", "=-1"),
         ("Bg01Boss_Glassias_Atk04b", "MoveToTargetPlayerFollow", "StartTime", "=-1"))),
    "Bg01Named_GuardianGolem": ("17f19d7f8397c12e33d864418b0a61d7c01d4a494b0c4718398d815bf63ca221",
        (("Bg01Named_GuardianGolem_Atk01b", "MoveToTargetPlayerFollow", "StartTime", "=-1"),)),
    "RgSp02Boss_HeadlessKnight": ("db1169b6a87abe0fef6775a39a6742ca2e0b527f6c4e639f65baeea533698864",
        (("Run", "Move", "EndTime", "-"),)),
    "Bg01Named_HeadlessKnight": ("026eb213bfd9429f9e6d3cf492c90f9aec470c9a92665a0cf4a9e5898c635e40",
        (("Run", "Move", "EndTime", "-"),)),
    "RgSpNamed_HeadlessKnight": ("f3eab36f76be7393c0dc90aa56094c4aa88d4a1b4ae1e7734e349d0a5a6eeaa4",
        (("Run", "Move", "EndTime", "-"),)),
}


# Native ActionList: five exact ClassId/ActionId bodies, each value pair starts
# 16 bytes after the unique counted final authored BuffId/ConditionFunc.
# AddValue 15/50/100, PvP 0/10/30 and two distinct float32 times match.
# Three other original rows lack matching adjacent evidence and stay strict.
NATIVE_NP_GAUGE_OWNERS = frozenset(("F_SCYTHE_00", "SIDECHARACTER5"))
NATIVE_NP_GAUGE_TYPES = {
    ("F_SCYTHE_00", "301621d4ba0921e2bec5e323c57fb4ccf19ea154dcc5b9f3f06d26b49e721310"): (
        ("Revive", "0.1"), ("Revive_Scythe", "0.1"), ("PvpRevive", "0.1")),
    ("F_SCYTHE_00", "d522c7d9667d8bd22fe7cb0b12db4d8fbe5182cf381212b3d8cd7b47b79ae9d6"): (
        ("F_SCYTHE_01_BloodyCocon_Start_Imprinting_Set_02_03", "0.2"),),
    ("SIDECHARACTER5", "dea3df649219bf7d5f35e01d4c313ab47be6be4f6d9db1699aec1d7e82463b9d"): (
        ("Revive", "0.1"),),
}


def restore_native_action_gauge_types(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    ids = root.findall("Id")
    if len(ids) != 1 or ids[0].get("value") not in NATIVE_NP_GAUGE_OWNERS:
        return
    owner = ids[0].get("value")
    proven = NATIVE_NP_GAUGE_TYPES.get((owner, sha256(raw).hexdigest()), ())
    for action, value in proven:
        restore_proven_np_gauge(root, action, value)
    if counts is not None and proven:
        counts["native_action_np_gauge_float"] += len(proven)


def restore_proven_np_gauge(root, action, value):
    owners = [item for item in root.findall("Actions/item")
              if item.find("Id").get("value") == action]
    if len(owners) != 1:
        raise ValueError("Proven NP action owner no longer matches")
    fields = owners[0].findall("NPActionInfo[@type='Apple::Sdb::ActionInfo::NPInfo']/GaugeChangeTime")
    if len(fields) != 1 or len(fields[0]) or fields[0].attrib != {"type": "uint32", "value": value}:
        raise ValueError("Proven NP gauge source field no longer matches")
    fields[0].set("type", "float")


def restore_native_action_values(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    ids = root.findall("Id")
    if len(ids) != 1:
        return
    name = ids[0].get("value")
    state = NATIVE_STATE_TIMES.get(name)
    if state is not None:
        if sha256(raw).hexdigest() != state[0]:
            return
        for correction in state[1]:
            restore_proven_state_time(root, correction, counts)
        return
    if name == "DuelBoss_Yolana":
        if sha256(raw).hexdigest() == "161b1dd5cda2d75ce7d81a206c229e36c39b8ff3f71024edffd2b9c0a77a9783":
            restore_proven_override_probability(root, counts)
        return
    rotation = NATIVE_PLAYTIME_SOURCES.get(name)
    if rotation is not None:
        correction = (rotation, "RotationDown_Z_CW", "", "0",
                      "native_action_rotationdown_playtime_zero")
    else:
        correction = NATIVE_PLAYTIME_OTHER.get(name)
    if correction is None or sha256(raw).hexdigest() != correction[0]:
        return
    restore_proven_playtime(root, correction, counts)


def restore_proven_playtime(root, correction, counts):
    _, action, malformed, value, receipt = correction
    # The byte fingerprint binds the full header and all owning actions to the proof.
    owners = [item for item in root.findall("Actions/item") if item.find("Id").get("value") == action]
    if len(owners) != 1:
        raise ValueError("Proven action owner no longer matches its source")
    play_time = owners[0].find("PlayTime")
    if play_time.attrib != {"type": "float", "value": malformed} or len(play_time):
        raise ValueError("Proven native PlayTime source field no longer matches")
    play_time.set("value", value)
    if counts is not None:
        counts[receipt] += 1

def restore_proven_override_probability(root, counts):
    # Native Follow_Al and Follow_Al_Arena each store two counted ActionId/float pairs.
    # Three explicit controls (0.6, 0.6, 1.0) match at this position. The malformed
    # original Follow_Al_Walk probability is native +0, not a guessed complement.
    owners = [item for item in root.findall("Actions/item")
              if item.find("Id").get("value") == "Follow_Al"]
    if len(owners) != 1:
        raise ValueError("Proven override action owner no longer matches")
    choices = owners[0].findall("OverrideNextActions/item")
    targets = [item for item in choices if item.find("ActionId").get("value") == "Follow_Al_Walk"]
    if len(targets) != 1:
        raise ValueError("Proven override probability owner no longer matches")
    probability = targets[0].find("Probability")
    if probability.attrib != {"type": "float", "value": "0.a"} or len(probability):
        raise ValueError("Proven override probability field no longer matches")
    probability.set("value", "0")
    if counts is not None:
        counts["native_action_override_probability_zero"] += 1

def restore_proven_state_time(root, correction, counts):
    action, state, field, malformed = correction
    owners = [item for item in root.findall("Actions/item") if item.find("Id").get("value") == action]
    if len(owners) != 1:
        raise ValueError("Proven state action owner no longer matches")
    states = [item for item in owners[0].findall("States/item")
              if item.find("Id").get("value") == state]
    if len(states) != 1:
        raise ValueError("Proven timed state owner no longer matches")
    timer = states[0].find(field)
    if timer.attrib != {"type": "float", "value": malformed} or len(timer):
        raise ValueError("Proven native State time no longer matches")
    timer.set("value", "0")
    if counts is not None:
        receipt = "native_action_state_start_zero" if field == "StartTime" else "native_action_state_end_zero"
        counts[receipt] += 1
