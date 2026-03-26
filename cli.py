"""
Local File Archive 命令行入口
用法示例：
  python cli.py check
  python cli.py scan --dirs D:/Documents
  python cli.py run --dirs D:/Documents
  python cli.py run --dirs D:/Documents --execute
  python cli.py cache --clear
  python cli.py index --show          # 查看分类索引
  python cli.py index --search 关键词  # 搜索索引
"""
import argparse
import logging
import sys
from pathlib import Path

# 将项目根目录加入路径
sys.path.insert(0, str(Path(__file__).parent))

from config import get_config
from core.index_manager import IndexManager
from core.pipeline import Pipeline, PipelineEvent
from core.scanner import FileScanner


def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    fmt = "%(asctime)s [%(levelname)s] %(message)s"
    logging.basicConfig(
        level=level,
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stdout),
        ]
    )
    # 文件日志
    try:
        cfg = get_config()
        log_file_str = cfg["paths"].get("log_file", "")
        if not log_file_str:
            log_file = Path(__file__).parent / "logs" / "fileai.log"
        else:
            log_file = Path(log_file_str)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(str(log_file), encoding="utf-8")
        fh.setFormatter(logging.Formatter(fmt))
        logging.getLogger().addHandler(fh)
    except Exception:
        pass


def cmd_check(args):
    """检查环境（Ollama是否在线，模型是否安装）"""
    print("🔍 检查运行环境...\n")
    pipeline = Pipeline()
    ok = pipeline.check_environment()
    if ok:
        print("\n✅ 环境检查通过，可以开始使用！")
    else:
        print("\n❌ 环境检查失败，请按提示修复。")
    pipeline.close()


def cmd_scan(args):
    """扫描文件，仅统计，不分类"""
    dirs = args.dirs or get_config()["paths"]["source_dirs"]
    print(f"🔍 扫描目录: {dirs}\n")

    scanner = FileScanner()
    by_ext = {}
    total = 0
    large = 0

    for fi in scanner.scan(dirs):
        total += 1
        ext = fi.extension
        by_ext[ext] = by_ext.get(ext, 0) + 1
        if fi.is_large:
            large += 1

    print(f"📄 发现文件总数: {total}")
    print(f"📦 大文件（将抽样）: {large}")
    print("\n按格式分布:")
    for ext, count in sorted(by_ext.items(), key=lambda x: -x[1]):
        print(f"  {ext:8s}: {count} 个")


def cmd_run(args):
    """运行完整分类和整理流程"""
    dirs = args.dirs or get_config()["paths"]["source_dirs"]
    dry_run = not args.execute  # 默认 dry_run=True

    print(f"\n{'🔎 预览模式' if dry_run else '⚡ 执行模式'} | 目录: {dirs}")
    if dry_run:
        print("提示：加 --execute 参数可真正执行整理操作\n")

    pipeline = Pipeline()

    # 进度回调
    def on_event(data: PipelineEventData):
        if data.event == PipelineEvent.PROGRESS:
            bar_len = 30
            filled = int(bar_len * data.current / max(data.total, 1))
            bar = "█" * filled + "░" * (bar_len - filled)
            fname = ""
            if data.file_info:
                fname = data.file_info.name[:40]
            print(f"\r[{bar}] {data.current}/{data.total} {fname:<40}", end="", flush=True)
        elif data.event == PipelineEvent.LOG:
            print(f"\n  {data.message}")

    pipeline.subscribe(on_event)

    try:
        pipeline.run(source_dirs=dirs, dry_run=dry_run)
        print()  # 换行

    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断操作")
    finally:
        pipeline.close()


def cmd_cache(args):
    """缓存管理"""
    from core.cache import MetadataDB
    db = MetadataDB()
    if args.clear:
        db.clear()
        print("✅ 缓存已清空")
    db.close()


def cmd_index(args):
    """分类索引管理"""
    cfg = get_config()
    idx_path = cfg["paths"].get("index_file", "")
    idx = IndexManager(idx_path if idx_path else None)
    idx.load()

    if args.show:
        stats = idx.get_stats()
        print(f"\n📂 分类索引: {idx.path}")
        print(f"   总文件数: {stats['total_files']}")
        print(f"   总分类数: {stats['total_categories']}")
        print(f"   叶子分类: {stats['leaf_categories']}")
        print()

        tree = idx.get_full_index_text()
        if tree:
            print(tree)
        else:
            print("（索引为空，尚未整理过任何文件）")

    elif args.search:
        keyword = args.search
        results = idx.search_files(keyword)
        print(f"\n🔍 搜索 \"{keyword}\" - 找到 {len(results)} 个结果:\n")
        for r in results[:50]:
            cat = r.get("_category", "?")
            name = r.get("final", r.get("original", "?"))
            summary = r.get("summary", "")
            print(f"  [{cat}] {name}")
            if summary:
                print(f"    {summary[:80]}...")

    elif args.check_dup:
        # 检测同级相似路径，供用户确认合并
        threshold = getattr(args, "dup_threshold", 0.6)
        groups = idx.find_duplicate_paths(similarity_threshold=threshold)
        if not groups:
            print("\n✅ 未发现疑似重复的同级分类路径（相似度阈值 ≥ {:.0%}）".format(threshold))
        else:
            print(f"\n⚠️  发现 {len(groups)} 组疑似重复路径（相似度阈值 ≥ {threshold:.0%}）：\n")
            for i, group in enumerate(groups, 1):
                print(f"  [{i}] 相似组（共 {len(group)} 条）：")
                for path in group:
                    file_count = len(idx.get_category_files(path))
                    print(f"       - {path}（{file_count} 个文件）")
            print()
            print("建议：对同一组中的路径，手动决定保留哪一条并在 index.yaml 中合并。")
            print("      合并后重新运行整理流程，AI 将自动复用已有路径而非新建变体。")

    idx.save()


def main():
    parser = argparse.ArgumentParser(
        prog="fileai",
        description="Local File Archive - 本地智能文档整理工具（powered by Ollama）",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="详细日志")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # check
    p_check = subparsers.add_parser("check", help="检查Ollama环境和模型")
    p_check.set_defaults(func=cmd_check)

    # scan
    p_scan = subparsers.add_parser("scan", help="扫描文件（仅统计，不分类）")
    p_scan.add_argument("--dirs", nargs="+", help="源目录（覆盖配置文件）")
    p_scan.set_defaults(func=cmd_scan)

    # run
    p_run = subparsers.add_parser("run", help="运行分类和整理")
    p_run.add_argument("--dirs", nargs="+", help="源目录（覆盖配置文件）")
    p_run.add_argument("--execute", action="store_true",
                       help="实际执行整理（默认仅预览）")
    p_run.set_defaults(func=cmd_run)

    # cache
    p_cache = subparsers.add_parser("cache", help="缓存管理")
    p_cache.add_argument("--clear", action="store_true", help="清空分类缓存")
    p_cache.set_defaults(func=cmd_cache)

    # index
    p_index = subparsers.add_parser("index", help="分类索引管理")
    p_index.add_argument("--show", action="store_true", help="显示完整索引树")
    p_index.add_argument("--search", type=str, help="按关键词搜索文件")
    p_index.add_argument("--check-dup", action="store_true",
                         help="检测索引中疑似重复/相似的同级分类路径")
    p_index.add_argument("--dup-threshold", type=float, default=0.6,
                         metavar="0.0-1.0",
                         help="相似度阈值（默认 0.6，越低越宽松）")
    p_index.set_defaults(func=cmd_index)

    args = parser.parse_args()
    setup_logging(args.verbose)
    args.func(args)


if __name__ == "__main__":
    main()
