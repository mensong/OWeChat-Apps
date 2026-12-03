import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw

from city_render import draw_buildings

# -----------------------------------------------------------------------------
# Config
# -----------------------------------------------------------------------------
BASE = Path(__file__).resolve().parent
SEED = 20261202
random.seed(SEED)

N = 50             # grid size: 50 x 50 cells
TILE = 24          # pixels per cell
SIZE = N * TILE    # 1200 x 1200 output

# -----------------------------------------------------------------------------
# Palette (soft Q-version / pastel)
# -----------------------------------------------------------------------------
GRASS_COLORS = [(162, 209, 156), (168, 214, 162), (156, 204, 150), (174, 216, 168)]
ROAD_COL = (233, 225, 211)
WATER_COL = (163, 210, 233)
WATER_DK = (136, 190, 219)
PLAZA_COL = (241, 228, 199)

HOUSE_COLORS = [
    ((245, 184, 197), (199, 126, 145)),  # pink
    ((248, 215, 151), (204, 167, 98)),   # yellow
    ((170, 201, 241), (121, 157, 206)),  # blue
    ((170, 231, 208), (113, 184, 159)),  # mint
    ((199, 181, 231), (151, 131, 191)),  # lavender
    ((251, 199, 152), (215, 153, 105)),  # orange
]
TREE_GREENS = [(111, 191, 112), (92, 172, 98), (131, 201, 121)]
TRUNK = (151, 112, 82)

# Name pools for buildings and districts
NAME_PREFIXES = [
    "帝国", "华尔街", "洛克菲勒", "麦迪逊", "第五大道", "时代", "环球", "联合",
    "大通", "花旗", "摩根", "高盛", "美林", "通用", "福特", "克莱斯勒",
    "波音", "微软", "苹果", "谷歌", "亚马逊", "特斯拉", "英特尔", "甲骨文",
    "可口可乐", "百事", "耐克", "星巴克", "麦当劳", "埃克森", "雪佛龙", "杜邦",
    "强生", "辉瑞", "沃尔玛", "好市多", "联邦快递", "希尔顿", "万豪", "凯悦",
    "迪士尼", "华纳", "派拉蒙", "好莱坞", "百老汇", "拉斯维加斯", "曼哈顿", "布鲁克林",
    "比弗利", "棕榈泉", "迈阿密", "西雅图", "芝加哥", "底特律", "休斯顿", "达拉斯",
    "亚特兰大", "波士顿", "费城", "旧金山", "洛杉矶", "纽约", "加州", "硅谷",
    "斯坦福", "哈佛", "林肯", "罗斯福", "华盛顿", "富兰克林", "爱迪生", "贝尔",
    "莱特", "洛克希德", "雷神", "西屋", "通用电气", "雅虎", "戴尔", "惠普",
]
NAME_SUFFIX_RES = ["公馆", "庄园", "别墅", "公寓", "花园", "山庄", "府邸", "社区"]
NAME_SUFFIX_COM = ["大厦", "中心", "广场", "大楼", "塔楼", "商务楼", "国际大厦", "总部"]

DISTRICT_PREFIXES = [
    "翠竹", "海棠", "桃花", "明月", "青禾", "云溪", "星河", "锦绣", "春江", "紫藤",
    "白鹭", "南风", "银杏", "梧桐", "初夏", "清和", "望山", "听雨", "观澜", "拾光",
    "橙花", "薄荷", "琥珀", "珊瑚", "晴川", "鹿鸣", "青柠", "柚子", "山茶", "向阳",
    "海棠湾", "青枫", "碧桂", "锦官", "翡翠", "云栖", "芳草", "栖霞",
]
DISTRICT_SUFFIX = {
    "park": ["公园", "绿地", "植物园"],
    "plaza": ["广场", "步行街", "市民广场"],
    "commercial": ["商圈", "商务区", "中央区"],
    "residential": ["小区", "社区", "家园", "花园"],
}

# -----------------------------------------------------------------------------
# Terrain grid
# -----------------------------------------------------------------------------
grid = [["grass" for _ in range(N)] for _ in range(N)]

# Roads (rough grid, slightly irregular)
vroads = []
c = random.randint(5, 8)
while c < N - 4:
    w = random.choice([2, 2])
    vroads.append((c, w))
    for r in range(N):
        for k in range(w):
            if c + k < N:
                grid[r][c + k] = "road"
    c += w + random.randint(7, 11)

hroads = []
r = random.randint(5, 8)
while r < N - 4:
    w = random.choice([2, 2])
    hroads.append((r, w))
    for cc in range(N):
        for k in range(w):
            if r + k < N:
                grid[r + k][cc] = "road"
    r += w + random.randint(7, 11)

# Meandering river, top to bottom
river_col = N // 3
for rr in range(N):
    river_col += random.choice([-1, 0, 0, 1])
    river_col = max(7, min(N - 9, river_col))
    wdt = random.choice([2, 3, 3, 4])
    for k in range(wdt):
        if river_col + k < N:
            grid[rr][river_col + k] = "water"

# Bridges wherever a horizontal road crosses the river
for hr, hw in hroads:
    for rr in range(hr, min(hr + hw, N)):
        for cc in range(N):
            if grid[rr][cc] == "water":
                grid[rr][cc] = "road"


def blocks_from(intervals):
    out, prev = [], 0
    for start, width in sorted(intervals):
        if start - prev >= 5:
            out.append((prev, start))
        prev = start + width
    if N - prev >= 5:
        out.append((prev, N))
    return out


vblocks = blocks_from(vroads)
hblocks = blocks_from(hroads)


def adjacent_road_widths(intervals, start, end):
    """Widths of the roads immediately before/after a block."""
    before = after = 0
    for rs, rw in intervals:
        if rs + rw == start:
            before = rw
        if rs == end:
            after = rw
    return before, after

# -----------------------------------------------------------------------------
# Districts, buildings and scenery data
# -----------------------------------------------------------------------------
districts = []
buildings = []
trees = []
fountains = []
used_names = set()
used_district_names = set()
occupied = set()  # cells taken by buildings/trees, so footprints never overlap


def pick_name(pool, suffixes, used):
    for _ in range(500):
        name = random.choice(pool) + random.choice(suffixes)
        if name not in used:
            used.add(name)
            return name
    name = f" unnamed{len(used) + 1}"
    used.add(name)
    return name


def make_name(kind):
    # a little nod to the classic American business style
    if kind == "commercial" and "帝国大厦" not in used_names:
        used_names.add("帝国大厦")
        return "帝国大厦"
    suffixes = NAME_SUFFIX_COM if kind == "commercial" else NAME_SUFFIX_RES
    return pick_name(NAME_PREFIXES, suffixes, used_names)


def make_district_name(kind):
    return pick_name(DISTRICT_PREFIXES, DISTRICT_SUFFIX[kind], used_district_names)


BUILDING_GAP = 1  # empty cells between buildings so 13px labels don't collide


def is_free(x, y, w, h):
    if x < 0 or y < 0 or x + w > N or y + h > N:
        return False
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            if grid[yy][xx] != "grass":
                return False
    # keep a buffer around the footprint so labels of neighbouring buildings
    # (and trees) do not run into each other
    for yy in range(y - BUILDING_GAP, y + h + BUILDING_GAP):
        for xx in range(x - BUILDING_GAP, x + w + BUILDING_GAP):
            if (xx, yy) in occupied:
                return False
    return True


def claim(x, y, w, h):
    for yy in range(y - BUILDING_GAP, y + h + BUILDING_GAP):
        for xx in range(x - BUILDING_GAP, x + w + BUILDING_GAP):
            if 0 <= xx < N and 0 <= yy < N:
                occupied.add((xx, yy))


district_no = 0
building_no = 0

# Fill each block with a cute district and its buildings
for r0, r1 in hblocks:
    for c0, c1 in vblocks:
        bh, bw = r1 - r0, c1 - c0
        if bh < 5 or bw < 5:
            continue

        cx, cy = (r0 + r1) / 2.0, (c0 + c1) / 2.0
        dist = math.hypot(cx - N / 2, cy - N / 2) / (N / 2)
        roll = random.random()

        if roll < 0.20 and bw >= 7 and bh >= 7:
            kind = "park"
        elif dist < 0.45 and roll < 0.62:
            kind = "commercial"
        elif roll < 0.30:
            kind = "plaza"
        else:
            kind = "residential"

        district_no += 1
        # include the roads bordering this block in the crop
        left_road, right_road = adjacent_road_widths(vroads, c0, c1)
        top_road, bottom_road = adjacent_road_widths(hroads, r0, r1)
        district = {
            "id": f"D{district_no:02d}",
            "name": make_district_name(kind),
            "type": kind,
            "x0": c0, "y0": r0, "x1": c1, "y1": r1,
            "crop_x0": max(0, c0 - left_road),
            "crop_y0": max(0, r0 - top_road),
            "crop_x1": min(N, c1 + right_road),
            "crop_y1": min(N, r1 + bottom_road),
            "buildings": [],
        }
        districts.append(district)

        if kind == "park":
            for _ in range(max(3, bw * bh // 16)):
                x = random.randint(c0, c1 - 1)
                y = random.randint(r0, r1 - 1)
                if grid[y][x] == "grass" and (x, y) not in occupied:
                    trees.append((x, y))
                    occupied.add((x, y))
            if bw >= 7 and bh >= 7 and random.random() < 0.5:
                pw, ph = random.randint(2, 3), random.randint(2, 3)
                px = random.randint(c0, c1 - pw)
                py = random.randint(r0, r1 - ph)
                if all(grid[y][x] == "grass" for y in range(py, py + ph) for x in range(px, px + pw)):
                    for y in range(py, py + ph):
                        for x in range(px, px + pw):
                            grid[y][x] = "water"

        elif kind == "plaza":
            for y in range(r0, r1):
                for x in range(c0, c1):
                    if grid[y][x] == "grass":
                        grid[y][x] = "plaza"
            if bw >= 6 and bh >= 6 and random.random() < 0.7:
                fx = random.randint(c0 + 1, c1 - 2)
                fy = random.randint(r0 + 1, r1 - 2)
                fountains.append((fx, fy))

        else:
            remaining = random.randint(1, 3) if kind == "commercial" else random.randint(3, 6)
            tries = 0
            while remaining > 0 and tries < remaining * 12:
                tries += 1
                if kind == "commercial":
                    w = random.randint(3, min(5, bw - 2))
                    h = random.randint(3, min(5, bh - 2))
                else:
                    w = random.randint(2, min(3, bw - 2))
                    h = random.randint(2, min(3, bh - 2))
                x = random.randint(c0, c1 - w)
                y = random.randint(r0, r1 - h)
                if is_free(x, y, w, h):
                    claim(x, y, w, h)
                    building_no += 1
                    body, roof = random.choice(HOUSE_COLORS)
                    record = {
                        "id": f"B{building_no:03d}",
                        "name": make_name(kind),
                        "type": kind,
                        "x": x, "y": y, "w": w, "h": h,
                        "district_id": district["id"],
                        "district_name": district["name"],
                        "body_color": "#%02X%02X%02X" % body,
                        "roof_color": "#%02X%02X%02X" % roof,
                    }
                    buildings.append(record)
                    district["buildings"].append(record["name"])
                    remaining -= 1

# -----------------------------------------------------------------------------
# Ground-only rendering (terrain, scenery, grid, frame — no buildings)
# -----------------------------------------------------------------------------
ground = Image.new("RGB", (SIZE, SIZE), GRASS_COLORS[0])
gd = ImageDraw.Draw(ground)

for r in range(N):
    for cI in range(N):
        t = grid[r][cI]
        if t == "grass":
            col = GRASS_COLORS[(r // 6 * 7 + cI // 6 * 13) % len(GRASS_COLORS)]
        elif t == "road":
            col = ROAD_COL
        elif t == "water":
            col = WATER_COL
        else:
            col = PLAZA_COL
        gd.rectangle(
            [cI * TILE, r * TILE, cI * TILE + TILE - 1, r * TILE + TILE - 1],
            fill=col,
        )

for r in range(N):
    for cI in range(N):
        t = grid[r][cI]
        px, py = cI * TILE, r * TILE
        if t == "road":
            vert = (cI > 0 and grid[r][cI - 1] == "road") or (cI < N - 1 and grid[r][cI + 1] == "road")
            horiz = (r > 0 and grid[r - 1][cI] == "road") or (r < N - 1 and grid[r + 1][cI] == "road")
            if vert and not horiz and r % 2 == 0:
                gd.line([px + TILE // 2, py + 2, px + TILE // 2, py + TILE - 2], fill=(250, 248, 242), width=1)
            if horiz and not vert and cI % 2 == 0:
                gd.line([px + 2, py + TILE // 2, px + TILE - 2, py + TILE // 2], fill=(250, 248, 242), width=1)
        elif t == "water":
            if (r + cI) % 3 == 0:
                gd.arc([px + 3, py + 4, px + TILE - 3, py + TILE - 1], start=200, end=340, fill=WATER_DK, width=1)

for x, y in trees:
    cx, cy = x * TILE + TILE // 2, y * TILE + TILE // 2
    tr = TILE // 3
    green = TREE_GREENS[(x * 3 + y * 7) % len(TREE_GREENS)]
    dark = tuple(max(0, v - 35) for v in green)
    light = tuple(min(255, v + 25) for v in green)
    gd.ellipse([cx - 3, cy + 1, cx + 3, cy + tr], fill=TRUNK)
    gd.ellipse([cx - tr, cy - tr, cx + tr, cy + tr], fill=green, outline=dark, width=1)
    gd.ellipse([cx - tr + 2, cy - tr + 2, cx - 2, cy - 2], fill=light)

for x, y in fountains:
    cx, cy = x * TILE + TILE // 2, y * TILE + TILE // 2
    fr = TILE // 3
    gd.ellipse([cx - fr, cy - fr, cx + fr, cy + fr], fill=(225, 213, 190), outline=(205, 190, 165), width=1)
    gd.ellipse([cx - fr + 2, cy - fr + 2, cx + fr - 2, cy + fr - 2], fill=WATER_COL)
    gd.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=(255, 255, 255))

grid_layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
gl = ImageDraw.Draw(grid_layer)
for i in range(0, N + 1):
    p = i * TILE
    gl.line([p, 0, p, SIZE], fill=(70, 70, 70, 16), width=1)
    gl.line([0, p, SIZE, p], fill=(70, 70, 70, 16), width=1)
ground = Image.alpha_composite(ground.convert("RGBA"), grid_layer).convert("RGB")
gd = ImageDraw.Draw(ground)
gd.rectangle([0, 0, SIZE - 1, SIZE - 1], outline=(255, 255, 255), width=8)
gd.rectangle([6, 6, SIZE - 7, SIZE - 7], outline=(120, 160, 120), width=3)

ground_path = BASE / "city_ground.png"
ground.save(ground_path, "PNG")

# Full map = ground + buildings (shared renderer, same look as district crops)
full = ground.copy()
draw_buildings(full, buildings, 0, 0, TILE)
full_path = BASE / "city_map_50x50.png"
full.save(full_path, "PNG")

# -----------------------------------------------------------------------------
# Data export
# -----------------------------------------------------------------------------
with open(BASE / "city_buildings.json", "w", encoding="utf-8") as f:
    json.dump(buildings, f, ensure_ascii=False, indent=2)

with open(BASE / "city_districts.json", "w", encoding="utf-8") as f:
    json.dump(districts, f, ensure_ascii=False, indent=2)

print("saved:", ground_path)
print("saved:", full_path)
print("saved:", BASE / "city_buildings.json")
print("saved:", BASE / "city_districts.json")
print("districts:", len(districts), "buildings:", len(buildings),
      "trees:", len(trees), "fountains:", len(fountains))
