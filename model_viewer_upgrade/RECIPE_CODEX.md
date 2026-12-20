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

可选 `--recipe-role-static "$APPROVED_REVIEWED_STATIC_DB"` 为同一固定摘要的配方导出
追加角色栏位筛选。静态库只读，已核对类别限装备和消耗品；其他类别记为未核对，
缺失或重复定义分别标注。等级、阶位、玩家持有量、可制作性和掉率均不由此确认。
不启用此选项时仍返回原始导出字节。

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

## 工坊只读显示

现有命令增加 --json 生成同一核对结果的 JSON，原文本方式不变。
在已经启动同一配方工坊的本机来源侧可以显式设置 --boss-source
REPORT SHA256 ITEM。报告必须与给定材料及可识别的静态来源摘要相同，
仅提供 GET 只读显示；没有上传、游戏账号或掉率查询接口，默认隐藏。

真实 Chromium 159 从真实 Java 原资料回执读取上述 HELL 案例，
显示领主、关卡和原具名物件路径；错物件或错报告 SHA 拒绝，
默认路径返回 404。不承诺战斗掉落、实际概率、保底或拾取。

## 仅按物件 ID 的反查

BossDropSourceInspector 现在也可用 <Common/Database>
<approved-catalog> --item ITEM_ID。按已注册原版关卡逐一对照该物件、
明确难度、具名出生与 BOSS 专属直接池；不会把泛阶池、分类池、
未核确的场景/难度或概率当成来源。结果仍通过原本机工坊的
报告摘要和准确目标开关显示，老单条报告继续工作。

真实国服只读验证扫描 396 个注册唯一关卡，原文件缺失数为 0；
RgSp_Coin_01 确认一条 HELL Lanips_A；另一件真实物品在已查
范围没找到，报告 coverageComplete=false，不表示没有掉落来源。
真实 Chromium 同一路径读取两类报告；没有运行原版击杀、
掉率或拾取，也没有打开私人玩家库。
