"""Checks of source *text* only. Never open a user path, import it or run it."""
from pyflakes.checker import Checker
from pyflakes.messages import ImportStarUsed, UndefinedLocal, UndefinedName


def python_names(tree):
    """Use the same AST that has already passed Python's compiler checks."""
    try:
        messages = Checker(tree, filename='<roundtable>').messages
    except (RecursionError, MemoryError, ValueError, AttributeError, TypeError, KeyError, IndexError):
        return 'failed', 'Pyflakes 未能完成检查，请简化过深的嵌套或拆分文件。'
    errors = sorted((m for m in messages if isinstance(m, (UndefinedLocal, UndefinedName))),
                    key=lambda m: (m.lineno, m.col))
    if errors:
        def describe(m):
            name = m.message_args[0]
            label = '局部变量在赋值前被引用' if isinstance(m, UndefinedLocal) else '未找到定义'
            return f'第 {m.lineno} 行，{name[:60]} {label}'
        detail = '。'.join(describe(m) for m in errors[:5]) + '。'
        if len(errors) > 5:
            detail += f'共 {len(errors)} 处，仅列前 5 处。'
        return 'failed', detail
    if any(isinstance(m, ImportStarUsed) for m in messages):
        return 'not_run', '使用了星号导入，Pyflakes 无法判断全部名称是否已定义。'
    return 'passed', '在当前文件中，Pyflakes 未报告未定义名称或局部变量提前引用。未加载依赖。'


def web_syntax(extension, content):
    """Only rely on a parsed tree, without installing a JS runtime or dependencies."""
    from tree_sitter import Language, Parser
    if extension == '.js':
        import tree_sitter_javascript as grammar
    else:
        import tree_sitter_css as grammar
    try:
        tree = Parser(Language(grammar.language())).parse(content.encode('utf-8'))
        node = tree.root_node
        if not node.has_error:
            return 'passed', 'Tree-sitter 未发现语法树错误。未检查依赖、运行结果、样式效果或浏览器兼容性。'
        # The parser recovers from incomplete input. Find the first missing
        # node or ERROR, without recursively visiting an untrusted tree.
        while not node.is_error and not node.is_missing:
            child = next((c for c in node.children if c.has_error), None)
            if child is None:
                break
            node = child
        line = node.start_point.row + 1
        return 'failed', f'第 {line} 行附近无法完整解析，请检查括号、标点及语法。'
    except (ValueError, RuntimeError, MemoryError, OverflowError):
        return 'failed', 'Tree-sitter 未能完成语法检查，请简化或拆分文件。'
