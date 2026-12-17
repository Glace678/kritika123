# 【模块职责】简体中文对照表，键为 XML 明示语言字段原值 UTF-8 的 SHA-256，非原始文本。
# 【上游入口与下游输出】仅由 direct 模块在本机重建直接映射；保持测试道具、活动说明和真实可玩内容分离。
# 【线程模型与不变量】此表不包含原版资源或玩家数据；原测试人员称谓改为组别别名。
# 【安全修改指南（供人类与轻量 AI 阅读）】修订须对照对应 XML 的字段和单位，不能按术语片段盲目替换数字。

WORDS = {
    # Quest/Quest_Mentoring_CN.xml / MainTitle
    "b6e6f1d5cfce855ad95bccb055d056549ceed0aafbf6f368f17f1c13a62ba1b8":
        "[临时]进入指定副本",
    "b2cb80174df42d9a4a981f50e6b87c56e06dd432440f91d65628e872349cba59":
        "[临时]通关指定副本",
    # Buff/DarkstalkerBuff.xml / Name
    "d0d81cdb0132e7435d7fb3e51ac0a252e5d50955953681b7ba97c5a99458281d":
        "影踪追击普通攻击测试",
    # Buff/DoomBladeBuff.xml / Name
    "9b2bdaf621739d7c23c07c6abc1a0bd4a2d310541892fdddd59997a35713c121":
        "EX·丧乱惊魂·灭专属演出修正减益",
    # Buff/ItemUniqueBuff.xml / Name
    "145e98f3f356ecf54816a8960f818542ed2ef19a9f9b8155995b8a96931f49d8":
        "5 件套增益",
    "145daad1f160bb7a4614f42be4d93d65382acfa41ad4bbca76ce87ee717db4c3":
        "属性抗性降低",
    "5904044e7d4a8d3b7fc5b857ba67a7f6c8e00100a3f24dec2e5ec265f2bacd7a":
        "EX 地面效果",
    "74f8fe987ceec91989c55faccfe64133a5028c4290ef2635128c8234dd9ac659":
        "攻击速度与移动速度降低",
    "1f08efad267f1d09f7b041f70e30a49662444293af0cad567e0c8d5bcfaad90a":
        "追加伤害",
    # Buff/MonsterBuff.xml / Name
    "57dcba2305f55bf64128aba2e394da793f29bfda8ebf4466c1f9de71e2330151":
        "蛛卵精华",
    "b791181af1bc0e327d97a2e3e71eead932830192dcf1f728f754620dc1652cd6":
        "[紫色]每受到一定伤害就会反击",
    "c7abaec4f267014fe0eea31140ff7d676b9f568ad7c96f5051571d7166b434b9":
        "[绿色]根据队伍人数发动追踪攻击",
    "fdf51340195ed4ca03d6abe31a9e3c4d1e5ca1bdb046a665aa587d9780a69a49":
        "[蓝色]减少魔力",
    "954f536861723395f257b3a4c8d869940718cf74fb089e99faa7742c2853c8f7":
        "[蓝色]范围魔力削减",
    "6efcb97cfe43213382ab11e159738b7a5e5a575c91332c7821d53e09a5f44a0c":
        "[黑色]召唤黑暗魔导师",
    "48bdf720b2515420eb26390957a5b791ce90ffae9e2bb7b2c0b382019eb9549d":
        "移除红色效果",
    "747355233c57e3ee436a2c713fe63fe0db51c5b25d53c34add7246d48f104eca":
        "受到的伤害增加",
    "08091a6ca2d72fb8048388f3713546c3c8502efc0c00a0df248fc89e16738604":
        "[临时]梦魇",
    "49ab5b0602e0e96cab4853067497067637292e74c1c6fc246d46ea4ead66c238":
        "答对了！",
    # Buff/MonsterDebuff.xml / Name
    "15ca33ed42d091af4cec2a69d29c3ef0b6a6d15629afe5d38e26299da4d7ef7f":
        "[临时]狂信徒机制检查增益",
    "ca7aaf2ad45f52f70fa262b20eb9d0017269f642a05e30e77ae95daac93999ac":
        "[临时]祭坛启动增益",
    "1b15e7e655233b0e36945906ad6fd4a313bdabe3a78ca594dbe7903f70e854fb":
        "[临时]解除机制增益",
    # Buff/MonsterPattern.xml / Name
    "851b586899ca305e23e1cc9e5d2d658dff6005062ff8e9e4fddf98a5eb495c48":
        "动作切换",
    # Buff/PetBuff.xml / Name
    "db01c057c24935d7e97c3c7a21ba4d8b4084cd8541a58f05a6e63093f0114c46":
        "血妖姬·生成判定",
    "344039e346eae972d287084c655f3d93c7ded6a0163d6d8925a4c696145292d6":
        "年幼灵岚舞姬·生成判定",
    "dd0c90158f1f1a13fdc20fee459cb8b13f5996b76b805bb33bf62cd57a079d8d":
        "命中时为自身施加增益",
    # CheatInfo.xml / item
    "b3dac47abb6bd53b5c3acd28b07f50f06c8b8d887babd86ebaa15e93a6952280":
        "错误日志文本",
    "876b18aab0b9aaca2b0da83bbaedd9c466d11e99dca755e290c2b1a34022fba5":
        "惊喜商城是否开放",
    # CheatInfo.xml / Description
    "28d9afcda7d3d60a688df6f094aa44a186d6f9c96922492f5dc29713c1109ba4":
        "开启惊喜商城（输入调试指令 5 秒后生效）",
    "0e7c2ee14e4f17a0eddb99c496da85f0af6f322ade49cb6a024bdfbb68d98562":
        "查询惊喜商城积分",
    "48ba97ffbdca33b8b2dedcd3ea19d3dfb3983cd9b06a189e5597897110f9c811":
        "修改新版签到天数并立即获取奖励",
    # EventOption/EventOption_Skill.xml / Desc
    "0fc298c49bdb30037189ac46ac2371c4ae4236e4e0644ed571bcb7a7db42be30":
        "新调试模式增益",
    # Item/EventOption_PET.xml / Name
    "a6b1cdd8f98035b4a00418d7a9f7acc04f3d086c9ea04d40e35bca83f105928d":
        "[临时]科幻龙（进化前）技能名称",
    # Item/EventOption_PET.xml / Desc
    "658f3704bf67b5a3e5cb1976ffcd98cb12c6114e032faf2a84323cd253e8ae69":
        "[临时]科幻龙（进化前）技能说明",
    # Item/Event_Consume.xml / Name
    "e34f24b93fa5532b001bcaf979f6059986f7ef50348d2f802c8f6aa16f78fb87":
        "获得 50 点无期限安全强化积分",
    # Item/Event_Consume.xml / Desc
    "081e9684ff87f2ba9c8cff7e59a0884f004c19f53a42f742d3cc052ba823fd2e":
        "获得 50 点安全强化积分",
    # Item/PetInfo.xml / Name
    "be4c96200a579d7a7143133df9436527c459f14f8fcd115444bca30121ad8f7f":
        "[临时]科幻龙",
    # Item/Test_Avatar.xml / Name
    "c34c6e4fb5f7763d095c141ab26b036863ffbb8657099c24a3482309eb45af26":
        "测试上衣",
    "d35d194042e454a17594791c1f082ef7e16d349c6ba88b8c2cd1d750b5c74ed8":
        "测试下装",
    "1bc0aa12105127055d0d6237ad5cd3cf7b090005ff5c6be75b3d19a624f94578":
        "测试手套",
    "787ecaeb78882017d049530575efa9f4af810b2ca77415a0e03b332bb723ba6f":
        "测试鞋子",
    "f9343005aec52d6120d338abc4339352efdda397de86957fda02b49b2b932279":
        "测试头部",
    "c9d1bb17ff5081ac945edc955d209a7cd790ddece3bd2934c9828722d97d87a4":
        "测试面部",
    "b5ae68e16c201e602ef4f6e4cf219b546ab922b1409a033c738371b11ebbf0c0":
        "测试背饰",
    "91b0bcc4b35a0fc55ef095306eb00494652b698419af359f43704de95639e0dc":
        "测试上衣装饰",
    "07d5f9dd821211608d5718fc39a4b497faac21cd1909fd0dc2baddfc11846f5f":
        "测试下装装饰",
    "5c273d33b5692e532cf082f13992c472d1e9597d11b90239772859d3aabb9140":
        "测试足迹 1",
    "ed2f3fe3a8186f4e5a7f4395f41673ec2dd963f0496866cb2b150cc6c93894ad":
        "测试足迹 2",
    # NpcList/01_NormalNpc/Ep04Npc.xml / Name
    "c414eb0615c92f03daf2c96c4ad72b9598672c62c97165a5aa58002184f28268":
        "尸体",
    # NpcList/04_NamedNpc/NamedBase/OneSector_NamedBase.xml / Name
    "59b455d2fcfae3a9c247679d3d4372c054a7a72209da4f050a9f96f12f7b8046":
        "[蓝色]范围魔力吸取",
    # NpcList/09_SummonNpc/SummonNpcObject.xml / Name
    "e5817ea8efab3a308343f9d81cb0cfebec9bdbd277ea92e97982ba4e3bd91e9b":
        "[临时]落石",
    # NpcList/100_VehicleNpc/VehicleNpc.xml / Name
    "e5ba769ab9f4ec121f264d257df413fa6300dce16439a0b2607ffddf55644aaf":
        "浮游岛（梅花）",
    "1e60345a1379b0e16c1deea82b81942d7b6c77ae5804f6423825bfdaf8ed9964":
        "浮游岛（樱花）",
    "6010fb6649ecfa287366a0b0b95ae2128422bec2857bf6ee8d22ebaa19878de4":
        "浮游岛（椰树）",
    "188963020afaf02dbd78ddfe14f9d287a8d4f28001f95a09273eff6018f9e1f8":
        "浮游岛（雪人）",
    "3ea4cb8360cb934f03e1214e94e3993174ce7db1194ab8495a6a978353305bf1":
        "浮游岛（度假）",
    "ac9305321866f3e1d8d230e8a3c8ee46c1d5130066ee51eca878e7a88c8ba7f3":
        "浮游岛（圣诞）",
    "97b05da42d4936c9c7c74a7324f7f87825154883cd13940e9e60d052b377aebf":
        "圣狼 01",
    "51524beb6d65f13a7a948435e548f23db1e0b1d8afc24bca38542022caebd1ca":
        "胖小鸡 1",
    "f78d472d667198958b039b4ab7edb9f676463dcb86df7f678a546e93e73d269f":
        "红光筋斗云",
    "4e45514aeb5389ffa028ad894bfc57cd32c6c2bbc76c32f46ad0d24e89052fe1":
        "白雪筋斗云",
    "b94bc8c2d1ddf4dde72c66a1a8c537387fa3e12ceff193dd9ce2b59642154afc":
        "金光筋斗云",
    "c8719e30a8abc5bd5cad7902c1cac6c358cc230ff371e9ed0b48f45f611c074f":
        "白鲸",
    "b5afffa21b1d38c2488feeea738775b3dd074355fa8bd9cbb528dca011cef26c":
        "黑鲸",
    "e13414519ff0c578aec010512e32497f6687af97b1235614564f49903040576f":
        "国庆坐骑 A",
    "bdf87d10c0f09a2564b3a9b60a177993ddf188ac5aa49b1e1f7b2782aa4a0185":
        "国庆坐骑 B",
    "7a07336d12e7eff20c788eb3d1fd7a8ffff1fbaa0f49a22cf30efa6ba607813a":
        "国庆坐骑 C",
    "e7db28e26c2d1c9bc749c4a59d9024e080412845357e5ba9c7a2b5dbfbdf0305":
        "国庆普通坐骑 A",
    "cc1cadabda9dd33845822481c0515568f376ee900c829ee89c7cf5b0eaefbf13":
        "国庆普通坐骑 B",
    "aac22664ad7a45086c6b1bcdf68a12a030e3bea59a01729b192911d00744f555":
        "国庆普通坐骑 C",
    "f104d533571a32f2c6f3b47fd08d0e7983379aa3266e18a80137e76055a99daf":
        "竞速摩托 A",
    "e8d16b7f25d27e9961edd33f68febf7c660983f2fb83a55ab9aac899f986cd56":
        "竞速摩托 B",
    "a9d3a27f8e5abada9410c73b6012479b77ac86c9f80ef123043068dc230c08eb":
        "冰霜天马 A",
    "b8ee31816e51bcfd61f4fd1f2072351b6c0f28a0db33081ac73f0e14033d531a":
        "冰霜天马 B",
    "840cc0143a0aa1f041f077297fecae03a0925d6f7300879d7fcb8ff24cb150ae":
        "水牛 A",
    "3a1d4d8df4aceff4ea59aa6a3279c28044fd019b7e4641521649d12f649a1f7e":
        "水牛 B",
    "30f3c8174b166901325d1113df5fce960bd69c129ae86ce2f02c35b54f263974":
        "水牛 C",
    "dfacc9c67f97028236c7513ac68c2cb879a75755c89723bffe0cd6a9b2d85564":
        "猛犸象 01",
    "cebac9a4d6f693e142af9c5e4a3e33989b36d2b1459cf34b9121981a4ce71336":
        "猛犸象 02",
    "7de69d5762b848f23bb16dc48a166afcc94f9e9f98a4c986689844bb861599a6":
        "猛犸象 03",
    "ef4f3eac9c75b748ed701881e40c85c84e38e21e0632a17fa0a54cab6b6a2b4d":
        "猛犸象 04",
    "f63dd60fa6c2eb4cc46541f5db6a8d3b5ca6998c2450dee633abc727f7d86ccf":
        "踏浪战马 A",
    "670204def06f03b082adfdf2831d29692cb78d7b5ea4ca14b5361780a2855e52":
        "踏浪战马 B",
    "a5bef843104504b6f339864b304ae0d24297aeda1e05c0a60c6419881fa33b8b":
        "踏浪战马 C",
    "815c4218ad01edae263b6b9cbe7e4bc770db337a3efb591adf1afc739754ab18":
        "水之精灵 A",
    "5b40fcc77bf182ebc200cc7ff135af851713c00924f27e6383f97ebfecdea15f":
        "水之精灵 B",
    "300bfe6abc0961b87b0fff80697ab2396c8acde52e47b37ee88f24dadc48e5d5":
        "水之精灵 C",
    "c60b6ca99461c35d23ec422e06511c4d69abf2f2bb024b50f97a07966ccb8337":
        "披甲凤凰 A",
    "fa06db5eb01466d0cb7059d11e7575fb221196968bdcf005531439c933b5d467":
        "披甲凤凰 B",
    "9a4b9a7b0b3ca5db60ee6d1f4b434b31c2c4eb8d60e1686cb89c4800ed519a61":
        "披甲凤凰 C",
    "6cb8b5c2c448fef3714ca87639393845aff8effbe64c9f3706975536995fc2b3":
        "太翼天鹤 A",
    "77d5fd5792467525fafeadfc4fcc891e3a9128a1068bffd0f6a43076543d32a0":
        "太翼天鹤 B",
    "f55baaee30aa36f3cf3111f73c78525d0472afae3158b1c09d13f16956a45b95":
        "太翼天鹤 C",
    # NpcList/21_Object/Event_Object.xml / Name
    "f8aaf4f12d6958d50c56358bd3ef9a24b88e71b985317eff7b311214982b7e1e":
        "增益卡车",
    # NpcList/21_Object/Rg01Object.xml / NickName
    "100fc5784dbb4ee59fba5d4ffa152e4c87ebb15a104ec07aa7724f9ce8c2aa2e":
        "刃武者教学副本",
    # NpcList/21_Object/Rg01Object.xml / Name
    "85c2c89e9c07f0b9096a793f540afc48216c916bbf5dcacf91b3490153bef996":
        "岩块 1 号",
    # NpcList/21_Object/Test_Object.xml / Name
    "45eead70504465053dcc541c2447ae26dde0b28c4e0f0359b1979d09aedad15f":
        "抗性测试物体 1",
    "a672e03fe189ddb7658365d0d05a636e199cb997fec257ddbf5019c532a683ef":
        "抗性测试物体 2",
    "879419888fe2d40575820523d82846b5de54cb06dbf0b68121a657dd4ad3cca9":
        "战斗力排行座椅",
    # NpcList/95_EventNpc/EventMonster.xml / item
    "b4403a770237ed85c0c03900720e985bdc93fb6ec5a551775edac7adcd536c87":
        "[临时]呼，呼！放马过来！让你见识一下我的厉害！",
    # NpcList/95_EventNpc/TransformationNpc.xml / Name
    "84054287a18a8ee7f057f6761fc05eca64b33de53ff44dabefb5199caeec7563":
        "巨鳄解戮恩",
    # PlantInfo.xml / Name
    "644eb6572ae4c16be55149640c24a407d4636eafcb9fd09dc45d042d54c11b4d":
        "玄英小鸡",
    "4097ca470b6d1e572339d3ed067c97e29b9081a4922c8b1719a6849916a3f131":
        "小鸡成长阶段 1",
    "ccdf5d4da224af6c9e664f20ff2746a0f1588688ac6990e49178bd77d294df2e":
        "小鸡成长阶段 2",
    "7ccddd41e3391e5588e37150f25c225b6f1d76066b9c21ae3b0666ed1cbd58c1":
        "小鸡成长阶段 3",
    "b69fe95a3cffcc05433a561eb80360ae5bd3315d31c11b81031ae27d3d541e00":
        "小鸡成长阶段 4",
    "75dae68be58e592cc99e81a6b0f3878cdb523a8ebb525178b3f50b11d9f9f286":
        "小鸡成长阶段 5",
    "b9b76ec30b0e57d1605a1593f487e155d171ee70a568da663414abc5723b7bd7":
        "养成第 1 季",
    # Skill/TransformationMonster.xml / Name
    "17d4f444f5d61b2070a3a87ec1b8bdc3fcd762a5d1814b31bd5b412843384c72":
        "投掷果冻",
    "19d8411440ec229fe25aadd19e211a99daee0f3987367613d8793fe9537569aa":
        "吃果冻",
    # Stage/EpEvent/PopUp/Advent_St02.xml / Name
    "80c608bc9cb1c24a7bcddc849e6da93f701d87020ef2a91f476895349b2b0506":
        "降临准备 B：哈多尔·马托的次元监狱",
    # Stage/EpEvent/PopUp/Advent_St03.xml / Name
    "7941a1988c3f08bee2a1ffd332d902798e31aedd191fe06785143d5cb58b23bd":
        "降临副本",
    # Stage/EpEvent/PopUp/Week_St01.xml / Name
    "b150b048de819a4728900cc2184d3408e36dba6db964247252d0d833b14187b3":
        "每日副本：星期一",
    # Stage/EpEvent/PopUp/Week_St02.xml / Name
    "79bc9e81fbcd632fcfb1a4f5a567b1c8e24b46a50c25ae017a8fe5103f9242a3":
        "每日副本：星期二",
    # Stage/EpEvent/PopUp/Week_St03.xml / Name
    "a297964d0d0b89d310f4e221cdfcb1e5ee66442dd91bb77bdc974db25dfb20fc":
        "每日副本：星期三",
    # Stage/EpEvent/PopUp/Week_St04.xml / Name
    "8713041d5f8837cf64b8d01abb89d95f4975965843c1ce986430dc00785242f7":
        "每日副本：星期四",
    # Stage/EpEvent/PopUp/Week_St05.xml / Name
    "24bbadbf508176d76b63f5bfcd353a3b58549a812f7064deb801b015f8d1f594":
        "每日副本：星期五",
    # Stage/Rg07/Rg07Stage32.xml / Name
    "ba9fa2fc668dbd66158c63ed13a11708ec339b1b1ecbdce963f4edfe14a20c2c":
        "克拉蒂斯新外传",
    # Stage/Test_Buff01.xml / Name
    "840bc6dc0e3032434c2aed215e4f206aea394e0df3a3fa2737eec48ae9c54697":
        "测试：怪物增益",
    # Village/RgBrVillage01.xml / Name
    "eaf6bfdf44cb137f7056cd1868daf2fd7468d510cafa1e17a0aef81462565795":
        "测试世界",
}
