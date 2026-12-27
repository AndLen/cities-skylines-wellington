"""A disk cache for the slow, pure stages of the network build (make_networks.py).

A stage is a function of its inputs alone: it reads no clock and no other files than the ones
named in its key, and it returns plain data (lists, dicts, tuples, floats and numpy values). Its
result is pickled under cache/build/, in a file named after the stage and a hash of

- the inputs, given as bytes or text by the caller (the hash of a file's contents, the options,
  or the pickled output of the stage before),
- the versions of Python, numpy, scipy and Pillow, since a library can change a float, and
- the code the stage runs: the source of the functions, classes and module-level names that the
  stage reaches from its entry points, followed through every script in this folder.

The code is hashed as a syntax tree with the docstrings taken out, so a change to a comment or a
docstring keeps the cache and any other change to code the stage runs throws it away. Code the
stage doesn't reach (the rest of netbuild.py, say, when only separate.py is being worked on)
leaves the cache alone. The reach is found by name: a name used in a function that is also a
top-level name of its module, `module.name` where module is another script of this folder, and
names imported from one. Attributes of objects (frame.xz) can't be followed by name, so name the
class as an entry point too (netbuild.Frame).

What a stage prints is stored with its result and printed again on a hit, so the build's log
reads the same warm as cold.

Environment variables NET_DEBUG and RAIL_DEBUG make the stages print their own diagnostics, so
the cache is not used while either is set. WELLINGTON_BUILD_CACHE names another folder for the
cache. Nothing here is needed to get a correct build: make_networks.py --no-cache turns it off.
"""
import ast
import contextlib
import copy
import hashlib
import io
import os
import pickle
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP = 8     # entries kept for each stage and frame tag; older ones go when a new one is written


def frame_tag(lat, lon, scale):
    """A short name for a map frame, for the cache's file names: the map's name from maps.py
    ("true", "1.5x", "1.75x") or the centre and scale of any other frame."""
    import maps
    m = maps.for_frame(lat, lon, scale)
    if m:
        return "true" if m.is_true_scale else m.name
    return f"{lat:.4f}_{lon:.4f}_{scale:g}"


def cache_dir():
    return os.environ.get("WELLINGTON_BUILD_CACHE") or os.path.join(os.path.dirname(HERE), "cache", "build")


# ---------------------------------------------------------------- the code a stage runs
class _Module:
    """The top-level names of one script, each with the statements that define or change it."""

    def __init__(self, name):
        self.name = name
        with open(os.path.join(HERE, name + ".py"), encoding="utf-8-sig") as fh:
            tree = ast.parse(fh.read())
        self.defs = {}        # name -> statements, in source order
        self.imports = {}     # alias -> (script, attribute or None) for imports of other scripts
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if _is_script(a.name):
                        self.imports[a.asname or a.name] = (a.name, None)
            elif isinstance(n, ast.ImportFrom) and n.module and _is_script(n.module):
                for a in n.names:
                    self.imports[a.asname or a.name] = (n.module, a.name)
        for stmt in tree.body:
            for name in _defined(stmt):
                self.defs.setdefault(name, []).append(stmt)


def _is_script(name):
    return "." not in name and os.path.exists(os.path.join(HERE, name + ".py"))


def _base(target):
    """The name a store target changes: x, x[i] and x.a all change x."""
    while isinstance(target, (ast.Subscript, ast.Attribute)):
        target = target.value
    return target.id if isinstance(target, ast.Name) else None


def _defined(stmt):
    """The top-level names a statement defines or changes."""
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt.name]
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        return []
    out = []
    for n in ast.walk(stmt):
        if isinstance(n, (ast.Name, ast.Subscript, ast.Attribute)) and isinstance(getattr(n, "ctx", None), ast.Store):
            b = _base(n)
            if b:
                out.append(b)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            # a call such as TABLE.update(...) or ROWS.append(...) at the top level changes the table
            if isinstance(stmt, ast.Expr) and stmt.value is n:
                b = _base(n.func)
                if b:
                    out.append(b)
    return list(dict.fromkeys(out))


_modules = {}


def _module(name):
    if name not in _modules:
        _modules[name] = _Module(name)
    return _modules[name]


def _stores(body, args=None):
    """The names a function body (or a class body) binds itself, so that a use of one of them is
    not a use of a top-level name. Nested functions and classes bind only their own name here, and
    comprehensions bind nothing outside themselves."""
    names = set()
    if args is not None:
        for a in args.posonlyargs + args.args + args.kwonlyargs + [x for x in (args.vararg, args.kwarg) if x]:
            names.add(a.arg)
    stack = list(body)
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
            continue
        if isinstance(n, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            names.add(n.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
            names.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            names.add(n.rest)
        elif isinstance(n, ast.Global):
            names.difference_update(n.names)
        stack.extend(ast.iter_child_nodes(n))
    for n in ast.walk(ast.Module(body=list(body), type_ignores=[])):
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            names.difference_update(n.names)
    return names


def _local_imports(body):
    """The scripts a function body imports itself (`import corners` or `import netbuild as nb`
    inside the function, but not inside a function nested in it), as alias -> (script, attribute
    or None), the same as _Module.imports."""
    out = {}
    stack = list(body)
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(n, ast.Import):
            for a in n.names:
                if _is_script(a.name):
                    out[a.asname or a.name] = (a.name, None)
        elif isinstance(n, ast.ImportFrom) and n.module and _is_script(n.module):
            for a in n.names:
                out[a.asname or a.name] = (n.module, a.name)
        stack.extend(ast.iter_child_nodes(n))
    return out


def _reaches(node, mod):
    """The (script, name) pairs a statement refers to. A name that the function or class around
    the use binds itself (a parameter, a loop variable, anything assigned) is not a reference to
    a top-level name, even when a top-level name has the same spelling. A script that a function
    imports in its own body is followed like one imported at the top of the file: after a local
    `import corners`, `corners.SPAN` reaches corners.SPAN."""
    out = set()

    def visit(n, bound, local):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            a = n.args
            for d in a.defaults + [x for x in a.kw_defaults if x is not None] + getattr(n, "decorator_list", []):
                visit(d, bound, local)
            body = [n.body] if isinstance(n, ast.Lambda) else n.body
            own = _local_imports(body)
            inner = (bound | _stores(body, a)) - set(own)
            inner_local = {**local, **own} if own else local
            for b in body:
                visit(b, inner, inner_local)
            if not isinstance(n, ast.Lambda):
                for x in [n.returns] + [p.annotation for p in a.posonlyargs + a.args + a.kwonlyargs]:
                    if x is not None:
                        visit(x, bound, local)
            return
        if isinstance(n, ast.ClassDef):
            for d in n.decorator_list + n.bases + [k.value for k in n.keywords]:
                visit(d, bound, local)
            inner = bound | _stores(n.body)
            for b in n.body:
                # methods don't see the class's own names
                visit(b, bound if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef)) else inner, local)
            return
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = set(bound)
            for k, g in enumerate(n.generators):
                visit(g.iter, bound if k == 0 else frozenset(inner), local)
                inner |= {m.id for m in ast.walk(g.target) if isinstance(m, ast.Name)}
                for c in g.ifs:
                    visit(c, frozenset(inner), local)
            inner = frozenset(inner)
            for e in ([n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt]):
                visit(e, inner, local)
            return
        if isinstance(n, ast.Name):
            # a name bound in the function hides a script imported around it under that name
            if isinstance(n.ctx, ast.Load) and n.id not in bound:
                if n.id in local:
                    if local[n.id][1]:
                        out.add(local[n.id])
                elif n.id in mod.defs:
                    out.add((mod.name, n.id))
                elif n.id in mod.imports and mod.imports[n.id][1]:
                    out.add(mod.imports[n.id])
            return
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id not in bound:
            target = local[n.value.id] if n.value.id in local else mod.imports.get(n.value.id)
            if target and target[1] is None:
                if n.attr in _module(target[0]).defs:
                    out.add((target[0], n.attr))
                return
        if isinstance(n, ast.ImportFrom) and n.module and _is_script(n.module):
            for a in n.names:
                out.add((n.module, a.name))
        for c in ast.iter_child_nodes(n):
            visit(c, bound, local)

    visit(node, frozenset(), {})
    return out


def _plain(node):
    """A copy of a statement without docstrings, for hashing."""
    node = copy.deepcopy(node)
    for n in ast.walk(node):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                n.body = n.body[1:] or [ast.Pass()]
    return node


def reach(entries):
    """Every (script, name) the entry points use, followed through the scripts."""
    todo, seen = list(entries), set()
    while todo:
        script, name = todo.pop()
        if (script, name) in seen:
            continue
        mod = _module(script)
        if name not in mod.defs:
            continue
        seen.add((script, name))
        for stmt in mod.defs[name]:
            todo.extend(_reaches(stmt, mod) - seen)
    return sorted(seen)


def code_hash(entries):
    """A hash of the code that the entry points, given as (script, name), run."""
    h = hashlib.sha256()
    for script, name in reach(entries):
        for stmt in _module(script).defs[name]:
            h.update(f"{script}.{name}\n".encode())
            h.update(ast.dump(_plain(stmt), include_attributes=False).encode())
    return h.hexdigest()


# ---------------------------------------------------------------- the inputs
def file_hash(path):
    """A hash of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def data_hash(obj):
    """A hash of plain data, through its pickle. The same data pickles to the same bytes, whether
    it was just made or was read back from the cache."""
    return hashlib.sha256(pickle.dumps(obj, protocol=4)).hexdigest()


def versions():
    import numpy, scipy, PIL
    return f"python {sys.version} numpy {numpy.__version__} scipy {scipy.__version__} pillow {PIL.__version__}"


# ---------------------------------------------------------------- the cache
class _Tee(io.TextIOBase):
    """Writes to the real output and keeps a copy."""

    def __init__(self, out):
        self.out, self.kept = out, []

    def write(self, s):
        self.kept.append(s)
        return self.out.write(s)

    def flush(self):
        self.out.flush()


def enabled():
    return not (os.environ.get("NET_DEBUG") or os.environ.get("RAIL_DEBUG"))


def cached(stage, inputs, entries, compute, use=True, tag=""):
    """The result of compute(), from the cache when this stage was run before with the same
    inputs and code. inputs is a string or a list of strings (see file_hash and data_hash);
    entries are the stage's entry points as (script, name); compute takes no arguments. With
    use=False the cache is neither read nor written.

    tag (frame_tag) names the map the entry belongs to. It goes in the file name, not the key,
    and the newest KEEP entries are kept for each stage and tag, so the three maps and an
    experiment on one of them don't push each other's entries out. Tagged files are named
    "<stage>.<tag>-<key>.pkl", which the older code's pruning (every "<stage>-*.pkl") leaves alone."""
    if not (use and enabled()):
        return compute()
    h = hashlib.sha256()
    for part in [stage, versions(), code_hash(entries)] + ([inputs] if isinstance(inputs, str) else list(inputs)):
        h.update(str(part).encode())
        h.update(b"\0")
    key = h.hexdigest()[:24]
    folder = cache_dir()
    group = f"{stage}.{tag}-" if tag else f"{stage}-"
    path = os.path.join(folder, f"{group}{key}.pkl")
    try:
        with open(path, "rb") as fh:
            result, log = pickle.load(fh)
    except Exception:        # not there, or not readable (a partly written file, an older layout)
        result = None
    else:
        sys.stdout.write(log)
        print(f"  ({stage}: reused from the build cache, {os.path.basename(path)})")
        with contextlib.suppress(OSError):
            os.utime(path)   # so pruning keeps what is in use
        return result
    tee = _Tee(sys.stdout)
    with contextlib.redirect_stdout(tee):
        result = compute()
    try:
        os.makedirs(folder, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "wb") as fh:
            pickle.dump((result, "".join(tee.kept)), fh, protocol=4)
        os.replace(tmp, path)
        old = sorted((os.path.getmtime(os.path.join(folder, f)), f) for f in os.listdir(folder)
                     if f.startswith(group) and f.endswith(".pkl"))
        for _, f in old[:-KEEP]:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(folder, f))
    except OSError as e:
        print(f"  ({stage}: the build cache could not be written: {e})")
    return result
