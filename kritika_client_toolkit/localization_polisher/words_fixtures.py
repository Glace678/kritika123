# 【模块职责】简体中文对照表，键为 XML 明示语言字段原值 UTF-8 的 SHA-256，非原始文本。
# 【上游入口与下游输出】仅由 direct 模块在本机重建直接映射；保持测试道具、活动说明和真实可玩内容分离。
# 【线程模型与不变量】此表不包含原版资源或玩家数据；原测试人员称谓改为组别别名。
# 【安全修改指南（供人类与轻量 AI 阅读）】修订须对照对应 XML 的字段和单位，不能按术语片段盲目替换数字。

WORDS = {
    # Item/Test_Consume.xml / Name
    "ee4d94cdc23e630c68eb6ddfdb472770c676c8dae66ed84c90e3d25513a0f443":
        "狂战士药水",
    "0ec63158f5f8094c47544cee3fe81fddacd881951288bc40b556b6c35d62dbf2":
        "[测试]基础品阶",
    "c7e2c54b213293f145c228dffec3dc61f58de92d835b8f6208b3b1ab5b5771b3":
        "[测试]第 1 阶",
    "f1f6aacf19b3b819c695d43aa0512e2b66303034aadfc8b365ee10b4e2321394":
        "[测试]第 2 阶",
    "6fdbb061ec90b2c37a127b86b3d99a9cc17fba895f0791c5f9743eecc277c0db":
        "[测试]第 3 阶（上级鬼装·真）",
    "67316ef7d22b4c02aa9207377304e8265f7c4841313174e9d4df610ed342841d":
        "[测试]第 3 阶（上级鬼装·破）",
    "0adc7bca3bd740959d9dc54d6b91d2918f6010d77a7bb0fd4d0c5713c93b365a":
        "[测试]第 3 阶（上级鬼装·闪）",
    "6aff77d3ec0e3aecec9e17ffec40b66ebe1c704a97acf9efcb7e5977f56aaddf":
        "[测试]讨伐",
    "6713d2c395f6e41a990da36c5170e0121070ab9584a14bdbecac4977ccd8f0ee":
        "[测试]属性赋予与属性强化宝箱",
    "9d0d2bd4324336880b4663a0276eebf3e794cce6ad9571a10165bd4aa1897fda":
        "[测试]趣味词条",
    "a46013abba52c83faf6931e88106cae5710fdf8891f3d9389523e2d088b037f0":
        "气槽完全恢复",
    "85d6516358ec33a1e5552bb5ff540f402711c49d83151effa86f34d948ecebab":
        "气槽全部清空",
    "c0f95253e3c720e7975daf267687adae426a10b86f19b436088cebcdf5f97b1e":
        "[测试]1 级商店装备箱",
    "93ab7b8c25dbef377235f29f3c859016dfbab43bdc8b63b820f6d8dd71335615":
        "[测试]5 级商店装备箱",
    "cc6492b8809f916e35d294aced8f9cf6e1bbc299d807ccd77bed7ca19f741b69":
        "[测试]10 级商店装备箱",
    "805189b5e0682dafeec9f0c034e7c95f4a9eba8f33ce3025a5b8fd8952648b3e":
        "[测试]15 级商店装备箱",
    "a69bc7f33880aacca1c861dc18e85b04547cf970cad13b01a5010e8f7604a937":
        "[测试]20 级商店装备箱",
    "0cd134cf3c573a169bab52b0e7459067c76bd76773c85b32578c38562ec9fe5d":
        "[测试]25 级商店装备箱",
    "3cc70f78f7a2defaedc0212575e1151a7e628610c1d6418e010eb3f8f638b821":
        "[测试]30 级商店装备箱",
    "aa326dcfd33c02d011b3c40c32acbe000edcd46a44f2ecde10ccde3283f1f5e9":
        "[测试]35 级商店装备箱",
    "b70f748b5d45b40dfbe8d28f75806a62a3b737fab3df1ba3c355b4e47b236cc3":
        "[测试]40 级商店装备箱",
    "476d243f782642b39828043579a7b08ac238d1c98f75321bd7903ad7f89593da":
        "[测试]45 级商店装备箱",
    "3bd7c3cf8eba1435e6851b91ec412912d26d049672bed5e17e9c3dda3644d460":
        "[测试]50 级商店装备箱",
    "4f6f9512d757eee254f2239fd86221d58ca490693185f8f43ff611dd333a45c0":
        "[测试]55 级商店装备箱",
    "4b5955583ad63cdccc4f921da8fb5f9cc5c7c1cc374a3d46a469118cbc9f808b":
        "[测试]60 级商店装备箱",
    "3c07f56ee065f792115de2183181ff3f5d77269ae91c217a108050abcbd38c2a":
        "测试活动时装礼盒 1",
    "cd3aeccb37be79b1502685475adc5848409b9e454ad36e305608008cbfadd915":
        "测试活动时装礼盒 2",
    "e97dd8dc8108f166d543d47b65167f79c916d286608f93e232842eb0ed22c6f5":
        "测试活动时装礼盒 3",
    "35b6c6f0fcda34855fa3415a7bfa495b09de8bf2ea7efd60ea722971b08f396a":
        "测试活动时装礼盒 4",
    "420170230e21e11f03e039286d046b29e4b60ac5762fdf7b1ed5fd6afdec1910":
        "测试时装礼盒 1",
    "6ca1a7adadeddd7f944b8ff7031d9bd49f592add8382950f567b205c2ce386be":
        "测试时装礼盒 2",
    "02d0013b77ac18ca2913d8d7d4c69ee62b6a8d81eabfb74f74dd75df8032564f":
        "测试时装礼盒 3",
    "fc0a93d5464c391233ad86e4198c5c9e7a99ae4d652075d6ae7ef07d3c50ce85":
        "测试时装礼盒 4",
    "421bebce47dcd2d8375ca9f4948ab747fcfd725cf56ead6f35b4eb5ffe469481":
        "测试时装礼盒 5",
    "ff8ffdb47dc3dd7f43dc3f5966d36600104f1acbe7306a90122d0def668b2919":
        "测试时装礼盒 6",
    "bff2ede50cdbe5c6f06566dd8fc5a311c00a561a5e24b90bdbaccbd4cc881d86":
        "测试时装礼盒 7",
    "bd1a56a0f117e46438d82ca9fe68ae83df18d99b44cb2de8b5c71c7cec7453bd":
        "测试时装礼盒 8",
    "bd1b4e879e3e9b39c933697b67f4c6e060baf4c7b99dae7a96f69450949037c6":
        "测试时装礼盒 9",
    "aefbf5f75a0ef6e1db2db4228b66850c8168914590404bfcc4a810121a3d075a":
        "测试时装礼盒 10",
    "84f828a9b7606042881f6766b74d171eff54e18dd74fe22407783f7efb41c561":
        "测试时装礼盒 11",
    "8acaaf10d6f9e9c85cc6dd1f2b4afb605e1066593d7ced92cce129907858af65":
        "测试时装礼盒 12",
    "fefbf0cef4f41cec98ee84abbf305c7102db4e0cb883e05974ef8410dc8dd090":
        "测试时装礼盒 13",
    "e94a57283aace5be24fcee11a3dbea5db9e49793e7a67a981af6c24c174fdf5c":
        "测试时装礼盒 14",
    "2cc0ef7e3c1d9c86e7529071899e932472ced86569fbd4d0c0a1c5e5a93f82e2":
        "测试时装礼盒 15",
    "4508d6be29c5ffa856214cce72e12912ec073ecc465a9f96953ee74d364eb925":
        "测试时装礼盒 16",
    "e1dd151e31702a050c40ce29064c215c880d82560a875fa50e66caeeabcba3c0":
        "测试时装礼盒 17",
    "c9d312eac371e5995ccf971d32f50fc777564a23d889608a893420eec708c945":
        "测试时装礼盒 18",
    "bc8b3bb76630c4a71f8a66b63d714351810081978f305cbae2d903c6690007dc":
        "测试时装礼盒 19",
    "f8de81d42623a996b3ff31a44ffe712dd421d7f15d8614175fc697065bc94751":
        "测试时装礼盒 20",
    "310d59ace644cfe016010c734e52695bd74759e2265766fa9ce250a62e3e8a01":
        "测试时装礼盒 21",
    "de7292c7a7ad547615845bff7ee6465ae12d95876efe5c25fbdd2a60d1615bbd":
        "测试时装礼盒 22",
    "014d64001e665c2b867eaf207b90b619cb008764241bab9d45f41b2322e5c654":
        "测试时装礼盒 23",
    "2e8680bbc95bf35d704552cbd930c5addd87dab92270de3a538067127e03b97a":
        "测试时装礼盒 24",
    "f3ed3bc41c174286e750400dc99a69608f967f28f2263078ef459334c3f5ecfc":
        "测试时装礼盒 25",
    "203269e4fe2ab36502cf130af650bb7c09df7c99c336f091040d45894c9c4cc2":
        "测试时装礼盒 26",
    "8061913256d57854bc2ce34becdf143e96db84f747367b7afe4e323c9a9eca8b":
        "测试时装礼盒 27",
    "cb7558745ba731fd01602d1b9b63b653cf34dd63528c92ee273af3dc2da6a335":
        "测试时装礼盒 28",
    "646de609e6e59b1fc87180ac3e63f0366b28ef4f20124c896b5d328ef8cc0526":
        "测试时装礼盒 29",
    "69b9b5d48506c6f16b5bda97d6b1d07cbd94be96736b2ccc421a9b963e1686a2":
        "测试时装礼盒 30",
    "042a7205dc242e28aa8c38c5c22942b2e6cd33d0546550aa8a14405e430f4314":
        "测试时装礼盒 31",
    "fcffa2b6f48623009f99d5e7418599c39ee0894c4086ad5f16033ffa6dd60913":
        "测试时装礼盒 32",
    "047ff4b74ed76f9aabd1dda34e189d7513b271ddb398fc675907e427328daffb":
        "测试时装礼盒 33",
    "ddb9db61889d427a2683f5a100e5f9b47222b632b1efde5205abe32147a07885":
        "测试时装礼盒 34",
    "fc5cae7e8a91e2ff6e3d0980801ef3e0a5c89a46dc25cc8b6f229903b572e5c6":
        "测试时装礼盒 35",
    "399f94b629233c76479d6d7132ba087589c0c1662ff53e988b8e62f89830f055":
        "测试时装礼盒 36",
    "9b845885c11414e2af0bf754bb0c8b9aa32940e1d9cead581a4016ba19e600f6":
        "测试时装礼盒 37",
    "cbba0d87ed4a92657740bc8c1e5d3b9498c36255740c798dbbc399f5128180ea":
        "测试时装礼盒 38",
    "2c43261bf9af3593c4cdfdeccd7dab6016e6fdff6f2add3830280cf09cbc0f72":
        "测试时装礼盒 39",
    "35189dd578d904331f844ebb28dc67059731d7fba1abfb67b5b8be68056345dd":
        "测试时装礼盒 40",
    "e68cd8f3b615a45c9fe8a5d3c56b7f2700bac611d4501de514d429a6c62ec94a":
        "品阶提升测试药水",
    "37d0d50351daaebabcbe663fc9e6d9bc0a9a56f9fb487d7c39bb9df348289600":
        "消除力竭药水",
    "b7fa6297d2bc850c887786d3d0456ae935950abaa2afaceacbe9c80cb4d6af0d":
        "第 1 阶下级鬼装",
    "f18755b839206bc4f7cd25c8694f2affc302229184a92d89a1ed818790747ac8":
        "第 2 阶下级鬼装",
    "c79e69a183db9b5f5576b237ee9d7e03690d96157b893fd84fc9c1e1f589eed0":
        "第 3 阶下级鬼装",
    "74c22020b4352289d1b3ac8fba530e26442446b77baa02a3bdff751b9e112274":
        "第 1 阶装备",
    "d78ef31acc195c2ed44ad7ccd87a682a5c7db3c7238038e36d38f13a6b30e5a3":
        "第 2 阶装备",
    "94e2b6f4404bc03804790d03acc42552fa2465c539830aac5ff870e6292eb5e3":
        "第 3 阶装备",
    "eda7bedc2d3df14af8ce1d2749acd0b8dfbb9e6ffa9bb3b70b0f39a144828485":
        "第 3-1 阶装备",
    "cb83910c4aa2cf711918308ccb6a6c69da8cbd5e4c6182716f2d90dcfa48aed2":
        "3060 世代",
    "ecd2aeadafeeb7835e417efad6b8b790dcd088f841e1fb72ad09bc2f1f523521":
        "第 1 阶全能套装",
    "ff7eac700fd7bc9ada85252d1f539734c901b63ee5e2b0eab303e727e82f11a0":
        "银符文",
    "ec0907fc98bf74faf02fb2bc0f46d12673befc681b5860ee4fe308abf62e8ea5":
        "黑符文",
    "7dfa1677f17fb1cb6735f82ed47e408b1e4b22cd945d473973a81b2ce37fabad":
        "血色符文",
    "c52bff88e8732811e7fa85d833385f65b1fd17e740851d658c6065e89d061ee0":
        "ALLM 符文",
    "6081619637e5ae68720f41c6bcf3a09456740446cddffddb88e99220381c119a":
        "疲劳恢复药水",
    "b5235d572886a83a709125a0b7f0cd2150117be5addfb84e9ac671b7e5e2fe95":
        "解毒剂",
    "b28acdb51265a957ded8bf87b1031e72f62e68f1cb4f4af6820f4cabe1e360d6":
        "火属性赋予与强化",
    "09737ad6ca4b0d31803424f84471700f73c5e54c7b26ab41dfa486ea25f67339":
        "毒属性赋予与强化",
    "8f9167296f582c8a338aa98969b44f2ae486513c60045b448d8eb35140b8f2c2":
        "雷属性赋予与强化",
    "10ce951fd6c716b461b6db04dbc07fec40fdf37532be7ada1fdd9152ac8d499c":
        "冰属性赋予与强化",
    "c85e8caa6db432b9e9e16f7d7ff8257e0c47115f2cefdd10a8cf997fc468f327":
        "暗属性赋予与强化",
    "3eb821727d42145196507338a0991c48449058a327c71492bc96d2f9c6b7136e":
        "普通附魔·破坏",
    "a6e6581e7b1786795ec20e35ceaba282d45fdf1faba578057d5e08d4e9c6baca":
        "中级附魔·破坏",
    "2289c1b0a2b158561037bbea3b8887aa404d35187a4d9c5824d519bf93fe4e16":
        "高级附魔·破坏",
    "1855d8beb855dbab2a3bfb3782234fec1e42fbf1cb0a4bd833422580c77621a4":
        "稀有附魔·破坏",
    "7eb57d82c31dfc808843adf899e46c16f2bc720a0d77b34498f88dc86a827708":
        "传说附魔·破坏",
    "3334007baf54e273f0a5c82b2c279576190c6e0193a7e8dd0177c1592dc9d4af":
        "普通附魔·守护",
    "9db1d1a59c2888bcca1620a8b265431f30a36e3b25126e50dc1f0540b6ae91da":
        "中级附魔·守护",
    "21c392f1c7fdbf9e7d6f7b3b82d3cd64f0ca8db609209568cc3176d1ac7956b1":
        "高级附魔·守护",
    "5936ac24884a4d0509d9005290e7926583777b8866cab8b10978ddd53fdb37f6":
        "稀有附魔·守护",
    "f05d865130fd9e28c24cd828018bf7a5bb8628c17c87342801d9ed26ade1aa19":
        "传说附魔·守护",
    "232af52c3f539ce5792e808d17cd160f76ebb51a697f1925e22df04530f32a71":
        "普通附魔·致命",
    "7a6dbdea19fd968aa9690e58531ab7b1d5b54605cabc7bf52bdfaddede77d6da":
        "中级附魔·致命",
    "b1fd850c32cf400962b421308f92b112f8e2f55cbdc26b7667d3dd5ec4afbb67":
        "高级附魔·致命",
    "35c5deb2caf0a97d36be4e87f6946e42e33ffa1ec6e65e05657800428b1ec5dd":
        "稀有附魔·致命",
    "2458717d377685f8bb1bc16359bf176b077522e14f59a36b1f12cf838efaf8aa":
        "传说附魔·致命",
    "fabdab2efa9ae53c9f68124b1590486bd45fe5f4410ffca0474b8b1a6e097327":
        "普通附魔·生命",
    "a07b5e37b16fdd85d5084c8cece1140b94ceb2ccd2490b28b1c9112b5839a4a8":
        "中级附魔·生命",
    "d4cf43299c881dc442fca7bee25021b77367a7ab9b7cd72321b654636b08aa89":
        "高级附魔·生命",
    "d83f232f950b3366252e60188dcfa8976d7303477fa5e5c0d5dc8d0b687208d5":
        "稀有附魔·生命",
    "7582e43be4a28d03bfe919f4e9039897a60c0c067cbac178959bd5a3ef4749a9":
        "传说附魔·生命",
    "c26ba64910eecb8ae9f503c4fa2c8fd96e3df33023b51314f39c015b213519dd":
        "普通附魔·魔力",
    "5d68519be965c35348855c1be9c0d213f47a6e4949c5f847054aa67992dd76be":
        "中级附魔·魔力",
    "b45a832d2a60dd4665a9b3778e698d23ce23c9f673a485483c3c180a1426325d":
        "高级附魔·魔力",
    "36a07817a9d3c36d9688d4c0be1be287782f3702202039fd983678dda640a3b3":
        "稀有附魔·魔力",
    "d39609906ad473ebc8f12d27277b8c04925e06192b06c3d2663e608942b9ffab":
        "传说附魔·魔力",
    "a61b6949db5c74b03b6f42c81d0f811e76afcd6604afd4d4d158caad592546a9":
        "城镇技能页扩展",
    "8b51a9762f24d32336c95d2f2d9484f6ab6c92a22bece79bad4be50561928743":
        "新角色 1 级装备箱",
    "cab3fafde22e1807dc7b3fbfc75dc1364913aed88dc5403df33e9d2b71cfa102":
        "新角色 5 级装备箱",
    "1f435c9296e15dde589c4d26c564e8732c823169cab91621a097abba432fe2a8":
        "新角色 10 级装备箱",
    "f9d64642c5be7dec3a55b2b0fc04e616b8caccf972a660a5c2b34190a632d2af":
        "新角色 15 级装备箱",
    "bc7a2d9ab44fe43e7a078a69455a5f2409025948bd0675df0456fa2fe342d540":
        "新角色 20 级装备箱",
    "78d8b1674827629aef2fe7692517c88ab525a03cd1683e427364043d247c8344":
        "新角色 25 级装备箱",
    "d8c5fc65750f7a55b7b33c99bb07a1ddd6e823788faf14e368d29dc3fa713042":
        "新角色 30 级装备箱",
    "f49872b876168a05904ac75869f6d3be36a2a0e825edf00ff0d4e7d586f27a13":
        "新角色 35 级装备箱",
    "b30fdd22376722c99d5984764a5b64f8b9da8901bc5bfdeca312ea520894a06f":
        "新角色 40 级装备箱",
    "cd3f7abd0e4faebf1eea6646bca7c83a191caa022eed739ca2cae3012e2933dd":
        "新角色 45 级装备箱",
    "2ba008fbb25971dda39ff8502957cf6761cffdd28062ed8b17d0859beb3a3cbf":
        "新角色 50 级装备箱",
    "2614c6df61a8f9d689f05dec9c4b3fae75f14ac0b1ec0cefde963658590e1001":
        "新角色 55 级装备箱",
    "072ee9a70b7a41f14d87e8da4fe78990ef4b6571e4272f64e3b98c2dbc9f41fb":
        "新角色 60 级装备箱",
    "f70443627f5268581de1d46a36392cabe7aeab9e1c3d6072cbe1843b3e8dc2d9":
        "解毒草",
    "c0796e088bb1d881c61a1056eb58cfd7c68fecce4f1f72d79e379ac41ee92fb0":
        "施加火焰减益",
    "db5775dc6177230d4c8c08e94dd99b2ab6e2af7f9383413c117d35e28770e5c4":
        "施加中毒减益",
    "d7b08e257169ca32bb3c7d59f971e8c5b2953d0fa55692a6dd89b2cc851af562":
        "施加雷电减益",
    "83f958c6d68cd941b08bb3a60f1c6053ba6d0c9f567ea0fd66599126d5fa9c14":
        "施加寒冰减益",
    "db069d651f81a814f7079e669c613e29ff21fae435cb03c88f9e784b9b7de85b":
        "[测试组 A]重新鉴定书·头部",
    "d0fe419e09d3519c3e2533d4865320e156322a906652e9d5697983de5a12d236":
        "[测试组 A]重新鉴定书·上衣",
    "1ad87dbead5d2e96bf983fb60a358fa8294b5b8faa30d9b672c2dc92a1420763":
        "[测试组 A]重新鉴定书·下装",
    "0fc1b0f616ab0559a409f1de8f4eae216ef0fc46c4e23715b210f55d0258fa91":
        "[测试组 A]重新鉴定书·手套",
    "ba4118e339c82cc1bac366b6c28e5322fdce80c7c7649eb2ca39260d4694d9f2":
        "[测试组 A]重新鉴定书·鞋子",
    "247f79a0d33f83b7824848f24e644bc6cf66c2702f9fcb6e3d14f0e40da637d1":
        "[测试组 A]重新鉴定书·武器",
    "6c399853e30820bd61562dbf83b83f8af9dc6641cdafeb67fd7b847768d3534f":
        "[测试组 A]重新鉴定书·耳环",
    "af375a842deedf6866ff6805903bec5d41c1d8bae49cba9258fd1e27cf0709ae":
        "[测试组 A]重新鉴定书·项链",
    "bd3b35d792d71a22488083560164429a9165ed229bb68aba2360a2c2867860ab":
        "[测试组 A]重新鉴定书·戒指",
    "399697b10bcc73bf6083f3dc4508c07253463d976b16608a0b65d93930d6f629":
        "[测试组 B]重新鉴定书·头部",
    "63e99e9c6e4681e5e80b255d9b66ad913d73934180f6248af1f2b76e0bfd875a":
        "[测试组 B]重新鉴定书·上衣",
    "b614b2ff66f7bd647b1e02221bede5fc4d36ea0efddee17e119c67701e944abf":
        "[测试组 B]重新鉴定书·下装",
    "8103b7f8840bcdc0bbeecb339d5f61722db854727aef4f5eb41e4cd86821dacf":
        "[测试组 B]重新鉴定书·手套",
    "56bc5d72efee875fc9860f2d262c8e80434bdba79a01479f110be179bccedbc3":
        "[测试组 B]重新鉴定书·鞋子",
    "1936d8fea332c8cc5fadf99e750644afa0c98f85c47be26258ab1fba53554995":
        "[测试组 B]重新鉴定书·武器",
    "d87a1afab96ac900996038fd5ab64b15a472e4db8db2ddd69fb133ec601fefae":
        "[测试组 B]重新鉴定书·耳环",
    "5170edc625bbd888508b9d998f59eb2f7712c832f1669e292208c832195a9b28":
        "[测试组 B]重新鉴定书·项链",
    "a394ee1c004199d48bbc1711600cfc27814d9db94d4de6d10dc7eff3c1b93406":
        "[测试组 B]重新鉴定书·戒指",
    "3a1141086d1400a59668737b462bcfa0d50b1a6ec8edb44cfe86150d8c642efb":
        "[测试组 C]重新鉴定书·头部",
    "225f1ea9ceb824b56ad5f5d471fa2d153c30201f84456b245ea02f68b40d0d21":
        "[测试组 C]重新鉴定书·上衣",
    "98ff2e958b88edf0308aa27eb918aa85595d4accc7c46def5c399a1bc0d174f4":
        "[测试组 C]重新鉴定书·下装",
    "c1bf66c04bf56ea8cf3a0210263d42b6784ed5504f2297ab7844d23df57febaf":
        "[测试组 C]重新鉴定书·手套",
    "f0c3de60d08af5b055ec5f9c7fafdf431cb8cd69577a3a875798af90eae62340":
        "[测试组 C]重新鉴定书·鞋子",
    "e634a27b527dcebe3279521dce05cd4abec780de4b75fa89b197e56566cb2194":
        "[测试组 C]重新鉴定书·武器",
    "bfa345936e5f206e5d02ef61e2992c0bf6d3c2033e84b465a3727e2d08a10ec9":
        "[测试组 C]重新鉴定书·耳环",
    "a1a76c3e3a58a9a58ac425a4078d521dcc36cf586074503497d5a419f70a4faf":
        "[测试组 C]重新鉴定书·项链",
    "85999437dacb7d9f95aa7c78d59732347287f89fe0a8e02eb023e5f2d1091477":
        "[测试组 C]重新鉴定书·戒指",
    "91b31163ec8354f0f12421eae9e50b2af4b51bb2be947cceb6036ba6b040b2ff":
        "[测试组 D]重新鉴定书·头部",
    "77a1f8c6413bb9e1645f37e296f6f1ad4037ddbc3df12a61041515dfac4c316d":
        "[测试组 D]重新鉴定书·上衣",
    "43809e9cb8825b465040d1e2e1057b8cffdac76aebda8907039a15cb576df543":
        "[测试组 D]重新鉴定书·下装",
    "2eb1e0d88d2828ef2d710c1a51813f13087d4f3ced9680cb798276396006bcfa":
        "[测试组 D]重新鉴定书·手套",
    "d0cffed0147872ad5ef030e0e8b41a074b6fb92aa8f8cfeb4343739b35d8c66f":
        "[测试组 D]重新鉴定书·鞋子",
    "5174767772ad9f35b510c41691565999b7e7f0c52914893191e6b3242729f804":
        "[测试组 D]重新鉴定书·武器",
    "24dde7268fefa4848dbb3b2e5cebfbcc400011833775d44f860b51792f4e9f97":
        "[测试组 D]重新鉴定书·耳环",
    "0bc2d185b06457d1694af4dd44617990df1fc840c9bb92e69deeb13b441c3c14":
        "[测试组 D]重新鉴定书·项链",
    "0b06cf544ce2b472d11705020212a23131ea99f2c6c1c6cc2530d550118e2859":
        "[测试组 D]重新鉴定书·戒指",
    "36ab61a934c47ba91311cf50b43c62765419586c2b4bb43e0d05c8e5bdeeab1c":
        "[测试组 E]重新鉴定书·头部",
    "3907e5fc2d05d3136cbad8036bc941089a8df61b00f94a975a3d5e04ff26f73d":
        "[测试组 E]重新鉴定书·上衣",
    "3cee48fb47c2cf8c3f47e769c447349de504f3eb956a3ecefdb3e51493761687":
        "[测试组 E]重新鉴定书·下装",
    "a5c1b240c1e4e2d159b6251ba0698ab2f9aa84fdcb3838b25857035349d7a66e":
        "[测试组 E]重新鉴定书·手套",
    "34d33c360c487912d0b7255b2fbeb782a94abdaf3e964b0a20e5e0fe77da8dc4":
        "[测试组 E]重新鉴定书·鞋子",
    "efe9b40cce412d7ffa2a6fa7fc188a23afcb89563ced757218af4fab6ec706f4":
        "[测试组 E]重新鉴定书·武器",
    "77b864b454338aee91170d27614c1ee82251f2067736a2081a25ff89cb44b437":
        "[测试组 E]重新鉴定书·耳环",
    "63f03f7c7a0712462be410933b084e3b2a186920d64c64e31ba4dad7e72b6485":
        "[测试组 E]重新鉴定书·项链",
    "e088352e7d6927dbdcf561b4e007aa3925bf1d08e690c28d984be803b9e17bff":
        "[测试组 E]重新鉴定书·戒指",
    "4e142362374cdb9cb7138556d32499e39ee6b444315a7dfa424e0728f36bc545":
        "[测试组 F]重新鉴定书·头部",
    "0875ef70e958e2c83650b5a33c4e0567500805c4f2c7f8576e6003805b42262d":
        "[测试组 F]重新鉴定书·上衣",
    "23b84c82ae86b7b51934f9698c48800efd4046acd9557709cfb96b0eee38260c":
        "[测试组 F]重新鉴定书·下装",
    "4d475a552c24af5cfe7ab402783f1f9529e2dfba3c3a4497748da814939acec9":
        "[测试组 F]重新鉴定书·手套",
    "11c1cfd6883f24518cd6598478272ba73b5da84a2e9142cd465665835111882f":
        "[测试组 F]重新鉴定书·鞋子",
    "1291e4ff54e2a62b3d4c56d5e5dd9076a8a2d4a30fde5d51fa981d7c114800a0":
        "[测试组 F]重新鉴定书·武器",
    "de2d068463fe08abf1319ddb42371b4cef463d50b7db04b91915fbe0c25afce8":
        "[测试组 F]重新鉴定书·耳环",
    "41e30de3d8de084842bdd994d0caecc7eb3063ba1b4693867a3ef9dd28093ae9":
        "[测试组 F]重新鉴定书·项链",
    "116917cfc13f347de9c744d3e94c67b327fca95167fa2c9406438774e4f89fd4":
        "[测试组 F]重新鉴定书·戒指",
    "fb2caa338449ca257d6f333849e21321e342511089642b20d01c03290acea3b0":
        "[测试组 G]重新鉴定书·头部",
    "5bc9eadfcdd28dd708fcde549215590fe31cda898e9018a676e310e58add75bd":
        "[测试组 G]重新鉴定书·上衣",
    "a18a7ae966612906d9f8f88c47cccbd54220d2e9d08c6c1fc0df89a1dac6c412":
        "[测试组 G]重新鉴定书·下装",
    "2f52d2fb3f15dcdb7a084b0acd1ecfb4e1df72e53cb48ff247b3355a9757f59f":
        "[测试组 G]重新鉴定书·手套",
    "af2ff684c0bb30ea7d5cc589f9de6d8a9856afcb9e12cd31ee24848e8276466c":
        "[测试组 G]重新鉴定书·鞋子",
    "96a4d647c1351719e31faadbda6c3526fd55d17ab2942e831a157dd83dcba5bb":
        "[测试组 G]重新鉴定书·武器",
    "54f0ed153323afaa008813db42a8074129e49eb9a5475a5fb772fd07d73e93fb":
        "[测试组 G]重新鉴定书·耳环",
    "42e99a050e697c89e695987941c6fa5cd3f21849e2667e5f4b3d4e0298f55e30":
        "[测试组 G]重新鉴定书·项链",
    "5840bbd016e950e0edc6dfceea18f57259254bc48365bd6c1d9e12d65d3bba41":
        "[测试组 G]重新鉴定书·戒指",
    "7b583944ef4d7ca4a23363820ae0c4b075257d587c4f0752abe0c3b5f5c891ad":
        "[测试组 H]重新鉴定书·头部",
    "45e8ba1c4bac13b4f1a762dfbdcea6db958ff5f0103a38678cd09b4c65d50057":
        "[测试组 H]重新鉴定书·上衣",
    "d5970c86b35636ef37d65242f26ea862f9ccd5aeffcf95da13e777f4685d30d4":
        "[测试组 H]重新鉴定书·下装",
    "2bd1a40ac2b93170dac473ffc9d026a233628e53f9348e2454cf23b06ea36a7b":
        "[测试组 H]重新鉴定书·手套",
    "1ed2a791ef7ac061e4a5ac4c839761322b80bec73dd493271da774ceb88ed4cc":
        "[测试组 H]重新鉴定书·鞋子",
    "94d8142b3909271077f9bec301f5e1ad093fd255011e1c31ac4de50da9f15298":
        "[测试组 H]重新鉴定书·武器",
    "fb3a60ec53cf0fb68b46515754d63a4e52728d2611877f29cb5acfd2ecb07ebf":
        "[测试组 H]重新鉴定书·耳环",
    "f8051a85e3543560dd43901152b35994d3a22e7c9e489bedbbfd1b88bb5e76c7":
        "[测试组 H]重新鉴定书·项链",
    "562e57af655fa4b4741745e390ae0143c0fa855db841acdaf0a770737e2de1bd":
        "[测试组 H]重新鉴定书·戒指",
    "b3936222d7ff92deae04bc75af06fba0c33a934cc0340c22fb5b24455ef8f41d":
        "[测试组 I]重新鉴定书·头部",
    "5f90f4b03ecc7ff01afe2b0c6ffd11b7bd8b35e086c59b5bf84c1e40b0030600":
        "[测试组 I]重新鉴定书·上衣",
    "9a3deb8fb94d923c8954a3db33095fd739e5cc7e1865af3ee0d2a10ca8fd6f12":
        "[测试组 I]重新鉴定书·下装",
    "38957808b9f2d9bef96973698c3bf58564c400de611e4bcbd3cdea0cf85e3557":
        "[测试组 I]重新鉴定书·手套",
    "12e3e1ec73d8a45aaf8931c0f41529d6925003df771b0ff18fcdd17854eafea2":
        "[测试组 I]重新鉴定书·鞋子",
    "c9c66a5426a1dac8066fc5d1b76c04c22c579e865ae3230901a3b8e0c7aecd09":
        "[测试组 I]重新鉴定书·武器",
    "4a03a06b54a7636272afcd9fa0fdb1f6b855dbb5789977c4148c418e1ad5234e":
        "[测试组 I]重新鉴定书·耳环",
    "5e46ab3e276673118d3a5b0b8130a8b36b581aecfe960ce50438edadaeca1abb":
        "[测试组 I]重新鉴定书·项链",
    "768db1d4afdc0e5e27718d28657e8ca6560f2c8a65ea3347e94e8b193ce2cb2a":
        "[测试组 I]重新鉴定书·戒指",
    "fb83fa32097202b766998b088b45f23adf1e5b28b396cf4aa4ab5353157cc004":
        "[测试组 J]装备测试·头部",
    "5f76893de3cf706af19f3a65b9e9993786b0c1c483ed4c2f819d2c59c8de55d4":
        "[测试组 J]装备测试·上衣",
    "cdc378696722a5697a7b4add86800db505e76f76a1fc175ee87868824eec8296":
        "[测试组 J]装备测试·下装",
    "cd5953f5ade79f3d70aab9151914fcb9790a586495a6961935d8da57ceff53a8":
        "[测试组 J]装备测试·手套",
    "8a298d0e3d30ea5bcf6bbbe140a8453457ddfc7f0299016451fd004ccf9df8bb":
        "[测试组 J]装备测试·鞋子",
    "1f26e6f5e34334bd47acb5b16c13b0dbb8d296e6bd80be37902a4379672c1823":
        "[测试组 J]装备测试·武器",
    "b6fb6442aeb58d515a0aa760adb6eed0d8663c22fcf1c61bd1ff51f464b5838c":
        "[测试组 J]装备测试·耳环",
    "e648d121c2e274a4814fa73386fa768b1ac9b96bfe54c58f8b0c397e336911ef":
        "[测试组 J]装备测试·项链",
    "42f4f166f1dd9e1645f08f7a24bc7354b454ee92de87afef07142b3fbec5ce16":
        "[测试组 J]装备测试·戒指",
    "121c899b10343851d48c6493ef60aa658763a2c51cba5d1114370a4ec987c136":
        "克拉蒂斯外传测试箱",
    "e6d3770ede9dba795ca688e0cc60ec604749798a82dce4a87955a2a7406c05d7":
        "克拉蒂斯普通副本测试箱",
    "5bdd0b608503dfd7f8480cc8e952d4a742f5fc21d70cdee5af23d0976df16d69":
        "灵石道具",
    "0408dbff81c0647502959c8a334f13b6150d13c73a7439dc3516b1e6395ce242":
        "开启镶嵌孔",
    "77dddf1bb5274923ff41b979b0eafa2897d4f6aaa28367cb979ee228ce9dc0e6":
        "测试装备",
    "ad6e23d8c24c56ae596f7f6438c52717d732f11d8e8bf0ee35c58d00730e14df":
        "宠物测试箱",
    "7e66d3c02815124586fed0e6a7fdd49e7f3f9e94565c4b7167623a236da86b9f":
        "炼金帝国神药",
    "612ca005f67ab0f30630b724e2dd6afb31a3fc37fc9ac2df9362bd2bac947850":
        "66.1 阶装备箱",
    "856d68dcf8b4f2181c9a5bd32f0cbaec90c4702416a15bf2f4e5778a6f8c5cac":
        "70.1 阶武器箱",
    "85f2aa90f2ab47253e4a3832d29eef054f9996c8772956ee395f0adbbdc3ba2a":
        "70.2 阶武器箱",
    "5119a29d633a98b3cfef99d68274a0c02e122cf2b7ed720251615c10698da642":
        "70.3 阶武器箱",
    "8c83d3b228ac56c1d53257ed5c064f19b50a20868bb897f602cae686eca2ef72":
        "70.4 阶武器箱 1",
    "150d11cc2542998b5ed6de514f5b00f0bda03550388e1ffec6487e3459f41389":
        "70.4 阶武器箱 2",
    "d9a70f25a8714eae58f093d3989b9545d0b7c1d79cade7136628c3af6fe058e5":
        "解封和鉴定所需货币",
    "d0410f59bb934ba2d94c275fd0a6886c0f54256dc93388133475639e8dbc42b5":
        "65 级顶级装备箱",
    "574445dc5ae2967c89cdade7a3fef80c1054dfbcb93b244fb9d92aefea6302c2":
        "65 级顶级附魔箱",
    "9c04704d5e575ea7559168436ad598d1e07947f787b9f700879ddd5e0e2cc3d7":
        "高级时装全套礼盒",
    "cf8e3e32fa524aeb5d9445bdfcf8e61facd698cfef11de2d95aa867c29915bf7":
        "稀有时装全套礼盒",
    "6909573fd046a03502816a6cbfb10dae487b9b2cef720905fd9cff63f32bc903":
        "中级徽章全套礼盒",
    "2eea829dc06e4ff1d6e16fd16c22dbc277ac39ecc07af6322043d8d31e55c36f":
        "高级徽章全套礼盒",
    "7362705ae4a6d5d2932ce737e6513ba9587a7d1b2953c106f8f85439d51f7242":
        "稀有徽章全套礼盒",
    "10f3830a2759009930056cf1a912ab3d4b29046ed67a78860fb07e6e57a9b13b":
        "传说徽章全套礼盒",
    "8229f8b4540e82ddf1b1d900208d03e41ddf3d62684a48744ca525b5cfff19ba":
        "1 级灵石全套礼盒",
    "71b087253327d9f7f2463c90a8ea8ca235036839492773e2021226851061a054":
        "2 级灵石全套礼盒",
    "925bb92ea5d853e7d298072de1afd5c5689ee8aff28cfe83ea1eb999cf1c7d44":
        "3 级灵石全套礼盒",
    "d537b35d42156e31707ba1aba44fb9d3576e1e05aca86d00ab5f313932e70234":
        "4 级灵石全套礼盒",
    "824778443eff52093b448e13498ee4cd8eef8b0c36e792d138f2218a7c2799c3":
        "5 级灵石全套礼盒",
    "a1fcafebfc74c6b6137abfbbeef02407dd6125b1b3447d67da3b47ad1ec9072c":
        "6 级灵石全套礼盒",
    "10f16f4aecd2fd1d48c050e550765bdb754e7143be4b64421cdf6e47c2afe87d":
        "7 级灵石全套礼盒",
    "40a5386a864a2410682d02e4af0e5ea7f78d4d622877fb7878c4676964834802":
        "需消耗金币开启的宝箱 1",
    "43c521dc6d7a43b9feaa05d4f4505c38634b0689a01ba0ec84a26558bdd593c1":
        "需消耗金币开启的宝箱 2",
    "be20b6e32cfa31fb9974b78cc3604664db17e63ea39d425611167e948355b992":
        "需消耗金币开启的宝箱 3",
    "2ba130dec56551896f38591391ee639626239b99b26f61fe97b2e800b93bfd61":
        "需消耗金币开启的宝箱 4",
    "09982a7f81570d8cfa48f30fb756c969b78197b6defa0052386d48ce4576a8a3":
        "需消耗金币开启的宝箱 5",
    "3a9fab263bc64027256a1e508393684c3db169e3a8bc0aeb0dab136bb293d11f":
        "需消耗金币开启的宝箱 6",
    "11a63b8fb06aa2e131cb41042a39d354e7d694ade4e65b1f1284bfa1468b69a2":
        "需消耗金币开启的宝箱 7",
    "678bf1b89fc527bb3c25a4b65c886d578d1c211d89bd828892bcdbb37df58c1b":
        "需消耗金币开启的宝箱 8",
    "75c0e5a94aead954a514b919a122de37e64a0866035a81a492fc7acee3de15db":
        "稀有属性附魔箱",
    "955a76d9806ffbb0867db625bf276b683b4b6c2c1f791a120779ca8328eedac7":
        "传说属性附魔箱",
    "54e4f955bdbd5b83b30c76787d423c757919d2267546b673646e5c658b29424b":
        "主属性提升药水",
    "9074028297f63d50ee01fc31a641b00d5037f257158ed4a53613e115ad6196b2":
        "70 级传说装备 100% 鉴定：攻击力、攻击速度、暴击、伤害",
    "05a0639d2b6652143f2c05bbfb0db27ada66b167436aa66d3b486beaae8ecaab":
        "70 万战斗力配装箱",
    "b3b525fe6593f41020c3aebed90fcc84d508e8bdd0de06566e4294fe62e06be0":
        "70.5 阶第 1 次进化装备箱 1",
    "1ce277b07ecc2f26d07a94ac6292ce09f5bd93d4a7ec32953f53f02a1becaab5":
        "70.5 阶第 1 次进化装备箱 2",
    "f2d32353662f8b7426e7beb8d384b2759a2d3ae32dc3576cb9329edddcc22c8d":
        "70.5 阶第 2 次进化装备箱 1",
    "546cbf97092e76a9d478bb17f7f17880994c6b48ac0d277a27bd87a04fe91acb":
        "70.5 阶第 2 次进化装备箱 2",
    "ba2f189e87c0de078c1a317ababf7aade9f2a253d2bb80452ebede5444d4c317":
        "7000 战斗力配装箱",
    "e4ef59e57b2f74b590bcf9dd4ae2a16545b947d685b71b4f68df1cc1ba19a283":
        "5 分钟宠物箱",
    "a88dfd754f6677470d09d4185501cd91e58a1b53bfed904c34dfa28fec9d079a":
        "5000 强化点",
    "2eb005aa65a86726325298bb73f0b0f84bfa92a16f849aa852d528c3e26ccf22":
        "超越力提升药水",
    "0c31992be641f7fb56c2af7e5ae0734ffeb7994d929d7dc06141c3017d9b9638":
        "70.6 阶新讨伐装备箱·讨伐队长",
    "4226ed648677285720b1933cf8c3ac45edbba4f1715eb8f920ae1eb22650939d":
        "70.6 阶新讨伐装备箱·救赎",
    "da96c6abaeb04f36d29eb59023fae7d32b56792b527659db78f4a8bbab950d27":
        "70.6 阶新讨伐装备箱·末日",
    "2e02eb5cc989ce89356f541add0c205d1d11c415e7a85518b03bc2ffc3bf4156":
        "70.6 阶新讨伐装备箱·和谐",
    "160bab623fadaade15c964163cdb047adcf97f80f068a45faff6684281870a7c":
        "70.6 阶新讨伐装备箱·邪火",
    "eb28870f409db2cf2da5a442dfbcc05183467f8172719ef8f4402afbe0099e00":
        "70.6 阶新讨伐装备箱·高傲",
    "5896efc6b37137b61579dc03e7ddf3976aa82ede2ba5a1a79abec4bc1eded80b":
        "70.6 阶新讨伐装备箱·恶孽",
    "2412491b4dab78ea3e49ee06c50057d1729d88dd41d9c5b10d2773e67b48784a":
        "70.6 阶新讨伐首饰箱·勇气",
    "05b9425a48431750c66cb8b396f607720efbc5f6bb31531e55574ef37c90ad03":
        "70.6 阶新讨伐首饰箱·肮脏清道夫",
    "4cc36c18608b967c4b7103b9c5630c987b34db6bdc5bebf873d8582076f7623d":
        "70.6 阶新讨伐首饰箱·蛇发女妖三姐妹",
    "ba5bee5c9208fa2d7e146809df19151e54a7bc37ad5275045d2f7c5a713cc880":
        "70.6 阶新讨伐首饰箱·真·时空阁（雷）",
    "85f4099cc23aa4f68f6bea4a60b4d6a518d001e1526961c22f680eb92dfb9ff2":
        "70.6 阶新讨伐首饰箱·真·时空阁（火）",
    "e3173e6ca4c00be4e07639d81e5a53e1c0c04fc69e04f906b18d56c7a3add195":
        "70.6 阶新讨伐首饰箱·真·时空阁（毒）",
    "d6635c8b0d2e3a8db36a191db600c51fc89923ef6a83b6d7b68dc54e46d8c967":
        "70.6 阶新讨伐首饰箱·真·时空阁（冰）",
    "c4e89b91d623cef7b738595bad0835c9c3305738912b8c087c3c4e25f80f41e6":
        "70.6 阶新讨伐首饰箱·真·时空阁（暗）",
    "6896e64352ed2c1a051b157fe1e24d18e5b348a883b16b3b8fe58835a857cb5b":
        "70.6 阶新讨伐领主专属武器箱",
    "9d4b1eba0ebd2d3ecd9041203ed77caf7e5db3e2607f4c178a03bf2f4c419119":
        "70.5 黄昏第 1 次进化装备·征服者",
    "ce4f928f37dcdb06bff22091ec67725cf10139d3966d43e0ad16611380300336":
        "70.5 黄昏第 1 次进化装备·支配者",
    "6a0b3b3eac3c3d5308e80fcd23e7b318beac1a3a8970d8f6d601dbfa9fe9fa56":
        "70.5 黄昏第 2 次进化装备·征服者",
    "efc8cf48576379865782e77d3185d2a1df0c8ba641983c6615f69bb7aaf8a1ef":
        "70.5 黄昏第 2 次进化装备·支配者",
    "01ec86da6cdec465679121853f1c17374f248aa8c1cc616e4e9cabf534a70bbf":
        "70.5 蚀魂第 1 次进化装备·侵蚀者",
    "1633c55945d3dcab37fd7728891182a0529c5b03e0283e0256b67d56120389d1":
        "70.5 蚀魂第 1 次进化装备·入侵者",
    "57c729ddc2a49005f73bd75f3e02bbc5f2f416743d29977239d726a441f057a2":
        "70.5 蚀魂第 2 次进化装备·侵蚀者",
    "edd58067a5ae3e58b8e95134b62833893b363cf41d93b1a4898b9dc07058cec2":
        "70.5 蚀魂第 2 次进化装备·入侵者",
    "c24ec7c706ffc2ae08604bbdfdbf6d6a50d384e25580bbf69af717068def94e6":
        "[秘藏]附魔宝珠·赋予暗属性",
    "919386728b4e6a69f2d4607ed5513474e73c021e849ac35802f73c52c674665a":
        "[秘藏]附魔宝珠·赋予雷属性",
    "2d29f268b374dcdd6e0bb33c893de11968c3b127463aff653b3326e51dbf5f6b":
        "[秘藏]附魔宝珠·赋予火属性",
    "b6569ddd079d1c5d0c12ced92a291a2c1de6791dafb0e48de979b65ba8ddf038":
        "[秘藏]附魔宝珠·赋予冰属性",
    "41e578a7fc9289aec1e73cdd0a78a5297fe8779c191dd5f62e9110880b01fd68":
        "[秘藏]附魔宝珠·赋予毒属性",
    "93601a7818cadddf5a295b38fd78895d36c731f6d3d484bb7875c118ece9d40c":
        "新讨伐 +9 防具套装",
    "7b7330ccef709216f62dfa78c2f757759d0123bb39ad6fa64a312cee35854672":
        "新讨伐 +12 防具套装",
    "7dc2846fd209a2c1038177e3e92272adf25a5e6fc7997328c2efed7c32d612fa":
        "新讨伐 +15 防具套装",
    "97ecaa038424e3ef39e0262e1e4957a320a7a7c0b76ca0f887b3780e424446c1":
        "多件装备领取测试",
    "bfaba2fcc67360e96d5f5ec26a8999b6fd2cb052232c9cac800d0724fdc6d66c":
        "主属性提升券测试",
    "bce7c8fe0f526161d3e00b22c785cddb268d32436e3bbfa496511ffdaf1d4e5a":
        "70.7 阶新讨伐装备箱·救赎·强",
    "4109e8d1942c037238430ed2aa10f3243f5dea51b049d7b55249a7a64c74e7d0":
        "70.7 阶新讨伐装备箱·末日·强",
    "e6a7104b4c338fbe4188bf5ae930b84a452db5142c8eccde3101d12ac2cfc305":
        "70.7 阶新讨伐装备箱·和谐·强",
    "fbc972a0f8020d21b273172693666e80f36f63aa01a89ae926db4f4f2cfc5b5c":
        "70.7 阶新讨伐装备箱·邪火·强",
    "a5f2acc46db5a4505d6167702fa767bef4c060b0aa4d4c0688248a6dd064320e":
        "70.7 阶新讨伐装备箱·高傲·强",
    "431dbcc22c339414a190ff92fad73c39a2a40c8ddc475b34500238db8ce292b9":
        "70.7 阶新讨伐装备箱·恶孽·强",
    "b989cb713db5059f044584f0e9beeb2b98c85cb1502afe28323a75dcd1fbef5f":
        "70.7 阶新讨伐首饰箱·勇气 1",
    "8ba9ef20c68b074cbfbf96c2448fc6d6b474b577d9aed68c784947bfc0f0cc29":
        "70.7 阶新讨伐首饰箱·肮脏清道夫 1",
    "b1a39909cd9f1b7dcfc1d109b3646fd19c5ce0323a40e02428ae4806b19d1b9f":
        "70.7 阶新讨伐首饰箱·蛇发女妖三姐妹 1",
    "12ce93bf006d3f794694a70a0372cd87b4fd88c104f0011c14081ec146986695":
        "70.7 阶新讨伐装备箱·救赎·解",
    "0c6ec1974cdfd9a0cb39e3c309208cf22b9896c4c38e2f1ea177041d25bbde98":
        "70.7 阶新讨伐装备箱·末日·解",
    "4ee5f012b9faa60e3803b0cebcfdb2f812736e4d49e00613b9915edf11427f0c":
        "70.7 阶新讨伐装备箱·和谐·解",
    "5c3556f22da9e26e4ed0eb4ccea3f567e37a4276e8a9cecb281b44d3962f66db":
        "70.7 阶新讨伐装备箱·邪火·解",
    "e6ef389eb943d83958c4c5421e39583c3e5d5a9b9273f527cc1fef039989f0e6":
        "70.7 阶新讨伐装备箱·高傲·解",
    "25b7ad9eebd69a16ac7af376c0b1f6cfb966c1a796296fa52ec7f6a5dde6d5af":
        "70.7 阶新讨伐装备箱·恶孽·解",
    "a7eb40a7e947cf4e40143eb308b1e8f5fb1058ce19c3cf1c3601a1e1bbbdf797":
        "70.7 阶新讨伐首饰箱·勇气 2",
    "8f20d0f56eee70e9180847a73c12298a7a930cf4b45c6ee9f3662dc081f1ebe0":
        "70.7 阶新讨伐首饰箱·肮脏清道夫 2",
    "aa5fe060289cd1d6a643fad9d9c647d3ebab4a6faa506cc886bdc59686937b3d":
        "70.7 阶新讨伐首饰箱·蛇发女妖三姐妹 2",
    "fa424481454959c7925c959f6e1fddd3937f88cf321720fa02fca4176df2b642":
        "70.7 阶新讨伐首饰箱·真·时空阁（雷） 1",
    "491b6b57c1acf769977c7824e871ff5bc9f67f9dc564bd3fb83301fb6dec9d94":
        "70.7 阶新讨伐首饰箱·真·时空阁（火） 1",
    "31028e61d3b1eadd7536b114d69f2e30125f1c382f746b8efbdbd73e97784439":
        "70.7 阶新讨伐首饰箱·真·时空阁（毒） 1",
    "e3051dc271d8637bddedc145e740f395605f28a6aa0f7d8d10d301fe39dfb292":
        "70.7 阶新讨伐首饰箱·真·时空阁（冰） 1",
    "0b626a37cb64392379a2b9d0ea4c9f98dcc08aa33aec5daee74f8d22992a894e":
        "70.7 阶新讨伐首饰箱·真·时空阁（暗） 1",
    "62ec613b266b68d8eeea394286275399dbf04ea22ddf4b7f6e44ee1206a1a0c4":
        "70.7 阶新讨伐首饰箱·真·时空阁（雷） 2",
    "1eca5f1ee092875969a22c097870f0582425cade800fa4db5cc9265ce3297e8d":
        "70.7 阶新讨伐首饰箱·真·时空阁（火） 2",
    "ea24b8dd8697f74b2bbdd320336a110bb8cc59a594a824367718ab9e5d558a82":
        "70.7 阶新讨伐首饰箱·真·时空阁（毒） 2",
    "e8d936bcf258bd7558a256c90eda61912bdebe7292083deeb861b8645fef6495":
        "70.7 阶新讨伐首饰箱·真·时空阁（冰） 2",
    "70d3cc9f91ae84207e1f762997af1246416b8ba2dac03cee2daea98632aa9414":
        "70.7 阶新讨伐首饰箱·真·时空阁（暗）",
    "5afd5fb1c972efa335091d2727edd62f21461ef610792452488f3ee8f411b5bb":
        "基础外观变更券测试",
    "fcfe32d47ab1d1cc102e9ba1418f15dd3919f6dd85cd3cdabedd51b52324e3ff":
        "限时强化石",
    "096f7e3731065c50cd0a611140a7f2bbfc279385cb47addb871c135faffabe88":
        "重新鉴定书（至上午 6 点）",
    "99382342df4f07cba3bb33e27ef738c33ed161b9293d248b4ec01461c97ee37a":
        "重新鉴定书（至今年年底）",
    "b680205c587a65e13eb040c5b8d03a2a4a64268934a87d35e9ed0886e790c474":
        "K 点（固定到期）",
    "ea9f9b9f1d02cfde8adedf62e0582d7968e72badb9a8ac3c4831c1f91c809f3d":
        "K 点（相对时限）",
    "d01dc71b8b585ba0b6a6d8992e774b2e9ac2f34514a54b61c3f9f0d5f901dfbd":
        "大刻印宝箱",
    "d7eedcfaa08fdca2929b59434f6d9cfe32250a5ddc23d0220dcb9259399d4b3b":
        "高级团本全套装备",
    "e511948d00a0dc3dbcaa2da004ff3e3e94a8315419bd3d66879d4d8c78cbdb1a":
        "70.7 阶特殊词条测试首饰箱·勇气 1",
    "0dcad34dcf3239ea3ac6faf170501ac73883800acd1b1a9364ca4847faf5c498":
        "70.7 阶特殊词条测试首饰箱·肮脏清道夫 1",
    "5c75d6360212c721df6d6f2aad909b73ba2ff73459b9dc99761121e2053dd009":
        "70.7 阶特殊词条测试首饰箱·蛇发女妖三姐妹 1",
    "491b31a9599fe752429fa035a707cead8a953c2eb88f237b18f5263d13f22e0d":
        "70.7 阶特殊词条测试装备箱·救赎·解",
    "39ae6c50b519b74013a79dd24772e12bb361b588cab4f5d87934fca812a50d8e":
        "70.7 阶特殊词条测试装备箱·末日·解",
    "7b96abd2ae9c1d9f0b8b3f248d978071b12f8268ad0b7af63878e9f1b152994e":
        "70.7 阶特殊词条测试装备箱·和谐·解",
    "7de24b182d4eab1178d7450dcbf164cfeb364fcc852d1105706ce42abb8d0943":
        "70.7 阶特殊词条测试装备箱·邪火·解",
    "56dfb30bbbff29597fa76d62a328ffeb8d670110f5858badeed05a1c5a534f1e":
        "70.7 阶特殊词条测试装备箱·高傲·解",
    "525bb2d6b82270bdd2c4b1b7f9ac6efdd298955667eaef773cb382524e76da15":
        "70.7 阶特殊词条测试装备箱·恶孽·解",
    "f1338ae03b7ad21ae1d6ea8f223cb1be1f543efc3d395285460cf6bb153184b5":
        "70.7 阶特殊词条测试首饰箱·勇气 2",
    "0f6201124a71a3d5e8f8b0a2745312ecdf5b3341933de5976da44ebb7a8070f4":
        "70.7 阶特殊词条测试首饰箱·肮脏清道夫 2",
    "9831fb74ffb4167759833d15ff5e5025ab0a6f3ad3d33674427aaac39bd2f5b1":
        "70.7 阶特殊词条测试首饰箱·蛇发女妖三姐妹 2",
    "53e180895b0ac4afa0b5ffa088d83da9e2132e1820f1bc76e90dc1719a925a7d":
        "战斗积分",
    "c6153d7bd109a603f14858bd0ab98df4c899228007af551902fe17d4fcf0473c":
        "黄色小鸡蛋",
    "206c3f192fa3268562bf55631b2c1faf038070400fc13528913223a573580252":
        "白色小鸡蛋",
    "ade645570e934b51fc667471bfcc898be3b54b929c01199d3b6fb861174a1cf5":
        "玄英小鸡蛋",
    "6bfa16ca6c7f20be4afde9f33c8dbb90855e3f4d81be4826d01fa75868b7de6e":
        "喂养饲料",
    "5ecd25858aaa25fa4f8e792f9ab479b7e9774ee9b82b8d74145ba53bce78c254":
        "复活之翼",
    "8e8f49ec0e7e85ef09647cfa3169049c80e8185977a7b71a9965a30137171988":
        "灵魂之石（高级）",
    "5d4da4ca247848781996eb73db75c143165c47aff3237cbebc1ef22f9c9df687":
        "绑定转换炼成阵（限时）",
    "0e1707db3ee2c244c8d605693e355c75b3d6e50ef6b953f66d52abfe7b90cbec":
        "绑定转换炼成阵",
    "2f654863e244e8c9aa798d5c0015a8ee6e8bf504bd841f98a9e8f1aa7c9e590e":
        "小型卡车",
    "760b97489cf8e40df2889317a45d31636d556c1103c1807c198841a4fdae49bf":
        "积木巨岩魔",
    "d0ab4116e9831f86ef6e83c1daabec3d9965d3b0e418981046c970c6b77887ad":
        "列车",
    "4401610f2e2b1975d3d87d54a35f6a2a271039872f845e541fcda265d4622b4e":
        "迪篮特德",
    "e540808db859c80e9e0d3d7ef79e64d07bec3596c2005519c7d8ea0a7ffaf9ec":
        "阿尔奇金刚",
    "fa4421e3d6cf6d5d1a6392cb075de3574c674c535a0bf99a990aa76fa5be7d43":
        "樱丘",
    "fbd1f98ced90a29bfbc97ad6b7a582d8f33dc75e487722dd61ed5afb56d731a3":
        "兔子",
    "5855d0e870ff21097ab43f6bfd9e8aba2b61771bc9e6ffbf17b38f851b9647db":
        "测试卡车",
    "7ecd93cd424c9eb2cbfc0025d6296ebc65788218aaf0915e8480efc8a3b4f302":
        "猪猪",
    "d3127bcfc9772221f99d27abafcc28e0d3566b1cbd643fbe7a4a07917a335136":
        "黄金猪猪",
    "e27099a2c748f847b41425feb0d075eb9a81ad7dfd3616a1e8398e079c8635a8":
        "巨龙 1",
    "c659daeafd1a4017c55913faa7dc26cf58983007dcf49ec4c6f5ff7841d9b1d1":
        "巨龙 2",
    "732cd469f4e4c3c45dacf2a68743d15bbd157affb4864ff79542eeee316151e3":
        "巨龙 3",
    "9d830af910a562a847178528b087bbeb04c22c9fcb28e71f774c4a6dabc271ba":
        "果冻熊 1",
    "bbbc9290f2c451edab900ab16962b1e617a40ad04e64b1539d51da9b13c31b55":
        "果冻熊 2",
    "ac03723be3799176fb3254d68c745cf2783e76f708062e0852f2eb1697242841":
        "果冻熊 3",
    "69c57e948668bce1ac00728edc8c534d05a03726fe8dc573bad52c24f6130565":
        "果冻熊 4",
    "444a3cb9fca21b4c8cc36da7d98cd2ef9027e057c84e8d04719355a6191f48d4":
        "铁炮夜叉王",
    "312233b79fd9e49cff05b2727ddc82be6743033246b46a29ab4c705468d9b6a0":
        "艾达",
    "ea4a6a30bf99953c513bf61af959122704b58e4a306149d4d8c0b0403ed1931e":
        "坦克雷奥",
    "187cf98938a650d4f06b04c55338f72502fe65216fba3361b359b73c9b2c4f0b":
        "伯登",
    "87394f08724907a353fedb844ee561a729a364e75eca92de3f067a080f87828a":
        "鲨牙",
    "301088ab00e5177ee2aebb3d2e11cf5335965af7910ef56d689121851114bfe2":
        "狄阿罗",
    "268cb68ba8b5c54ff78c520927961c959a22e97d286ee3c38a0d4c3f1d38842d":
        "变身用 1",
    "e9797f912b2db94fb8df9a33b33b3c775609231fee9f05f09a28168651641050":
        "变身用 2",
    "a3e4936f537660f4ab56a37a7de92db8ef33908b291cfc4548c7660ef1f5dc34":
        "蕾切尔",
    "af9f2b1cbca376a86dc598f9d682478f0b64142490d52377f8e53d1c5bb56985":
        "莫里斯",
    "93329cdfd64e3cba2e1b0ddac4afc4ff820ffc635066de4f3aded572f8b10c8f":
        "艾娜",
    "d4e7dd9101ba197cf1367454f925e42c9894910a8d6561b13244586007428953":
        "苍云古齿犼",
    "f05e79690d14da83afba5e23dcd6f404bc12d6cbfb0e360fa87099de80cd02ca":
        "奥尼克斯",
    "1c9f2fdb5f3faa6d5c67a64034f47117a6957d8e3226410ea6e06ec48cd7524c":
        "攻城战车",
    "8da7a7e9feb1cc78e38ffa0220e43157b9b7faebbd87c34fe7d4968bff0bbad6":
        "攻坚车",
    "5c320ffba6cc3568c6b6deb49adba3700034879774ade3645d5ca66717c8ce0d":
        "热气球",
    "ba31e10ad6f3927ba87bb2d61d09c561e850d459db247279fa5408f2198d9f3a":
        "萨摩焰",
    "e7cdd0ebe103e266e232d00b6d75bf095320711faada4c04ee1ac86953369054":
        "地鼠",
    "72c845abcf2a59e2eb44c8e030d8fed3a450878902854f0330281ff94d23563a":
        "狐妮妮",
    "495d6d44a048729894d361adc9dcf6aeffa13729a66a8a748e67be0d8d16e811":
        "零",
    "39415c9cd5aa8fa7ad6f870091b60c7b9a015b9fa0bd370ccec60ad38e447ba1":
        "戈多",
    "521bff0afedee40c16abc1674e51fb0f6206e077c33abcf058e68bf05232f40f":
        "限时测试 1 号",
    "5c45d260b5573e8c09a78f638a38f7cc467e9c8d7a1fc83eec04c6bd82c0bf45":
        "限时测试 2 号",
    "78ee37dd226e5f718822b06b3f042cce51ff607b0cea8636dde36d6eecf33922":
        "限时测试 3 号",
    "c64b448f978b12533fedae4de81f546503542121d4091a5c0d7b91dac98f493a":
        "限时测试 4 号",
    "23b6c5bfebe0eae74c5c57decb2cf29325f386a5b107c079c7612561b4d928a9":
        "世界领主第 1～3 区间 80% 奖励",
    "20043dfbf82c231e7d3cd4525c522584873beb54ec2e68057e5e944b09e1ad0f":
        "世界领主第 1～6 区间 60% 奖励",
    "38475bd2390a2ce1ef8ffef9ea8a05ac4256c4ff51c4b88a6b695ffbcfc8e442":
        "世界领主第 1～3 区间 40% 奖励",
    "e405bcab60076557e8802fc8a5fc19a9cf448977d759eb3f0d17b01596e7d1bc":
        "世界领主第 1～3 区间 20% 奖励",
    "39b9e137f0dc3adc1ce22f9482afdcc11a651de1fdeffa681279cc4fb1ecd96e":
        "世界领主第 1～3 区间 0% 奖励",
    "7ddc0e238b62bba362c61a2e063f6e27062dffe9f7f84a2a0015c21807118511":
        "世界领主第 4～6 区间 80% 奖励",
    "26c0da9a616e2a8331365eee2fd70eb1143e349e7b9d2443a254d24827ef6d86":
        "世界领主第 4～6 区间 60% 奖励",
    "e2f6f52c8400d2a8ebc07d54146d7e6df663c7197ef1d6cfbbd159ad3089c1b1":
        "世界领主第 4～6 区间 40% 奖励",
    "1654bf51f45e2e51ab76a4373326a76b2c242e9ea2083ec2bfd58857fcc0dee8":
        "世界领主第 4～6 区间 20% 奖励",
    "ebca8b42b42e708a5e0e98154b43403c8f9fabe1ca9688a2d994ec4b276e6d5d":
        "世界领主第 4～6 区间 0% 奖励",
    "5efaba24ae05386ce1d66f6511faea24904dd66845ab05d3f54b73654ca8b774":
        "世界领主第 7～9 区间 80% 奖励",
    "4b2d50e34e3b1266d9350c57271128312813b60e589be92bc6126b63e8d6ae99":
        "世界领主第 7～9 区间 60% 奖励",
    "bd50aa63382aa6a7da5fba74978ccf71820104d07a9d4c7ce0f4b706ef094858":
        "世界领主第 7～9 区间 40% 奖励",
    "81fad8f1017bc47a1222df12157d1591e8442709f47d3ef376a2279214ae920f":
        "世界领主第 7～9 区间 20% 奖励",
    "e1b9bf5a8877f713409785e742e133db3526f38d796494b75e34ea4c871a6d10":
        "世界领主第 7～9 区间 0% 奖励",
    "0b5df29d3de32f33fa9f2bb7d3ea77d0347be7f0ff39fc52ce02c821232ffd01":
        "世界领主第 10 区间 80% 奖励",
    "0ba649743b2611ea699f2aa7c641e8c1344111e840f8b88bf7dcea56a32b69d8":
        "世界领主第 10 区间 60% 奖励",
    "190c9d3a2d23b93f2c38fcec28c750689254070b1f5a4b2774994429935eef9c":
        "世界领主第 10 区间 40% 奖励",
    "9352ca262179fb20f6cd7035f6ec8e30b3c4577354b539f5da47b6e358c9b27f":
        "世界领主第 10 区间 20% 奖励",
    "7e946914d7527902ae530ccc055fed44358a203a58f13b36b0749fe1e3eae121":
        "世界领主第 10 区间 0% 奖励",
    "b492dd31c6c4c6018c66e6cf94392bf57d482c29a73bdb57c8b57c9cfe36c411":
        "个人排行第 1 名奖励",
    "f971c8823c8dd2e83ef206976f44208dfa5f87f8e64f1955cb11498a79b48ede":
        "个人排行第 2 名奖励",
    "d835dd08c9adf1a9d81a0b915b3ef92fe6818b75731c3258dd2e1f8ece14fa82":
        "个人排行第 3 名奖励",
    "f8eac000a3117bb3b8c627d2cbdbf8cd46776b045fe50387a35ef2cf6b82d609":
        "公会排行第 1 名奖励",
    "384e02918946565367b484195e872495808213443167bcb8523446951ee9fed5":
        "公会排行第 2 名奖励",
    "9bafb0cb975056fc1fa3bcb4633c16d8093611e120e8e6fced48dc1552c4bfdd":
        "公会排行第 3 名奖励",
    "35e9adaae4e91a604075ccdc1860b5d4e2d71f29c3c1a23336aa8bfb50026e38":
        "怪物召唤石 01",
    "d7a9d23934e88f5471ac1287184528d0c694fb0e4fd3b5b71f4043b7dff61b2d":
        "怪物召唤石 02（2 人队伍）",
    "6deb7e6808cad716beb4d344a841747806549e1aff6537aacac3a4f475f2376e":
        "怪物召唤石 03",
    "535f9341a90e481a293cc5080dedcc48180c4da0036cc785ade2c9c0250c0974":
        "胖小鸡",
    "68cfd3d241fb0067005e34fa6aa407ac9ebd22f82341846f64b77ecb5db6991d":
        "伤害字体测试 01",
    "f7d1490cc639b69ecd2614ced77a79766367f1ddae65ac8c79b1717c0420d1b9":
        "伤害字体测试 02",
    "69576474fc8930d05db0360806820be072ae07c573a36e9f9ed575f808addec8":
        "伤害字体测试 03",
}
