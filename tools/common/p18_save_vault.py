"""【职责】机主在本机发出 save snapshot/list/verify/restore；没有隐式上传，没有默认实写。
【上下游】一人保管库、原数据库和指定时间点。只有 --apply 与独立当前摘要都吻合才原子恢复。
【不变量】不复用或替代游戏登录；本地操作者必须已有文件权限，不在普通游戏聊天公开余额。
【修改指南】真实云存档必须另行指定私有源和接收权限，本命令不把任何玩家库交给公开仓。
"""

from contextlib import closing
from pathlib import Path
from .p18_save_chunks import pack, prepare, transaction, unpack
from .p18_save_exchange import export, restore_exchange
from .p18_save_projection import capture, connect, decode, encode
from .p18_save_restore import restore


def require_separate_files(game, vault):
    if game.resolve() == vault.resolve() or (
        game.exists() and vault.exists() and game.samefile(vault)
    ):
        raise ValueError("game and private vault must differ")


def run(a):
    if a.operation in ("snapshot", "restore"):
        require_separate_files(a.game_db, a.vault)
    with closing(prepare(a.vault)) as v:
        if a.operation == "list":
            q = "SELECT id,utc,sha256,raw_size FROM snapshot WHERE owner=? ORDER BY id DESC LIMIT 30"
            return {
                "snapshots": [
                    dict(zip(("id", "utc", "sha256", "bytes"), r, strict=True))
                    for r in v.execute(q, (a.character,))
                ]
            }
        if a.operation == "verify":
            raw, sha = unpack(v, a.character, a.snapshot)
            doc = decode(raw.splitlines(keepends=True))
            return {
                "sha256": sha,
                "bytes": len(raw),
                "rows": {k: len(v) for k, v in doc["rows"].items()},
            }
        if a.operation == "export":
            return export(v, a.character, a.snapshot, a.directory)
        if a.operation == "import":
            return restore_exchange(v, a.character, a.manifest, a.manifest_sha256)
        with closing(connect(a.game_db, getattr(a, "apply", False))) as game:
            if a.operation == "restore":
                return restore(
                    game, v, a.character, a.snapshot, a.expected_current_sha256, a.apply
                )
            with transaction(game):
                doc, omitted = capture(game, a.character)
            return {
                **pack(v, a.character, encode(doc)),
                "unselected_columns_by_domain": omitted,
            }


def register(commands):
    p = commands.add_parser(
        "save-vault", help="单角色个人钱包/物品/个人仓：私有增量保管、核验及原子恢复"
    )
    p.add_argument("--vault", required=True, type=Path)
    p.add_argument("--character", required=True, type=int)
    sub = p.add_subparsers(dest="operation", required=True)
    for name in ("snapshot", "list", "verify", "restore", "export", "import"):
        x = sub.add_parser(name)
        x.set_defaults(run=run)
        if name in ("snapshot", "restore"):
            x.add_argument("--game-db", required=True, type=Path)
        if name in ("verify", "restore", "export"):
            x.add_argument("--snapshot", required=True, type=int)
        if name == "restore":
            x.add_argument("--expected-current-sha256")
            x.add_argument("--apply", action="store_true")
        if name == "export":
            x.add_argument("--directory", required=True, type=Path)
        if name == "import":
            x.add_argument("--manifest", required=True, type=Path)
            x.add_argument("--manifest-sha256", required=True)
