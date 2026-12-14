"""Fail if harness/ imports a product checkout or a Halden policy module."""

import ast
import sys
from pathlib import Path


def _string_value(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    str_node = getattr(ast, "Str", None)
    if str_node is not None and isinstance(node, str_node):
        return node.s
    return None


def _called_name(node):
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def imported_names(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                found.append(node.module)
            for alias in node.names:
                found.append(alias.name)
        elif isinstance(node, ast.Call) and _called_name(node) in ("import_module", "__import__"):
            if node.args:
                value = _string_value(node.args[0])
                if value:
                    found.append(value)
    return found


def _tokens(module_name):
    normalized = module_name.replace("\\", "/").replace("-", "_")
    tokens = []
    for piece in normalized.split("/"):
        tokens.extend(part for part in piece.split(".") if part)
    return [token.lower() for token in tokens]


def name_violation(module_name):
    tokens = _tokens(module_name)
    if "products" in tokens:
        return "product checkout: %s" % module_name
    if any("halden" in token for token in tokens):
        return "Halden policy module: %s" % module_name
    return None


def source_violations(source):
    tree = ast.parse(source)
    found = []
    for module_name in imported_names(tree):
        violation = name_violation(module_name)
        if violation:
            found.append(violation)
    return found


def project_dependencies(text):
    """Return the [project].dependencies names, or None when that list is absent."""
    in_project = False
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped.startswith("[") and stripped.endswith("]") and '"' not in stripped:
            in_project = stripped == "[project]"
            index += 1
            continue
        if in_project and stripped.startswith("dependencies") and "=" in stripped:
            blob = stripped.split("=", 1)[1]
            while blob.count("[") > blob.count("]"):
                index += 1
                if index >= len(lines):
                    break
                blob += "\n" + lines[index]
            names = []
            current = []
            quote = None
            for char in blob:
                if quote:
                    if char == quote:
                        names.append("".join(current))
                        current = []
                        quote = None
                    else:
                        current.append(char)
                elif char in ("'", '"'):
                    quote = char
            return names
        index += 1
    return None


def is_generated_app_package(name):
    base = name.split("[", 1)[0].strip()
    if not base:
        return False
    tokens = _tokens(base)
    if any("halden" in token for token in tokens):
        return True
    return "products" in tokens


def dependency_violations(text):
    names = project_dependencies(text)
    if names is None:
        return ["[project].dependencies is missing"]
    return [
        "generated-app package: %s" % name
        for name in names
        if is_generated_app_package(name)
    ]


def scan_tree(root):
    found = []
    for path in sorted(Path(root).rglob("*.py")):
        violations = source_violations(path.read_text())
        for violation in violations:
            found.append("%s: %s" % (path, violation))
    return found


def main(root=None):
    package = Path(root) if root else Path(__file__).resolve().parent
    problems = scan_tree(package)
    manifest = package / "pyproject.toml"
    problems.extend(dependency_violations(manifest.read_text()))
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
