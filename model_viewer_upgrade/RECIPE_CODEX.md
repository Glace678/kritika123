# 本地只读配方图鉴

用服务端 RecipeCodexExport 命令取得扁平配方 JSON。不加服务器可选的图展开
参数；独立核对导出的 SHA-256 后，在本地运行工坊：

    python -B model_viewer_upgrade/p9_workshop.py \
      --recipe-catalog "$APPROVED_FLAT_EXPORT" --recipe-catalog-sha256 "$APPROVED_SHA256"

通过工坊回环地址进入「网格观察室 → 查看本地配方图鉴」。产物可用物品 ID、
店铺或配方号查找，材料可反查哪些配方使用它。同一产物的多个配方独立展示，
长查询会分页，不丢弃后续配方。展开上游配方时标明循环和显示上限。未解析的物品照原样显示；没有配方不等于
游戏没有该来源。未提供文件时不开放数据，文件内容在重启前不变。

此页不会读取游戏账号或玩家存档，不读写服务器，不下载或上传，不提供掉率。
有静态定义及可用栏位映射也仅证明目录对应关系，不代表当前角色可制作。

独立浏览器回归：

    python -B tools/test_zenith_recipe_browser.py --browser "$APPROVED_CHROMIUM" \
      --catalogue "$APPROVED_FLAT_EXPORT" --sha256 "$APPROVED_SHA256" \
      --loop-product "$KNOWN_LOOP_PRODUCT" --loop-ingredient "$KNOWN_LOOP_INGREDIENT" \
      --loop-recipe "$KNOWN_LOOP_RECIPE" --loop-back-recipe "$KNOWN_LOOP_BACK_RECIPE" \
      --unresolved-product "$KNOWN_UNRESOLVED_PRODUCT" --unresolved-ingredient "$KNOWN_UNRESOLVED_INPUT"

测试依赖 Playwright 与保留浏览器沙箱的受信 Chromium；文件和配方标识来自
调用方授权的服务端导出，不随客户端仓库发布。该回归不验证 GV‑108 的
原版再次挑战动作、神话装备掉落来源或全部游戏数据。

## 静态副本结算候选

工坊可另外显式加载一条服务端只读导出的精确查询。启动时使用
`--settlement-source /path/to/query.json --settlement-source-sha256 SHA256`，
仍通过同一配方页查看。仅展示已核版本中的指定物品、关卡、难度、评分和直接原表来源。
相对权重不换算成概率，不推断怪物掉落、类别抽取、实际资格或最终获得物。
查询文件不放入原游戏目录，不向任何外部服务传输。

可在服务端命令的关卡位置显式传入带引号的 `'*'`，例如
`zenith_settlement_drop_source.py CATALOG GoldRune '*' NORMAL S`。该导出逐一匹配
已登记的同难度副本与同评级主池。配方页可搜索副本 ID，并在保留原始相对权重的同时分页。
未列出某个副本不代表没有其他来源；不展示分类池、必掉或在线角色是否符合入场条件。
