import re

print("Loading STEP entities...")
ents = {}
with open(r'Reference/CAD/VF-2TR_STEP__1_2023.STEP', 'r', errors='ignore') as fh:
    buf = ""
    in_data = False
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

points = {}
for eid, val in ents.items():
    if val.startswith("CARTESIAN_POINT"):
        m = re.findall(r"-?\d+\.?\d*(?:[Ee][+-]?\d+)?", val)
        if len(m) >= 3:
            points[eid] = (float(m[-3]), float(m[-2]), float(m[-1]))

colors = {}
for eid, val in ents.items():
    if val.startswith("COLOUR_RGB"):
        m = re.findall(r"-?\d+\.?\d*(?:[Ee][+-]?\d+)?", val)
        if len(m) >= 3:
            colors[eid] = (round(float(m[-3]), 3), round(float(m[-2]), 3), round(float(m[-1]), 3))

styled = {}
for eid, val in ents.items():
    if val.startswith("STYLED_ITEM"):
        ids = [int(x) for x in re.findall(r"#(\d+)", val)]
        if len(ids) >= 2:
            style_id, target_id = ids[0], ids[1]
            curr = [style_id]
            visited = set()
            found_color = None
            while curr and not found_color:
                next_ids = []
                for cid in curr:
                    if cid in colors:
                        found_color = colors[cid]
                        break
                    if cid in ents and cid not in visited:
                        visited.add(cid)
                        next_ids.extend([int(x) for x in re.findall(r"#(\d+)", ents[cid])])
                curr = next_ids
            if found_color:
                styled[target_id] = found_color

def analyze_part_bounds(sr_id, name):
    print(f"\n==========================================")
    print(f"PART: {name} (SR #{sr_id})")
    print(f"==========================================")
    related_reps = [sr_id]
    for eid, val in ents.items():
        if val.startswith("SHAPE_REPRESENTATION_RELATIONSHIP") and f"#{sr_id}" in val:
            ids = [int(x) for x in re.findall(r"#(\d+)", val)]
            related_reps.extend(ids)
    
    color_pts = {}
    for rep in set(related_reps):
        if rep in ents:
            rep_ids = [int(x) for x in re.findall(r"#(\d+)", ents[rep])]
            for i in rep_ids:
                if i in ents:
                    shell_ids = [int(x) for x in re.findall(r"#(\d+)", ents[i])]
                    for s in shell_ids:
                        if s in ents and "CLOSED_SHELL" in ents[s]:
                            face_ids = [int(x) for x in re.findall(r"#(\d+)", ents[s])]
                            for f in face_ids:
                                f_col = styled.get(f, None)
                                if f in ents:
                                    f_pt_ids = [int(x) for x in re.findall(r"#(\d+)", ents[f])]
                                    pts_in_f = []
                                    for pid in f_pt_ids:
                                        if pid in points:
                                            pts_in_f.append(points[pid])
                                        elif pid in ents:
                                            sub_pids = [int(x) for x in re.findall(r"#(\d+)", ents[pid])]
                                            for spid in sub_pids:
                                                if spid in points:
                                                    pts_in_f.append(points[spid])
                                                elif spid in ents:
                                                    for sspid in [int(x) for x in re.findall(r"#(\d+)", ents[spid])]:
                                                        if sspid in points:
                                                            pts_in_f.append(points[sspid])
                                    if pts_in_f:
                                        color_pts.setdefault(f_col, []).extend(pts_in_f)

    for col, pts in sorted(color_pts.items(), key=lambda x: str(x[0])):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        zs = [p[2] for p in pts]
        print(f"Color: {col} ({len(pts)} points)")
        print(f"  CAD Y (Height): min={min(ys):.1f} in ({min(ys)*2.54:.1f} cm), max={max(ys):.1f} in ({max(ys)*2.54:.1f} cm)")
        print(f"  CAD X (Width):  min={min(xs):.1f} in ({min(xs)*2.54:.1f} cm), max={max(xs):.1f} in ({max(xs)*2.54:.1f} cm)")
        print(f"  CAD Z (Depth):  min={min(zs):.1f} in ({min(zs)*2.54:.1f} cm), max={max(zs):.1f} in ({max(zs)*2.54:.1f} cm)")

analyze_part_bounds(780183, "PENDANT BODY (#780183)")
analyze_part_bounds(81410, "PENDANT STORAGE (#81410)")
