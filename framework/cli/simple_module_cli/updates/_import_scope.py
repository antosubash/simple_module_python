"""Scope-aware AST helpers for ``simple_module_cli.updates.import_codemod``."""

from __future__ import annotations

import ast
from collections.abc import Callable

_SCOPE_NODES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def dotted_name(node: ast.AST) -> str | None:
    """Return ``a.b.c`` for a chain of Name/Attribute nodes, else None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted_name(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def import_string_targets(node: ast.Call) -> list[ast.Constant]:
    """Return string literal args in recognized import/patch call positions."""
    callee = dotted_name(node.func)
    if callee is None:
        return []
    if callee == "patch" or callee.endswith(".patch"):
        kw = "target"
    elif callee == "patch.dict" or callee.endswith(".patch.dict"):
        kw = "in_dict"
    elif callee in {"import_module", "find_spec", "resolve_name"} or callee.endswith(
        (".import_module", ".find_spec", ".resolve_name")
    ):
        kw = "name"
    elif callee == "monkeypatch.setattr" or callee.endswith(".monkeypatch.setattr"):
        kw = "target"
    else:
        return []
    targets: list[ast.Constant] = []
    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        targets.append(node.args[0])
    for keyword in node.keywords:
        if (
            keyword.arg == kw
            and isinstance(keyword.value, ast.Constant)
            and isinstance(keyword.value.value, str)
        ):
            targets.append(keyword.value)
    return targets


def _arg_names(args: ast.arguments) -> set[str]:
    names = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


def collect_scope(
    nodes: list[ast.AST],
    resolve_fn: Callable[[str], str | None],
    extra_bindings: set[str] | None = None,
) -> tuple[dict[str, str], set[str], set[str], set[str]]:
    """Collect bare renamed imports, other bindings, ``global`` and ``nonlocal`` names."""
    bare: dict[str, str] = {}
    other: set[str] = set(extra_bindings or ())
    globals_: set[str] = set()
    nonlocals_: set[str] = set()
    stack = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            other.add(node.name)
            continue
        if isinstance(node, _SCOPE_NODES):
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname is not None:
                    other.add(alias.asname)
                elif (new := resolve_fn(alias.name)) is not None:
                    bare[alias.name] = new
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    other.add(alias.asname or alias.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            other.add(node.id)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            other.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            other.add(node.rest)
        elif isinstance(node, ast.Global):
            globals_.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            nonlocals_.update(node.names)
        stack.extend(ast.iter_child_nodes(node))
    return bare, other, globals_, nonlocals_


def _outer_rebindings(nodes: list[ast.AST], *, is_global: bool) -> set[str]:
    """Root names modified via ``global`` (or ``nonlocal``) in nested functions."""
    rebound: set[str] = set()
    for root in nodes:
        for node in ast.walk(root):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _, other, globals_, nonlocals_ = collect_scope(list(node.body), lambda _: None)
                rebound.update(other & (globals_ if is_global else nonlocals_))
    return rebound


class ScopeWalker(ast.NodeVisitor):
    """Walk an AST tracking bare-import bindings and shadowing across Python scopes."""

    def __init__(
        self,
        *,
        resolve_fn: Callable[[str], str | None],
        on_import: Callable[[ast.Import], None],
        on_from: Callable[[ast.ImportFrom], None],
        on_string: Callable[[ast.Constant], None],
        on_attr: Callable[[ast.Attribute, str, str, bool], None],
    ) -> None:
        self._resolve = resolve_fn
        self._on_import = on_import
        self._on_from = on_from
        self._on_string = on_string
        self._on_attr = on_attr
        self._envs: list[dict[str, tuple[dict[str, str], bool]]] = [{}]

    def _push_scope(self, nodes: list[ast.AST], extra_bindings: set[str] | None = None) -> None:
        bare, other, globals_, nonlocals_ = collect_scope(nodes, self._resolve, extra_bindings)
        outer = globals_ | nonlocals_
        env = {k: (dict(v[0]), v[1]) for k, v in self._envs[-1].items()}
        by_root: dict[str, dict[str, str]] = {}
        for old, new in bare.items():
            by_root.setdefault(old.split(".")[0], {})[old] = new
        for name in other - outer:
            if name in by_root:
                env[name] = (by_root[name], True)
            else:
                env.pop(name, None)
        for root, mapping in by_root.items():
            if root in (other - outer):
                continue
            prev_map, prev_ambig = env.get(root, ({}, False))
            env[root] = ({**prev_map, **mapping}, prev_ambig or (root in other))
        self._envs.append(env)

    def visit(self, node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._visit_func(node)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            self._visit_comp(node)
        else:
            super().visit(node)

    def visit_Module(self, node: ast.Module) -> None:
        self._push_scope(list(node.body), _outer_rebindings(list(node.body), is_global=True))
        for stmt in node.body:
            self.visit(stmt)
        self._envs.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        ann_nodes = [
            a.annotation
            for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            if a.annotation is not None
        ]
        for extra in (
            node.args.vararg.annotation if node.args.vararg else None,
            node.args.kwarg.annotation if node.args.kwarg else None,
            node.returns,
        ):
            if extra is not None:
                ann_nodes.append(extra)
        for child in (
            *node.decorator_list,
            *ann_nodes,
            *node.args.defaults,
            *(d for d in node.args.kw_defaults if d is not None),
        ):
            self.visit(child)
        extra_names = _arg_names(node.args) | _outer_rebindings(list(node.body), is_global=False)
        self._push_scope(list(node.body), extra_names)
        for stmt in node.body:
            self.visit(stmt)
        self._envs.pop()

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for d in (*node.args.defaults, *(x for x in node.args.kw_defaults if x is not None)):
            self.visit(d)
        self._push_scope([node.body], _arg_names(node.args))
        self.visit(node.body)
        self._envs.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for child in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(child)
        self._push_scope(list(node.body))
        for stmt in node.body:
            self.visit(stmt)
        self._envs.pop()

    def _visit_comp(
        self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
    ) -> None:
        self.visit(node.generators[0].iter)
        self._push_scope([g.target for g in node.generators])
        for idx, gen in enumerate(node.generators):
            if idx > 0:
                self.visit(gen.iter)
            for cond in gen.ifs:
                self.visit(cond)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self._envs.pop()

    def visit_Import(self, node: ast.Import) -> None:
        self._on_import(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._on_from(node)

    def visit_Call(self, node: ast.Call) -> None:
        for target in import_string_targets(node):
            self._on_string(target)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        old = dotted_name(node)
        if old is not None:
            entry = self._envs[-1].get(old.split(".")[0])
            if entry is not None:
                mapping, ambiguous = entry
                if old in mapping:
                    self._on_attr(node, old, mapping[old], ambiguous)
                    return
        self.generic_visit(node)
