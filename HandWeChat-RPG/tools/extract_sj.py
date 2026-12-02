#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extract structured data from the ShuJian LPC mudlib (GBK encoded)."""
import os, re, json, sys

ROOT = r"D:\Work\CodexProjects\HandWeChat-RPG\jyqxzwzb\shujian"
OUT = r"D:\Work\CodexProjects\HandWeChat-RPG\tools\out"

COLORS = {
    "NOR", "BLK", "RED", "GRN", "YEL", "BLU", "MAG", "CYN", "WHT",
    "HIR", "HIG", "HIY", "HIB", "HIM", "HIC", "HIW", "HIK", "HBRED",
    "HIRED", "HIGREEN", "HIYELLOW", "HIBLUE", "HIMAGENTA", "HICYAN",
    "BOLD", "BLINK", "REV", "U", "UNDERLINE", "DRED", "DGRN", "DYEL",
    "DBLU", "DMAG", "DCYN", "DWHT", "BBLK", "BRED", "BGRN", "BYEL",
    "BBLU", "BMAG", "BCYN", "BWHT", "ESC", "ANSI",
}


def read_gbk(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("gbk", "ignore")
    except Exception:
        return ""


def strip_color(s):
    if not s:
        return ""
    s = re.sub(r'\x1b\[[0-9;]*m', '', s)
    # remove tokens like HIR" -> " (color macro glued to a string literal)
    out = []
    i = 0
    while i < len(s):
        m = re.match(r'[A-Z]{2,9}', s[i:])
        if m and m.group(0) in COLORS:
            nxt = i + len(m.group(0))
            if nxt < len(s) and s[nxt] in '"\n) ,;':
                i = nxt
                continue
        out.append(s[i])
        i += 1
    s = "".join(out)
    return s.strip()


def first_string(args):
    m = re.search(r'"((?:[^"\\]|\\.)*)"', args)
    if not m:
        return ""
    return strip_color(m.group(1).replace('\\n', '\n'))


def parse_set_name(src):
    m = re.search(r'set_name\s*\(\s*(.*?)\)\s*;', src, re.S)
    if not m:
        return ""
    return first_string(m.group(1))


def get_set(src, key, default=None):
    """set("key", value) -> value string"""
    m = re.search(r'set\s*\(\s*"%s"\s*,\s*([^)]*?)\)\s*;' % re.escape(key), src, re.S)
    if not m:
        return default
    return m.group(1).strip()


def get_set_int(src, key, default=None):
    v = get_set(src, key)
    if v is None:
        return default
    m = re.search(r'-?\d+', v)
    return int(m.group(0)) if m else default


def get_heredoc(src):
    m = re.search(r'@([A-Z]+)\s*\n(.*?)\n\s*\1', src, re.S)
    return m.group(2) if m else ""


def get_long(src):
    m = re.search(r'set\s*\(\s*"long"\s*,\s*@([A-Z]+)\s*\n(.*?)\n\s*\1', src, re.S)
    if m:
        return m.group(2)
    v = get_set(src, "long")
    if v:
        return first_string(v)
    return ""


def get_short(src):
    v = get_set(src, "short")
    if not v:
        return ""
    return first_string(v)


def parse_mapping_keys(src, key):
    """parse set("exits", ([ "north" : path, ...])) -> {dir: target}"""
    m = re.search(r'set\s*\(\s*"%s"\s*,\s*\(\[(.*?)\]\)\s*\)' % re.escape(key), src, re.S)
    if not m:
        return {}
    body = m.group(1)
    out = {}
    for k, v in re.findall(r'"([^"]+)"\s*:\s*([^,\n]+)', body):
        out[k] = v.strip().strip('"')
    return out


WEX = {
    "sword": "剑", "blade": "刀", "dagger": "匕首", "fork": "叉", "hammer": "锤",
    "hook": "钩", "staff": "杖", "stick": "棒", "club": "棍", "throwing": "暗器",
    "whip": "鞭", "brush": "笔", "spear": "枪", "axe": "斧", "unarmed": "拳脚",
}


def extract_weapon(path):
    src = read_gbk(path)
    name = parse_set_name(src)
    if not name:
        return None
    wtype = None
    damage = None
    m = re.search(r'init_(\w+)\s*\(\s*(\d+)', src)
    if m:
        wtype = m.group(1)
        damage = int(m.group(2))
    else:
        damage = get_set_int(src, "weapon_prop/damage")
        st = get_set(src, "skill_type")
        if st:
            wtype = st.strip('"')
    if wtype is None:
        for t in WEX:
            if re.search(r'inherit\s+%s\s*;' % t.upper(), src):
                wtype = t
                break
    weight = None
    m = re.search(r'set_weight\s*\(\s*(\d+)', src)
    if m:
        weight = int(m.group(1))
    value = get_set_int(src, "value")
    flag = 0
    if re.search(r'TWO_HANDED', src):
        flag = 1
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name, "type": wtype, "type_cn": WEX.get(wtype, wtype),
        "damage": damage, "weight": weight, "value": value, "two_handed": flag,
        "path": os.path.relpath(path, ROOT).replace("\\", "/"),
        "long": get_long(src).strip(),
    }


AEX = {
    "head": "头部", "neck": "颈部", "cloth": "衣服", "armor": "护甲",
    "surcoat": "外套", "waist": "腰带", "wrists": "护腕", "shield": "盾牌",
    "finger": "戒指", "hands": "手套", "boots": "鞋靴",
}


def extract_armor(path):
    src = read_gbk(path)
    name = parse_set_name(src)
    if not name:
        return None
    atype = None
    m = re.search(r'armor_type"\s*,\s*(?:TYPE_)?([A-Za-z_]+)', src)
    if m:
        atype = m.group(1).lower()
    if not atype:
        for t in AEX:
            if re.search(r'inherit\s+%s\s*;' % t.upper(), src):
                atype = t
                break
    armor = get_set_int(src, "armor_prop/armor")
    weight = None
    m = re.search(r'set_weight\s*\(\s*(\d+)', src)
    if m:
        weight = int(m.group(1))
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name, "type": atype, "type_cn": AEX.get(atype, atype),
        "armor": armor, "weight": weight,
        "value": get_set_int(src, "value"),
        "path": os.path.relpath(path, ROOT).replace("\\", "/"),
    }


def _balanced_arg(src, start):
    """given index of '(' return inner text up to matching ')'"""
    depth = 0
    for i in range(start, len(src)):
        if src[i] == "(":
            depth += 1
        elif src[i] == ")":
            depth -= 1
            if depth == 0:
                return src[start + 1:i]
    return src[start + 1:start + 60]


def extract_medicine(path):
    src = read_gbk(path)
    name = parse_set_name(src)
    if not name:
        return None
    effects = []
    for m in re.finditer(r'receive_(curing|heal|wound)\s*\(', src):
        inner = _balanced_arg(src, m.end() - 1)
        parts = inner.split(",", 1)
        if len(parts) == 2:
            typ = parts[0].strip().strip('"')
            val = parts[1].strip()
            effects.append({"fn": m.group(1), "type": typ, "value": val})
    boosts = []
    for m in re.finditer(r'add\s*\(\s*"(max_neili|max_jingli|max_jing|max_qi|combat_exp|potential)"\s*,\s*(-?\d+)', src):
        boosts.append((m.group(1), int(m.group(2))))
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name,
        "effects": effects,
        "boosts": boosts,
        "value": get_set_int(src, "value"),
        "path": os.path.relpath(path, ROOT).replace("\\", "/"),
        "long": get_long(src).strip(),
    }


def cn_name_from_comment(src):
    head = "\n".join(src.splitlines()[:6])
    for line in head.splitlines():
        if not line.strip().startswith("//"):
            continue
        body = line.strip().lstrip("/").strip()
        cjk = re.findall(r'[一-鿿][一-鿿「」、·（）()]*', body)
        if cjk:
            return max(cjk, key=len)
    return ""


def extract_skill(path):
    src = read_gbk(path)
    sid = os.path.splitext(os.path.basename(path))[0]
    m = re.search(r'string\s+type\s*\(\s*\)\s*\{\s*return\s*"(\w+)"', src)
    stype = m.group(1) if m else "martial"
    enab = []
    m = re.search(r'valid_enable\s*\([^)]*\)\s*\{(.*?)\n\}', src, re.S)
    if m:
        enab = re.findall(r'usage\s*==\s*"(\w+)"', m.group(1))
    subs = []
    d = os.path.join(os.path.dirname(path), sid)
    if os.path.isdir(d):
        subs = sorted(os.path.splitext(f)[0] for f in os.listdir(d) if f.endswith(".c"))
    return {"id": sid, "name": cn_name_from_comment(src), "type": stype,
            "enable": enab, "subs": subs,
            "path": os.path.relpath(path, ROOT).replace("\\", "/")}


def extract_food(path):
    src = read_gbk(path)
    name = parse_set_name(src)
    if not name:
        return None
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name,
        "food_supply": get_set_int(src, "food_supply"),
        "food_remaining": get_set_int(src, "food_remaining"),
        "value": get_set_int(src, "value"),
        "kind": "food",
    }


def extract_book(path):
    src = read_gbk(path)
    name = parse_set_name(src)
    if not name:
        return None
    skill = ""
    m = re.search(r'set\s*\(\s*"skill"\s*,\s*"([\w-]+)"', src)
    if m:
        skill = m.group(1)
    m = re.search(r'set\s*\(\s*"teacher_skill"\s*,\s*"([\w-]+)"', src)
    if m:
        skill = m.group(1)
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name, "skill": skill,
        "value": get_set_int(src, "value"), "kind": "book",
    }


def extract_money(path):
    src = read_gbk(path)
    name = parse_set_name(src)
    if not name:
        return None
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name,
        "base_value": get_set_int(src, "base_value"),
        "kind": "money",
    }


def extract_npc(path):
    src = read_gbk(path)
    if "inherit NPC" not in src and "inherit CHARACTER" not in src:
        return None
    name = parse_set_name(src)
    if not name:
        return None
    fam = ""
    m = re.search(r'create_family\s*\(\s*"([^"]+)"', src)
    if m:
        fam = m.group(1)
    exp = get_set_int(src, "combat_exp")
    skills = {k: int(v) for k, v in re.findall(r'set_skill\s*\(\s*"([\w-]+)"\s*,\s*(\d+)', src)}
    return {
        "id": os.path.splitext(os.path.basename(path))[0],
        "name": name, "family": fam, "exp": exp,
        "max_qi": get_set_int(src, "max_qi"), "max_jing": get_set_int(src, "max_jing"),
        "max_neili": get_set_int(src, "max_neili"),
        "str": get_set_int(src, "str"), "con": get_set_int(src, "con"),
        "int": get_set_int(src, "int"), "dex": get_set_int(src, "dex"),
        "skills": skills,
        "is_master": "inherit F_MASTER" in src,
        "path": os.path.relpath(path, ROOT).replace("\\", "/"),
    }


def extract_room(path):
    src = read_gbk(path)
    if "inherit ROOM" not in src:
        return None
    rel = os.path.relpath(path, ROOT).replace("\\", "/")[:-2]
    roomdir = os.path.dirname(rel)
    exits = {}
    for k, v in parse_mapping_keys(src, "exits").items():
        v = v.strip().strip('"')
        if v.startswith("__DIR__"):
            v = os.path.join(roomdir, v[len("__DIR__"):].strip('"/'))
        v = v.replace("\\", "/").lstrip("./")
        if not v.startswith("d/") and not v.startswith("e/"):
            v = v
        exits[k] = v
    return {
        "id": rel,
        "short": get_short(src),
        "coor": [get_set_int(src, "coor/x"), get_set_int(src, "coor/y"), get_set_int(src, "coor/z")],
        "exits": exits,
        "objects": list(parse_mapping_keys(src, "objects").keys()),
        "long": get_long(src).strip(),
    }


def parse_dict():
    p = os.path.join(ROOT, "data", "e2c_dict.o")
    s = read_gbk(p)
    pairs = dict(re.findall(r'"([\w\-\.]+)":"([^"]*)"', s))
    return pairs


def main():
    os.makedirs(OUT, exist_ok=True)
    data = {}
    data["skill_names"] = parse_dict()

    def collect(subdir, fn):
        res = []
        base = os.path.join(ROOT, subdir)
        for name in sorted(os.listdir(base)):
            p = os.path.join(base, name)
            if os.path.isfile(p) and p.endswith(".c"):
                r = fn(p)
                if r:
                    res.append(r)
        return res

    data["weapons"] = collect("clone/weapon", extract_weapon)
    data["armors"] = collect("clone/armor", extract_armor)
    data["medicines"] = collect("clone/medicine", extract_medicine)
    data["foods"] = collect("clone/food", extract_food)
    data["books"] = collect("clone/book", extract_book)
    data["moneys"] = collect("clone/money", extract_money)
    data["skills"] = collect("kungfu/skill", extract_skill)
    for s in data["skills"]:
        if not s.get("name"):
            s["name"] = data["skill_names"].get(s["id"], s["id"])

    npcs, rooms = [], []
    for dp, dn, fn in os.walk(os.path.join(ROOT, "d")):
        for f in fn:
            if not f.endswith(".c"):
                continue
            p = os.path.join(dp, f)
            r = extract_room(p)
            if r:
                rooms.append(r)
            n = extract_npc(p)
            if n:
                npcs.append(n)
    for dp, dn, fn in os.walk(os.path.join(ROOT, "e")):
        for f in fn:
            if not f.endswith(".c"):
                continue
            x = extract_room(os.path.join(dp, f))
            if x:
                rooms.append(x)
    for dp, dn, fn in os.walk(os.path.join(ROOT, "clone", "npc")):
        for f in fn:
            if not f.endswith(".c"):
                continue
            n = extract_npc(os.path.join(dp, f))
            if n:
                npcs.append(n)
    for dp, dn, fn in os.walk(os.path.join(ROOT, "kungfu", "class")):
        for f in fn:
            if not f.endswith(".c"):
                continue
            n = extract_npc(os.path.join(dp, f))
            if n:
                npcs.append(n)

    data["npcs"] = npcs
    data["rooms"] = rooms
    for n in npcs:
        p = n["path"]
        parts = p.split("/")
        if parts[0] == "d" and len(parts) > 2:
            n["area"] = "d/" + parts[1]
            n["subarea"] = "/".join(parts[1:-1])
        elif parts[0] == "clone" and parts[1] == "npc":
            n["area"] = "clone/npc/" + (parts[2] if parts[2] != parts[-1] else "?")
            n["subarea"] = "/".join(parts[2:-1])
        elif parts[0] == "kungfu" and parts[1] == "class":
            n["area"] = "kungfu/class/" + (parts[2] if parts[2] != parts[-1] else "?")
            n["subarea"] = "/".join(parts[2:-1])
        else:
            n["area"] = "/".join(parts[:-1])
            n["subarea"] = "/".join(parts[:-1])
    for r in rooms:
        parts = r["id"].split("/")
        if parts[0] == "d" and len(parts) > 2:
            r["area"] = "d/" + parts[1]
            r["subarea"] = "/".join(parts[1:-1])
        elif parts[0] == "e":
            r["area"] = "e/" + parts[1]
            r["subarea"] = "/".join(parts[:-1])
        else:
            r["area"] = r["id"]
            r["subarea"] = r["id"]

    with open(os.path.join(OUT, "sj_data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)

    print("weapons", len(data["weapons"]))
    print("armors", len(data["armors"]))
    print("medicines", len(data["medicines"]))
    print("skills", len(data["skills"]))
    print("npcs", len(npcs))
    print("rooms", len(rooms))
    print("dict", len(data["skill_names"]))


if __name__ == "__main__":
    main()
