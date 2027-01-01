"""執行 deploy/inno/fileatlas.iss 裡 [Code] 的函式，不必真的執行安裝程式。

只支援那份程式碼用到的 Pascal 語法；Inno 的內建函式與 Windows API 由測試提供（`builtins`，名稱不分大小寫）。
var 參數與會被 API 寫入的緩衝區以 `Ref` 傳入。和 Inno 一樣：字串從 1 開始、超出範圍是錯誤、and／or 會短路。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

_TOKEN = re.compile(r"//[^\n]*|\s+|(?P<str>(?:'(?:[^']|'')*')+)|(?P<num>\$[0-9A-Fa-f]+|\d+)|(?P<char>#\d+)"
                    r"|(?P<id>[A-Za-z_]\w*)|(?P<op>:=|<>|<=|>=|\.\.|[-+*/=<>()\[\],;:.@])")
_FUNCTION = re.compile(r"^(?:function|procedure) (\w+)(?:\((.*?)\))?(?:: *(\w+))?;\n(?!external)", re.MULTILINE | re.DOTALL)
_EMPTY = {"string": "", "ansistring": bytearray(), "boolean": False, "tarrayofstring": []}


class Ref:
    def __init__(self, scope: dict[str, Any], name: str) -> None:
        self.scope, self.name = scope, name

    @property
    def value(self) -> Any:
        return self.scope[self.name]

    @value.setter
    def value(self, v: Any) -> None:
        self.scope[self.name] = v


class PascalError(Exception):
    """RaiseException。"""


class _Exit(Exception):
    pass


class Record:
    """沒有指定型別內容的 record（TFindRec 等）；欄位名稱不分大小寫。"""

    def __init__(self) -> None:
        self.__dict__["fields"] = {}

    def __getattr__(self, name: str) -> Any:
        return self.fields[name.lower()]

    def __setattr__(self, name: str, value: Any) -> None:
        self.fields[name.lower()] = value


def _tokens(code: str) -> list[tuple[str, Any]]:
    out, at = [], 0
    while at < len(code):
        m = _TOKEN.match(code, at)
        if not m:
            raise SyntaxError(code[at:at + 60])
        at = m.end()
        if m["str"]:
            out.append(("lit", m["str"][1:-1].replace("''", "'")))
        elif m["num"]:
            out.append(("lit", int(m["num"][1:], 16) if m["num"][0] == "$" else int(m["num"])))
        elif m["char"]:
            out.append(("lit", chr(int(m["char"][1:]))))
        elif m["id"]:
            out.append(("id", m["id"].lower()))
        elif m["op"]:
            out.append(("op", m["op"]))
    return [*out, ("end", None)]


class Script:
    """`script.call("DirProblem")` 執行一個函式；`builtins` 裡的同名函式優先，測試可以換掉任何一個。"""

    def __init__(self, source: str, builtins: dict[str, Any]) -> None:
        code = source[source.index("[Code]"):]
        self.builtins = {k.lower(): v for k, v in builtins.items()}
        self.globals: dict[str, Any] = {"true": True, "false": False}
        for name, value in re.findall(r"^  (\w+) = (\$[0-9A-F]+|'[^']*');", code, re.MULTILINE):
            self.globals[name.lower()] = _tokens(value)[0][1]
        for names, kind in re.findall(r"^  ([\w, ]+): (\w+);", code[:code.index("\nfunction ")], re.MULTILINE):
            for name in names.split(","):
                self.globals[name.strip().lower()] = self._empty(kind)
        self.functions = {m[1].lower(): (m[2] or "", m[3], code[m.end():]) for m in _FUNCTION.finditer(code)}
        self._parsed: dict[str, tuple] = {}

    @staticmethod
    def _empty(kind: str) -> Any:
        kind = kind.lower()
        if kind in ("tfindrec", "tsecurityattributes"):
            return Record()
        v = _EMPTY.get(kind, 0)
        return v.copy() if isinstance(v, list | bytearray) else v

    def call(self, name: str, *args: Any) -> Any:
        name = name.lower()
        if name in self.builtins:
            fn = self.builtins[name]
            return fn(*args) if callable(fn) else fn
        if name not in self._parsed:
            params, result, body = self.functions[name]
            self._parsed[name] = _Parser(self, params, body).function(), result
        (params, variables, body), result = self._parsed[name]
        scope = {n: self._empty(k) for n, k in variables}
        for (param, by_ref), arg in zip(params, args, strict=True):
            scope[param] = arg if by_ref or not isinstance(arg, Ref) else arg.value
        if result:
            scope["result"] = self._empty(result)
        try:
            body(scope)
        except _Exit:
            pass
        return scope.get("result")


class _Parser:
    """把一個函式轉成 Python 的 closure。"""

    def __init__(self, script: Script, params: str, body: str) -> None:
        self.script = script
        self.params = [(n.strip().lower(), group[0] == "var") for group in
                       (re.match(r"(?:(var|const) )?(.+?):", p.strip()).groups() for p in params.split(";") if p.strip())
                       for n in group[1].split(",")]
        end = re.search(r"^end;$", body, re.MULTILINE)
        self.toks, self.i = _tokens(body[:end.end()]), 0

    def peek(self, *values: Any) -> bool:
        return self.toks[self.i][0] != "lit" and self.toks[self.i][1] in values

    def take(self, *values: Any) -> bool:
        if self.peek(*values):
            self.i += 1
            return True
        return False

    def need(self, value: str) -> None:
        if not self.take(value):
            raise SyntaxError(f"需要 {value}：{self.toks[self.i:self.i + 8]}")

    def name(self) -> str:
        self.i += 1
        return self.toks[self.i - 1][1]

    def function(self) -> tuple:
        variables = []
        if self.take("var"):
            while not self.peek("begin"):
                names = [self.name()]
                while self.take(","):
                    names.append(self.name())
                self.need(":")
                kind = self.name()
                self.need(";")
                variables += [(n, kind) for n in names]
        return self.params, variables, self.statement()

    def block(self, *ends: str) -> Callable:
        todo = []
        while not self.peek(*ends):
            if not self.take(";"):
                todo.append(self.statement())

        def run(s: dict) -> None:
            for x in todo:
                x(s)
        return run

    def statement(self) -> Callable:  # noqa: C901
        if self.take("begin"):
            body = self.block("end")
            self.need("end")
            return body
        if self.take("if"):
            cond = self.expr()
            self.need("then")
            yes = self.statement()
            no = self.statement() if self.take("else") else lambda s: None
            return lambda s: (yes if cond(s) else no)(s)
        if self.take("while"):
            cond = self.expr()
            self.need("do")
            body = self.statement()

            def loop(s: dict) -> None:
                while cond(s):
                    body(s)
            return loop
        if self.take("repeat"):
            body = self.block("until")
            self.need("until")
            cond = self.expr()

            def repeat(s: dict) -> None:
                body(s)
                while not cond(s):
                    body(s)
            return repeat
        if self.take("for"):
            var = self.name()
            self.need(":=")
            first = self.expr()
            step = 1 if self.take("to") else -1
            if step < 0:
                self.need("downto")
            last = self.expr()
            self.need("do")
            body = self.statement()

            def count(s: dict) -> None:
                for v in range(first(s), last(s) + step, step):
                    s[var] = v
                    body(s)
            return count
        if self.take("try"):
            body = self.block("except", "finally")
            final = self.name() == "finally"
            handler = self.block("end")
            self.need("end")

            def attempt(s: dict) -> None:
                if final:
                    try:
                        body(s)
                    finally:
                        handler(s)
                    return
                try:
                    body(s)
                except _Exit:
                    raise
                except Exception as exc:  # noqa: BLE001
                    s["getexceptionmessage"] = str(exc)
                    handler(s)
            return attempt
        if self.peek("case", "with"):
            raise SyntaxError(self.toks[self.i][1])
        target, store = self.reference()
        if self.take(":="):
            value = self.expr()
            return lambda s: store(s, value(s))
        return lambda s: target(s) and None

    def expr(self) -> Callable:
        left = self.simple()
        ops = {"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b,
               ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}
        while self.peek(*ops):
            op, a, b = ops[self.name()], left, self.simple()
            left = lambda s, op=op, a=a, b=b: op(a(s), b(s))  # noqa: E731
        return left

    def simple(self) -> Callable:
        left = self.term()
        ops = {"+": lambda a, b, s: a(s) + b(s), "-": lambda a, b, s: a(s) - b(s), "or": lambda a, b, s: a(s) or b(s)}
        while self.peek(*ops):
            op, a, b = ops[self.name()], left, self.term()
            left = lambda s, op=op, a=a, b=b: op(a, b, s)  # noqa: E731
        return left

    def term(self) -> Callable:
        left = self.factor()

        def both(a: Callable, b: Callable, s: dict) -> Any:
            x = a(s)
            return x and b(s) if isinstance(x, bool) else x & b(s)
        ops = {"*": lambda a, b, s: a(s) * b(s), "div": lambda a, b, s: a(s) // b(s),
               "mod": lambda a, b, s: a(s) % b(s), "and": both}
        while self.peek(*ops):
            op, a, b = ops[self.name()], left, self.factor()
            left = lambda s, op=op, a=a, b=b: op(a, b, s)  # noqa: E731
        return left

    def factor(self) -> Callable:
        if self.toks[self.i][0] == "lit":
            text = self.name()
            while self.toks[self.i][0] == "lit":  # 'a'#13#10'b'
                text += self.name()
            return lambda s: text
        if self.take("not"):
            value = self.factor()
            return lambda s: not value(s)
        if self.take("-"):
            value = self.factor()
            return lambda s: -value(s)
        if self.take("("):
            value = self.expr()
            self.need(")")
            return value
        if self.take("["):
            items = self.arguments("]")
            return lambda s: [x(s) for x in items]
        return self.reference()[0]

    def arguments(self, end: str) -> list[Callable]:
        items = []
        while not self.take(end):
            items.append(self.expr())
            self.take(",")
        return items

    def reference(self) -> tuple[Callable, Callable]:
        name, script = self.name(), self.script

        def own(s: dict) -> dict | None:
            return s if name in s else script.globals if name in script.globals else None

        if self.take("("):
            start = self.i
            args = self.arguments(")")
            # 單獨一個變數：可能是 var 參數或 API 要寫入的緩衝區
            plain = [t[1] if t[0] == "id" else None for t in self._single(start)]

            def get(s: dict) -> Any:
                values = []
                for value, var in zip(args, plain, strict=True):
                    scope = s if var in s else script.globals
                    values.append(Ref(scope, var) if var in scope and not isinstance(scope[var], Ref)
                                  else scope[var] if var in scope else value(s))
                builtin = name in script.builtins and not getattr(script.builtins[name], "refs", False)
                return script.call(name, *[v.value if builtin and isinstance(v, Ref) else v for v in values])
        else:
            def get(s: dict) -> Any:
                scope = own(s)
                if scope is None:
                    return script.call(name)
                return scope[name].value if isinstance(scope[name], Ref) else scope[name]

        def store(s: dict, value: Any) -> None:
            scope = own(s)
            if isinstance(scope[name], Ref):
                scope[name].value = value
            else:
                scope[name] = value

        while self.peek("[", "."):
            base = get
            if self.take("["):
                index = self.expr()
                self.need("]")

                def at(s: dict, base: Callable = base, index: Callable = index) -> tuple[Any, int]:
                    data = base(s)
                    i = index(s) - (0 if isinstance(data, list) else 1)
                    if not 0 <= i < len(data):
                        raise IndexError("Out Of Range")
                    return data, i

                def get(s: dict, at: Callable = at) -> Any:
                    data, i = at(s)
                    return data[i]

                def store(s: dict, value: Any, at: Callable = at) -> None:
                    data, i = at(s)
                    data[i] = value
            else:
                self.need(".")
                field = self.name()
                items = self.arguments(")") if self.take("(") else None

                def get(s: dict, base: Callable = base, field: str = field, items: list | None = items) -> Any:
                    value = getattr(base(s), field)
                    return value if items is None else value(*[x(s) for x in items])

                def store(s: dict, value: Any, base: Callable = base, field: str = field) -> None:
                    setattr(base(s), field, value)
        return get, store

    def _single(self, start: int) -> list[tuple[str, Any]]:
        """剛讀完的參數清單中，每個參數是不是只有一個 token；不是的話以 ("", None) 表示。"""
        out, depth, group = [], 0, []
        for tok in self.toks[start:self.i]:
            closing = tok == ("op", ")") and depth == 0
            if closing or (tok == ("op", ",") and depth == 0):
                if group:
                    out.append(group[0] if len(group) == 1 else ("", None))
                group = []
                continue
            depth += tok[1] in ("(", "[") and tok[0] == "op"
            depth -= tok[1] in (")", "]") and tok[0] == "op"
            group.append(tok)
        return out
