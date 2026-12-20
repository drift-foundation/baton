"""07Q: the one lexical-scope walk the source scans share (`test_boundary_inventory`, `test_source_boundary`)."""
import ast

SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def scope_nodes(node):
    """Walk this body's syntax, without entering another lexical body: a nested function, class or lambda is
    yielded, its own body is not."""
    pending = list(reversed(node.body if isinstance(node.body, list) else [node.body]))
    while pending:
        piece = pending.pop()
        yield piece
        if not isinstance(piece, SCOPES):
            pending.extend(reversed(list(ast.iter_child_nodes(piece))))
