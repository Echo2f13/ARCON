"""Mends the wake-word model. The published "mobile" encoder adds a copy of the last frame before it halves the sound, although
16 frames need nothing added; the next step then gets 17 and stops. Here that step gets the 16 frames directly.

Works on the file's own format (protobuf), so no library is needed.
"""


def number(b, i):
    n = s = 0
    while True:
        x = b[i]
        i += 1
        n |= (x & 127) << s
        s += 7
        if x < 128:
            return n, i


def as_number(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def fields(b):
    """(number, kind, value) of every field, in order."""
    i = 0
    while i < len(b):
        tag, i = number(b, i)
        kind = tag & 7
        if kind == 0:
            v, i = number(b, i)
        else:
            if kind == 2:
                n, i = number(b, i)
            else:
                n = {5: 4, 1: 8}[kind]
            v = b[i : i + n]
            i += n
        yield tag >> 3, kind, v


def together(all_fields):
    out = bytearray()
    for n, kind, v in all_fields:
        out += as_number(n << 3 | kind)
        out += as_number(v) if kind == 0 else (as_number(len(v)) if kind == 2 else b"") + v
    return bytes(out)


def mend(model: bytes) -> tuple[bytes, list[str]]:
    MODEL_GRAPH, GRAPH_NODE, IN, OUT, NAME, OP = 7, 1, 1, 2, 3, 4
    parts = list(fields(model))
    at = next(i for i, p in enumerate(parts) if p[0] == MODEL_GRAPH)
    graph = list(fields(parts[at][2]))
    nodes = {i: list(fields(v)) for i, (n, _, v) in enumerate(graph) if n == GRAPH_NODE}
    get = lambda node, what: [v for n, _, v in node if n == what]
    # the frames, and the same frames with one more at the end
    longer = {get(n, OUT)[0]: get(n, IN)[0] for n in nodes.values() if get(n, OP) == [b"Concat"] and b"downsample" in get(n, NAME)[0] and get(n, NAME)[0].split(b"/")[-1] == b"Concat_1"}
    changed = []
    for i, node in nodes.items():
        if get(node, OP) == [b"Reshape"] and get(node, IN)[0] in longer:
            first = next(j for j, f in enumerate(node) if f[0] == IN)
            node[first] = (IN, 2, longer[node[first][2]])
            graph[i] = (GRAPH_NODE, 2, together(node))
            changed.append(get(node, NAME)[0].decode())
    parts[at] = (MODEL_GRAPH, 2, together(graph))
    return together(parts), changed
