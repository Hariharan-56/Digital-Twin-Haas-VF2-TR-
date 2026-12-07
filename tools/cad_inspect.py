#!/usr/bin/env python3
"""cad_inspect.py - read a STEP assembly (e.g. the Haas VF-2TR model) and
report CAD ground truth, so nobody has to guess pivots, axes or sizes.

Usage:
  python cad_inspect.py MODEL.STEP tree
  python cad_inspect.py MODEL.STEP bbox "<part name substring>"
  python cad_inspect.py MODEL.STEP axes "<part name substring>" [--top 12]

Notes:
- Values are in the file's own units. The Haas VF-2TR file is in INCHES,
  so cm = inches * 2.54 (both are printed).
- CAD frame of that file: Y is up. Coordinates are machine-assembly coordinates.
- 'axes' lists the biggest cylindrical surfaces of a part: radius, axis
  direction, and a point on the axis line. Bearings, bores and platters show
  up as groups that share one axis line, which is how rotation axes were found.
- Only needs numpy. The big STEP file takes about a minute to load.
"""
import re
import sys
import numpy as np

UNIT_TO_CM = 2.54


def ids(s):
    return [int(x) for x in re.findall(r"#(\d+)", s)]


def nums(s):
    return [float(x) for x in re.findall(r"-?\d+\.?\d*(?:[Ee][+-]?\d+)?", s)]


def load(path):
    ents, buf, in_data = {}, "", False
    with open(path, errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not in_data:
                if line.startswith("DATA"):
                    in_data = True
                continue
            buf += line
            if buf.endswith(";"):
                m = re.match(r"#(\d+)\s*=\s*(.*);$", buf)
                if m:
                    ents[int(m.group(1))] = m.group(2).strip()
                buf = ""
    return ents


class Step:
    def __init__(self, path):
        e = self.ents = load(path)
        self.prod = {k: re.match(r"PRODUCT \( '([^']*)'", v).group(1)
                     for k, v in e.items() if v.startswith("PRODUCT (")}
        self.pdf = {k: ids(v)[-1] for k, v in e.items()
                    if v.startswith("PRODUCT_DEFINITION_FORMATION")}
        self.pd = {k: ids(v)[0] for k, v in e.items()
                   if v.startswith("PRODUCT_DEFINITION (")}
        self.nauo = {k: tuple(ids(v)[:2]) for k, v in e.items()
                     if v.startswith("NEXT_ASSEMBLY_USAGE_OCCURRENCE")}
        self.pds_of = {}
        for k, v in e.items():
            if v.startswith("PRODUCT_DEFINITION_SHAPE"):
                i = ids(v)
                if i:
                    self.pds_of[i[-1]] = k
        self.sdr = {}
        for k, v in e.items():
            if v.startswith("SHAPE_DEFINITION_REPRESENTATION"):
                a, b = ids(v)
                self.sdr[a] = b
        self.cdsr = {}
        for k, v in e.items():
            if v.startswith("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION"):
                rr, p = ids(v)
                self.cdsr[p] = rr
        self.rel = {}
        for k, v in e.items():
            if v.startswith("SHAPE_REPRESENTATION_RELATIONSHIP"):
                a, b = ids(v)[:2]
                self.rel.setdefault(a, []).append(b)
                self.rel.setdefault(b, []).append(a)
        self.children = {}
        for n, (a, b) in self.nauo.items():
            self.children.setdefault(a, []).append((n, b))
        related = {b for (_, b) in self.nauo.values()}
        tops = [p for p in self.pd if p not in related and p in self.pds_of]
        # top = product definition with children that is nobody's child
        tops = [p for p in tops if p in self.children]
        self.top = tops[0]

    def name(self, pd):
        return self.prod.get(self.pdf.get(self.pd.get(pd)), "?")

    def place(self, pid):
        e = self.ents
        i = ids(e[pid])
        pt = lambda x: np.array(nums(e[x].split("(", 2)[2]))
        o, z = pt(i[0]), pt(i[1])
        z = z / np.linalg.norm(z)
        if len(i) > 2:
            x = pt(i[2])
        else:
            x = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 1.0, 0])
        x = x - z * np.dot(x, z)
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        F = np.eye(4)
        F[:3, 0], F[:3, 1], F[:3, 2], F[:3, 3] = x, y, z, o
        return F

    def trans(self, nid):
        rel, child = self.nauo[nid]
        rr = self.cdsr[self.pds_of[nid]]
        ii = ids(self.ents[rr])
        repA, repB, idt = ii[0], ii[1], ii[2]
        p1, p2 = ids(self.ents[idt])[:2]
        crep = self.sdr[self.pds_of[child]]
        prep = self.sdr[self.pds_of[rel]]
        if repA == crep and repB == prep:
            pc, pp = p1, p2
        else:
            pc, pp = p2, p1
        return self.place(pp) @ np.linalg.inv(self.place(pc))

    def walk(self, pd=None, T=None, path=None):
        """Yield (pd, world transform, path) for every node in the tree."""
        pd = self.top if pd is None else pd
        T = np.eye(4) if T is None else T
        path = [self.name(pd)] if path is None else path
        yield pd, T, path
        for n, c in self.children.get(pd, []):
            yield from self.walk(c, T @ self.trans(n), path + [self.name(c)])

    def breps(self, pd):
        rep = self.sdr.get(self.pds_of.get(pd))
        return [r for r in self.rel.get(rep, [])
                if self.ents.get(r, "").startswith("ADVANCED_BREP_SHAPE_REPRESENTATION")]

    def solid_items(self, brep):
        return [i for i in ids(self.ents[brep]) if self.ents.get(i, "").startswith(
            ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS"))]

    def reach(self, brep, want):
        """Traverse a brep and return ids of entities whose type starts with `want`."""
        stop = ("CARTESIAN_POINT", "DIRECTION", "PLANE", "CYLINDRICAL_SURFACE", "CONICAL",
                "TOROIDAL", "B_SPLINE", "SURFACE_OF", "SPHERICAL", "LINE", "CIRCLE", "ELLIPSE")
        out, seen, stack = [], set(), self.solid_items(brep)
        while stack:
            n = stack.pop()
            if n in seen or n not in self.ents:
                continue
            seen.add(n)
            v = self.ents[n]
            if v.startswith(want):
                out.append(n)
            if v.startswith(stop) and not v.startswith(want):
                continue
            if v.startswith(want) and want in ("CYLINDRICAL_SURFACE", "VERTEX_POINT"):
                continue
            stack.extend(ids(v))
        return out


def match(st, query):
    q = query.lower()
    return [(pd, T, p) for pd, T, p in st.walk() if q in p[-1].lower()]


def subtree_geometry(st, pd, T):
    """All (pd, T) in the subtree of pd that carry their own solid geometry."""
    res = []
    if st.breps(pd):
        res.append((pd, T))
    for n, c in st.children.get(pd, []):
        res.extend(subtree_geometry(st, c, T @ st.trans(n)))
    return res


def cmd_tree(st):
    for pd, T, p in st.walk():
        o = T[:3, 3]
        print("  " * (len(p) - 1) + p[-1] + "   origin(in)=(%.3f, %.3f, %.3f)" % tuple(o))


def cmd_bbox(st, query):
    for pd, T, p in match(st, query):
        pts = []
        for gpd, GT in subtree_geometry(st, pd, T):
            for b in st.breps(gpd):
                for v in st.reach(b, "VERTEX_POINT"):
                    pt = ids(st.ents[v])[0]
                    pts.append((GT[:3, :3] @ np.array(nums(st.ents[pt].split("(", 2)[2])) + GT[:3, 3]))
        if not pts:
            continue
        P = np.array(pts)
        lo, hi = P.min(0), P.max(0)
        print("/".join(p))
        print("  size (in): %s   size (cm): %s" % (np.round(hi - lo, 2), np.round((hi - lo) * UNIT_TO_CM, 1)))
        print("  min (in): %s   max (in): %s" % (np.round(lo, 3), np.round(hi, 3)))
        print("  center (in): %s   center (cm): %s" % (np.round((lo + hi) / 2, 3), np.round((lo + hi) / 2 * UNIT_TO_CM, 2)))


def cmd_axes(st, query, top):
    for pd, T, p in match(st, query):
        for gpd, GT in subtree_geometry(st, pd, T):
            groups = {}
            for b in st.breps(gpd):
                for c in st.reach(b, "CYLINDRICAL_SURFACE"):
                    v = st.ents[c]
                    pid = ids(v)[0]
                    r = float(v.rsplit(",", 1)[1].strip(" )"))
                    F = GT @ st.place(pid)
                    o, d = F[:3, 3], F[:3, 2]
                    if d[np.argmax(abs(d))] < 0:
                        d = -d
                    q = o - np.dot(o, d) * d
                    key = (round(r, 3), tuple(float(x) for x in np.round(d, 3) + 0.0),
                           tuple(float(x) for x in np.round(q, 2) + 0.0))
                    groups[key] = groups.get(key, 0) + 1
            print("== %s  (part: %s)" % ("/".join(p), st.name(gpd)))
            for (r, d, q), n in sorted(groups.items(), key=lambda kv: -kv[0][0])[:top]:
                print("  r=%.3f in (%.2f cm)  axis=%s  point on axis (in)=%s  faces=%d" % (r, r * UNIT_TO_CM, d, q, n))


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print(__doc__)
        return
    st = Step(a[0])
    cmd = a[1]
    top = int(a[a.index("--top") + 1]) if "--top" in a else 12
    if cmd == "tree":
        cmd_tree(st)
    elif cmd == "bbox":
        cmd_bbox(st, a[2])
    elif cmd == "axes":
        cmd_axes(st, a[2], top)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
