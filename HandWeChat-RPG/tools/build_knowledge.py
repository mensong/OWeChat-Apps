#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build 知识.md from extracted ShuJian data."""
import os, re, json
from collections import Counter, defaultdict

ROOT = r"D:\Work\CodexProjects\HandWeChat-RPG\jyqxzwzb\shujian"
OUT = r"D:\Work\CodexProjects\HandWeChat-RPG\tools\out"
DOC = r"D:\Work\CodexProjects\HandWeChat-RPG\知识.md"

D = json.load(open(os.path.join(OUT, "sj_data.json"), encoding="utf-8"))

MANUAL_SKILL_NAME = {"tianlong-shengong": "天龙神功"}

CAT_ORDER = ["基本武功", "内功心法", "拳脚指爪", "兵刃武学", "轻功身法", "招架格挡", "阵法", "知识技艺", "其它"]

WEAPON_CN = {
    "sword": "剑", "blade": "刀", "dagger": "匕首", "fork": "叉", "hammer": "锤",
    "hook": "钩", "staff": "杖", "stick": "棒", "club": "棍", "throwing": "暗器",
    "whip": "鞭", "brush": "笔", "spear": "枪", "axe": "斧", "unarmed": "拳脚",
}

BASIC_SKILLS = {
    "force", "parry", "dodge", "unarmed", "claw", "cuff", "finger", "strike",
    "hand", "leg", "sword", "blade", "dagger", "brush", "spear", "hook",
    "stick", "staff", "club", "throwing", "whip", "axe", "hammer", "literate",
}


def md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) if c is not None else "" for c in r) + " |")
    return "\n".join(out)


def cat_of(skill):
    if skill["id"] in BASIC_SKILLS:
        return "基本武功"
    en = skill.get("enable") or []
    if skill["type"] == "array":
        return "阵法"
    if skill["type"] == "knowledge":
        return "知识技艺"
    if "force" in en:
        return "内功心法"
    for x in en:
        if x in ("unarmed", "strike", "cuff", "claw", "finger", "hand", "leg"):
            return "拳脚指爪"
    for x in en:
        if x in ("sword", "blade", "dagger", "brush", "spear", "hook",
                 "stick", "staff", "club", "throwing", "whip", "axe", "hammer", "fork"):
            return "兵刃武学"
    if "dodge" in en:
        return "轻功身法"
    if "parry" in en:
        return "招架格挡"
    return "其它"


def parse_levels():
    src = open(os.path.join(ROOT, "include", "level.h"), "rb").read().decode("gbk", "ignore")
    m = re.search(r'#define\s+LEVEL(.*?)#endif', src, re.S)
    body = m.group(1) if m else src
    return re.findall(r'"([^"]*)"', body)


def parse_task_stuffs():
    src = open(os.path.join(ROOT, "adm", "etc", "task_stuffs"), "rb").read().decode("gbk", "ignore")
    lines = [ln.strip() for ln in src.splitlines() if ln.strip()]
    items = []
    for i in range(0, len(lines) - 2, 3):
        name, tid, reward = lines[i], lines[i + 1], lines[i + 2]
        name = re.sub(r'\x1b\[[0-9;]*m', '', name)
        if not reward.lstrip("-").isdigit():
            break
        items.append((name, tid, int(reward)))
    return items


def sect_summary():
    groups = defaultdict(list)
    for n in D["npcs"]:
        if n["path"].startswith("kungfu/class/"):
            parts = n["path"].split("/")
            if len(parts) > 3:
                groups[parts[2]].append(n)
    out = []
    for d, lst in sorted(groups.items()):
        masters = [x for x in lst if x.get("is_master")]
        pool = masters or lst
        top = max(pool, key=lambda x: x["exp"] or 0)
        fam = Counter(x["family"] for x in lst if x["family"]).most_common(1)
        fam = fam[0][0] if fam else ""
        skills = set()
        for x in lst:
            for s in x["skills"]:
                if s not in BASIC_SKILLS:
                    skills.add(s)
        out.append({"dir": d, "family": fam, "count": len(lst), "master": top,
                    "skills": sorted(skills)})
    return out


def build():
    skills = D["skills"]
    for s in skills:
        if not s["name"] or s["name"] == s["id"]:
            s["name"] = MANUAL_SKILL_NAME.get(s["id"], s["id"])
        s["cat"] = cat_of(s)
    by_cat = defaultdict(list)
    for s in skills:
        by_cat[s["cat"]].append(s)

    weapons = sorted([w for w in D["weapons"]], key=lambda x: (-(x["damage"] or 0), x["name"]))
    armors = sorted([a for a in D["armors"]], key=lambda x: (-(x["armor"] or 0), x["name"]))
    meds = sorted(D["medicines"], key=lambda x: x["name"])
    rooms = D["rooms"]
    npcs = D["npcs"]

    levels = parse_levels()
    tasks = parse_task_stuffs()
    sects = sect_summary()

    L = []
    A = L.append

    # ---------------------------------------------------------------- header
    A("# 《书剑》MUD 数据与规则知识库\n")
    A("> 本文档由 `jyqxzwzb/shujian` 下的 LPC 源码自动提取整理，用于复刻/改编文字武侠游戏。\n"
      "> 源码为 MudOS 0.9.20（v22pre11）驱动、GBK 编码、LF 换行。文中数值全部来自源码常量与公式。\n"
      "> 配套文件：`tools/out/sj_data.json`（同内容的机器可读版），`tools/extract_sj.py` + `tools/build_knowledge.py`（生成脚本）。\n")
    A("**目录**\n")
    A("- 0 数据总览　1 角色与成长　2 战斗系统　3 武学体系　4 门派　5 地图（含九关）\n"
      "- 6 NPC　7 物品（武器/防具/药/食物/书/货币）　8 任务与活动　9 复刻建议\n"
      "- 附录 A 房间清单　附录 B NPC 清单　附录 C 数据来源\n")

    A("## 0. 数据总览\n")
    fams = sorted({n["family"] for n in npcs if n["family"] and n["family"] not in ("武林", "监狱")})
    A(md_table(["类别", "数量", "来源目录"], [
        ["房间", len(rooms), "`d/`、`e/`"],
        ["NPC", len(npcs), "`d/**/npc/`、`clone/npc/`、`kungfu/class/`"],
        ["武学（基础+特殊）", len(skills), "`kungfu/skill/*.c`"],
        ["武学绝招目录", sum(1 for s in skills if s["subs"]), "`kungfu/skill/<id>/`"],
        ["门派", len(fams), "`create_family()` 汇总"],
        ["武器", len(weapons), "`clone/weapon/`"],
        ["防具", 83, "`clone/armor/`（74 件有完整字段）"],
        ["药品/丹方", len(meds), "`clone/medicine/`"],
        ["食物", len(D["foods"]), "`clone/food/`"],
        ["书籍", len(D["books"]), "`clone/book/`"],
        ["货币", len(D["moneys"]), "`clone/money/`"],
        ["称号等级", len(levels), "`include/level.h`"],
    ]))

    # ---------------------------------------------------------------- 1 角色
    A("\n## 1. 角色与成长\n")
    A("### 1.1 先天属性\n")
    A("新建角色随机生成 7 项先天属性，取值范围 `10 + random(21)`，即 **10–30**：\n")
    A(md_table(["字段", "含义", "影响"], [
        ["`str`", "膂力", "攻击力系数、负重、气血上限"],
        ["`con`", "根骨", "气血/精气上限、受伤减免"],
        ["`dex`", "身法", "闪避系数、精力上限、出手几率"],
        ["`int`", "悟性", "招架系数、学习消耗、打坐效率"],
        ["`per`", "容貌", "社交、部分剧情判定"],
        ["`kar`", "福缘", "随机事件、掉落"],
        ["`pur`", "悟性/资质", "武学领悟（另一套判定）"],
    ]))
    A("\n源码位置：`adm/daemons/race/human.c`、`adm/daemons/logind.c`（建号随机与选点）。\n")

    A("### 1.2 派生属性公式\n")
    A("```lpc\n"
      "max_jing    = 100 + (con + int) * 12          // 精气上限（年龄 ≤ 50）\n"
      "eff_jingli  = 100 + (con + dex) * 22          // 精力上限\n"
      "max_qi      = 100 + (con + str) * 8 + (age - 14) * 10   // 气血上限\n"
      "max_neili   = force_skill * 10 + age * 20 + combat_exp / 1000   // NPC 内力上限\n"
      "负重上限     = 40000 + str * 2500\n"
      "体重        = 40000 + (str-10)*3000 - (dex-15)*1000 - (con-15)*1000  (最低 500)\n"
      "```\n")
    A("年龄超过 50 后，精气/精力上限按 `- (age-50)*10` 递减；实战经验会加速年龄增长"
      "（`clone/user/user.c: update_age()`）。\n")

    A("### 1.3 资源与状态\n")
    A(md_table(["字段", "含义", "说明"], [
        ["`qi` / `eff_qi` / `max_qi`", "气血（当前/有效/上限）", "`eff_qi` 是伤势上限，治疗先回 `eff_qi`"],
        ["`jing` / `eff_jing` / `max_jing`", "精气（精神）", "受重伤会扣精气"],
        ["`jingli` / `eff_jingli`", "精力（体力）", "每次出手消耗，见 2.1"],
        ["`neili` / `max_neili`", "内力", "加力、运功、比拼内力"],
        ["`combat_exp`", "实战经验", "决定武学等级上限与命中威力"],
        ["`potential`", "潜能", "学习/练习的消耗品"],
        ["`shen`", "神（正邪值）", "杀正派减、杀邪派增，影响部分 NPC"],
        ["`reputation`", "声望", "PK 与任务累积"],
    ]))

    A("\n### 1.4 称号体系（50 级）\n")
    A("等级名来自 `include/level.h`，由低到高：\n")
    rows = []
    for i in range(0, len(levels), 10):
        chunk = levels[i:i + 10]
        rows.append([f"{i+1}–{i+len(chunk)}", "、".join(chunk)])
    A(md_table(["序号", "称号"], rows))
    A("\n另有知识类称号 16 级（`cmds/skill/skills.c: knowledge_level_desc`），"
      "以及玩家自封的 `rank_info/rank`（12 种颜色）。\n")

    A("### 1.5 武学等级与实战经验\n")
    A("这是整套成长体系的骨架，三个关键公式：\n")
    A("```lpc\n"
      "// 1) 升级门槛：累计学习量达到 (等级+1)^2 升一级\n"
      "learned[skill] > (skill + 1) * (skill + 1)\n\n"
      "// 2) 经验门槛：等级^3 / 10 不得超过实战经验，否则『实战经验不足』\n"
      "skill * skill * skill / 10 > combat_exp   // 成立则无法提升\n\n"
      "// 3) 杂学惩罚：技能总数超过 30 项后，成长量按比例衰减\n"
      "amount /= (技能总数 - 30)\n"
      "```\n")
    A("换句话说：**100 级武学需要约 10 万经验，200 级需要约 80 万经验，300 级需要约 270 万经验**。\n")
    rows = []
    for lv in (50, 100, 150, 200, 250, 300, 350, 400):
        rows.append([lv, (lv + 1) ** 2, f"{(lv ** 3) / 10:,.0f}"])
    A(md_table(["武学等级", "升到下一级所需累计学习量", "该等级所需最低实战经验"], rows))
    A("\n> 「累计学习量」= (等级+1)²；练习一次贡献 3000 点，因此 100→101 级约练 4 次、"
      "200→201 级约 14 次、300→301 级约 31 次（每次消耗 10 潜能）。向师傅学习每次贡献更少，但不需要潜能以外的时间。\n")

    # 1.7 exp / potential curve
    A("\n### 1.6 经验与潜能的获取曲线\n")
    A("**潜能上限**由实战经验反推（`feature/sadjust.c`）：\n")
    A("```lpc\nmax_pot = 100 + cbrt(10 * combat_exp)      // 立方根\n```\n")
    rows = []
    for e in (10000, 100000, 500000, 1000000, 3000000, 6400000, 10000000):
        cap = 100 + int(round((10 * e) ** (1 / 3)))
        rows.append([f"{e:,}", cap, f"{int(round((10*e)**(1/3)))}"])
    A(md_table(["实战经验", "潜能上限 max_pot", "对应武学等级上限"], rows))
    A("\n> 武学等级上限同样受经验约束：`skill ≤ cbrt(10*exp)`，与 1.5 的 `skill³/10 ≤ exp` 等价。\n")

    A("\n**战斗收益**（`adm/daemons/combatd.c` 命中结算后，仅当一方是 NPC 时生效）：\n")
    A("```lpc\n// 攻方吃亏时（ap < dp 或 ap < pp）且 random(对方经验) > 我方经验\nif ((ap < dp || ap < pp) && random(你经验) > 我经验) {\n"
      "    我经验 += 1 + 你经验/100;\n"
      "    我潜能 += 100;          // 超过 max_pot 仍会加（源码缩进导致的额外 +100）\n"
      "    improve_skill(攻击技能, 1);\n"
      "} else 我经验 += 100;\n"
      "```\n")
    A("- 也就是说：**越级打怪收益高，平级打怪每次命中固定 +100 经验**；\n"
      "- 闪避/招架成功也会 `combat_exp++` 并小幅提升对应武学（见 2.3）。\n")

    A("\n**打坐**（峨嵋派专属，`cmds/skill/jingzuo.c`）：\n")
    A("```lpc\n潜能 = 大乘佛法等级/8 + random(20) - 实战经验/200000\n(最低 1，且不超过 max_pot；实战经验 > 100 万后不可再打坐)\n```\n")

    A("\n**潜能消耗**：练习 10 点/次；学习 1 点/次；领悟 1 点/次。\n")

    A("\n### 1.7 成长途径\n")
    A(md_table(["途径", "指令", "消耗", "规则"], [
        ["拜师学习", "`xue <师父> <技能>`", "潜能 1/次 + 精气", "每次 `gin_cost = (90+random(10))/int + (等级+1)/10`；师傅技能必须高于你；200 级起无法再学（上限 220）；每次最多 50 次"],
        ["自己练习", "`lian <技能> <次数>`", "潜能 10/次", "`improve_skill(skill, 3000)`；只能练已 enable 的特殊武功；上限由基本武功等级决定"],
        ["读书", "`du <书>`", "精气", "书籍把技能顶到一定等级（`clone/book/`）"],
        ["实战", "战斗", "精力", "闪避/招架成功时 +1 实战经验并随机 `improve_skill(..., random(2))`"],
        ["领悟", "`lingwu`", "潜能/时间", "条件满足时直接提升特殊武功"],
    ]))

    # ---------------------------------------------------------------- 2 战斗
    A("\n## 2. 战斗系统\n")
    A("核心在 `adm/daemons/combatd.c`，角色每心跳（1 秒）调用一次 `fight()`。\n")

    A("### 2.1 出手节奏\n")
    A("```lpc\n"
      "if (对方 busy 或倒地)             → 必定出手（TYPE_BUSY，伤害减半）\n"
      "else if (我在蓄力 或 dex > random(对方dex*3/2)) → 出手（TYPE_REGULAR）\n"
      "else                              → 本回合蓄力（guarding）\n"
      "```\n"
      "- 每次出手消耗精力 `jingli -= 敌人数 + 1`；被攻击时若对方经验 ≥ 我 2/3，也扣 1 点。\n"
      "- 满足条件可追加一次攻击（`TYPE_QUICK`）：双手分使、特殊武功的 `double_attack()`、或临时状态。\n")

    A("### 2.2 攻击力 / 防御力\n")
    A("```lpc\n"
      "power = (sqrt(level) * level^2 + combat_exp/2) / 30      // level 为该技能有效等级\n"
      "ap = power * str        // 攻击方\n"
      "dp = power * dex        // 闪避方（dodge 技能）\n"
      "pp = power * dex 或 int // 招架方（parry 技能，按技能类型取 dex/int）\n"
      "```\n"
      "有效等级 `query_skill(skill)` = 基本武功等级/2 + 特殊武功等级 + 临时加成。\n")

    A("### 2.3 命中判定（闪避 → 招架 → 命中）\n")
    A("```lpc\n"
      "// 1) 闪避\n"
      "if (random(ap + dp) < dp)  → 闪避成功\n"
      "   空手对兵器：dp /= 2\n"
      "   对方 busy：dp = 1\n\n"
      "// 2) 招架（闪避失败后）\n"
      "if (random(ap + pp) < pp)  → 招架成功\n"
      "   持兵器招架：用 parry 技能\n"
      "   空手招架：用当前 prepare 的武功\n"
      "   对方有兵器而我空手：pp = 0（除非 fight/parry > 40，则 pp /= 4）\n"
      "   我 busy：pp /= 2\n\n"
      "// 3) 命中 → 进入伤害结算\n"
      "```\n")

    A("### 2.4 数值示例\n")
    def power(lv, exp):
        return (lv ** 0.5 * lv * lv + exp / 2) / 30
    rows = []
    for name, elv, eexp, estr, dlv, dexp, ddex, dint in [
        ("势均力敌", 200, 1000000, 30, 200, 1000000, 30, 30),
        ("攻强守弱", 200, 1000000, 30, 200, 1000000, 20, 20),
        ("碾压", 300, 5000000, 35, 100, 100000, 20, 20),
    ]:
        ap = power(elv, eexp) * estr
        dp = power(dlv, dexp) * ddex
        pp = power(dlv, dexp) * dint
        p_dodge = dp / (ap + dp)
        p_parry = (1 - p_dodge) * pp / (ap + pp)
        rows.append([name, f"{ap:,.0f}", f"{dp:,.0f}", f"{p_dodge*100:.1f}%",
                     f"{p_parry*100:.1f}%", f"{(1-p_dodge-p_parry)*100:.1f}%"])
    A(md_table(["场景（攻方技能/经验/力量 vs 守方技能/经验/身法/悟性）", "ap", "dp", "闪避率", "招架率", "命中率"], rows))
    A("\n> 结论：**命中率主要由最高武学等级决定**，经验只在等级相近时起作用（三次方项远大于经验项）。"
      "所以高等级技能对低等级几乎必中，而同级对拼时约一半攻击被闪避/招架。\n")

    A("### 2.5 伤害公式（逐步）\n")
    A("```lpc\n"
      "// 基础伤害\n"
      "base = apply/damage\n"
      "if (武器重量 > 500 且非特殊旗标) base += 武器重量 / 500\n"
      "if (base > 1000) base = 1000\n"
      "damage = (base + random(base)) / 2\n"
      "damage += action[\"damage\"] * damage / 100          // 招式自带伤害%\n"
      "damage += 攻击技能等级 * damage / 100\n\n"
      "// 伤害加成（damage_bonus）\n"
      "bonus = str + em\n"
      "em 按兵器类型：剑/笔/匕首/手 =-str/3；刀/鞭/拳 =-str/5；\n"
      "              杖/棍/枪/爪 =+str/5；暗器/斧/锤/指 =+str/3；其余 0\n"
      "加力（jiali ≤ 100）：消耗 neili/3，走 force_hit() 计算内力附加伤害\n"
      "bonus += 招式 force% + 内功等级% + hit_ob() 特殊加成\n"
      "damage += (bonus + random(bonus)) / 2\n\n"
      "// 防御削减\n"
      "df = dp + pp\n"
      "while (df > ap/3) { damage -= damage/4; df /= 2; }\n\n"
      "// 攻击类型系数\n"
      "BUSY: /2    QUICK: /2 + random(/2)    SUPER: ×2   非活体: ×6\n\n"
      "// 根骨减免\n"
      "damage = damage * 20 / (con/4 + 15)\n"
      "```\n")

    A("### 2.6 内力系统\n")
    A("```lpc\n"
      "force_hit(me, victim, bonus, jiali, em):\n"
      "  d = (my_max_neili/25 + jiali + jiali^2/400 - victim_max_neili/30) / 2\n"
      "  d += em/2 + random(em/2)\n"
      "  d -= victim.apply/armor_vs_force\n"
      "  if (random(my_force_skill) > d) return d; else return d/2\n"
      "```\n"
      "- **反震**：内力伤害为负且 `random(对方max_neili) > 我max_neili/2` 时，伤害反弹给攻击者（气血+1/3 伤势）。\n"
      "- `jiali`（加力）上限 100，每次出手消耗 `jiali/3` 内力。\n")

    A("### 2.7 受伤、昏迷与死亡\n")
    A(md_table(["事件", "触发", "后果"], [
        ["昏迷", "`qi < 0` 或 `jing < 0` 或 `jingli < 0`", "倒地，气血减半；`30+random(60-con)` 秒后苏醒"],
        ["死亡", "`eff_qi < 0` 或 `eff_jing < 0`", "`killer_reward()` 结算 → 掉尸体 → 送回死亡点"],
        ["神值惩罚", "被杀", "`shen -= shen/10`（可循环 times 次，由通缉时长决定）"],
        ["经验惩罚", "被杀", "`combat_exp -= combat_exp/100`，`potential -= potential/4`"],
        ["杀人代价", "主动 PK", "通缉 90 秒档位，同一天不能重复杀同一人（`last_death_time`）"],
    ]))
    A("\n九关模式下死亡会按 `enter` 值送回对应关卡起点（`feature/damage.c: die()`）。\n")

    A("### 2.8 伪代码（可直接照搬）\n")
    A("```text\n"
      "attack(me, target):\n"
      "  if target.busy or not target.alive: type = BUSY\n"
      "  elif me.guarding or me.dex > rand(target.dex*1.5): type = REGULAR\n"
      "  else: me.guarding = true; return\n\n"
      "  ap = power(me.attack_skill) * me.str\n"
      "  dp = power(target.dodge) * target.dex\n"
      "  if rand(ap+dp) < dp: -> 闪避\n"
      "  pp = power(target.parry) * (dex 或 int)\n"
      "  if rand(ap+pp) < pp: -> 招架\n"
      "  dmg = base_damage(me.weapon, me.attack_skill)\n"
      "  dmg += (bonus + rand(bonus))/2\n"
      "  df = dp + pp\n"
      "  while df > ap/3: dmg -= dmg/4; df /= 2\n"
      "  dmg = dmg * 20 / (target.con/4 + 15)\n"
      "  target.hp -= dmg\n"
      "```\n")

    # ---------------------------------------------------------------- 3 武学
    A("\n## 3. 武学体系\n")
    A("三层结构：**基本武功**（force/dodge/parry/sword…）→ **特殊武功**（门派招式）→ **绝招**（perform/exert）。\n")
    A("### 3.1 技能类型与绑定\n")
    A(md_table(["type()", "含义", "数量"], [
        ["`martial`", "武学（可实战、受经验限制）", sum(1 for s in skills if s["type"] == "martial")],
        ["`knowledge`", "知识技艺（读书/佛法/医术等）", sum(1 for s in skills if s["type"] == "knowledge")],
        ["`array`", "阵法", sum(1 for s in skills if s["type"] == "array")],
    ]))
    A("\n绑定关系由三个映射维护（`feature/skill.c`）：\n")
    A(md_table(["映射", "指令", "作用"], [
        ["`skill_map`", "`enable <基本> <特殊>`", "用哪门特殊武功驱动某类基本武功"],
        ["`skill_prepare`", "`prepare <基本> <特殊>`", "空手出招时使用哪门特殊武功"],
        ["`perform` / `exert`", "`perform <技能>.<招式>` / `exert <技能>.<功能>`", "调用特殊武功目录下的绝招/运功文件"],
    ]))
    A("\n有效等级：`query_skill(x)` = 基本武功/2 + 绑定的特殊武功 + 装备/状态加成。\n")

    A("### 3.2 武学清单（按类别）\n")
    for c in CAT_ORDER:
        lst = by_cat.get(c)
        if not lst:
            continue
        A(f"\n#### {c}（{len(lst)} 门）\n")
        rows = []
        for s in sorted(lst, key=lambda x: x["name"]):
            rows.append([s["name"], f"`{s['id']}`", "、".join(s["enable"]) or "—", len(s["subs"])])
        A(md_table(["名称", "ID", "可绑定", "绝招数"], rows))

    A("\n### 3.3 带绝招的武学（%d 个目录）\n" % sum(1 for s in skills if s["subs"]))
    subs_rows = []
    for s in sorted([x for x in skills if x["subs"]], key=lambda x: x["name"]):
        subs_rows.append([s["name"], f"`{s['id']}`", "、".join(s["subs"])])
    A(md_table(["武学", "ID", "绝招/运功文件"], subs_rows))

    # ---------------------------------------------------------------- 4 门派
    A("\n## 4. 门派\n")
    A("门派由 NPC 的 `create_family(\"门派名\", 辈分, 头衔)` 定义，拜师后获得门派身份并解锁对应武学。\n")
    A("### 4.1 门派总表\n")
    NON_SECT = {"武林", "监狱", ""}
    fam_count = Counter(n["family"] for n in npcs if n["family"] not in NON_SECT)
    fam_power = {}
    for n in npcs:
        if n["family"] and n["family"] not in NON_SECT:
            fam_power[n["family"]] = max(fam_power.get(n["family"], 0), n["exp"] or 0)
    rows = []
    for fam, cnt in fam_count.most_common():
        rows.append([fam, cnt, fam_power.get(fam, 0)])
    A(md_table(["门派", "NPC 数", "最高经验"], rows))
    A("\n> 说明：NPC 数量包含掌门、弟子、杂役等；「最高经验」通常就是掌门。"
      "原始数据里 `武当` / `武当派` 是两种写法，`武林` 是无门派散人的归属，未计入门派总数。\n")

    A("### 4.2 门派武学（`kungfu/class/` 下有弟子数据的门派）\n")
    rows = []
    for s in sects:
        if not s["family"]:
            continue
        master = s["master"]
        rows.append([s["family"], s["count"],
                     f"{master['name']}（{master['exp'] or 0}）",
                     "、".join(s["skills"][:12]) + ("…" if len(s["skills"]) > 12 else "")])
    A(md_table(["门派", "NPC 数", "掌门", "可传武学"], rows))

    A("\n### 4.3 各派武学池（按全部门派 NPC 的 `set_skill` 汇总）\n")
    fam_skills = defaultdict(set)
    for n in npcs:
        if not n["family"]:
            continue
        for s in n["skills"]:
            if s not in BASIC_SKILLS:
                fam_skills[n["family"]].add(s)
    rows = []
    for fam in sorted(fam_skills):
        sk = sorted(fam_skills[fam])
        names = [next((x["name"] for x in skills if x["id"] == s), s) for s in sk]
        rows.append([fam, len(names), "、".join(names)])
    A(md_table(["门派", "武学数", "武学"], rows))

    A("\n### 4.4 拜师与门规\n")
    A(md_table(["规则", "实现", "说明"], [
        ["只能拜 NPC 为师", "`cmds/skill/apprentice.c`", "玩家之间不能拜师，但夫妻可互学（`learn.c`）"],
        ["同门晋升", "`family/generation`", "师父辈分必须高于你，否则「你已有明师」"],
        ["被逐出师门", "`cmds/skill/expell.c`", "`combat_exp -= exp/100`，且所有武学降半级"],
        ["开除后限制", "`me->query(\"expell\")`", "被某派开除后，只有同派 NPC 可能再收你"],
        ["学艺上限", "`learn.c`", "武学 220 级后无法靠学习提升；师父技能必须高于你"],
        ["门派身份", "`create_family(名, 辈分, 头衔)`", "决定称呼、可学武学、部分剧情与任务资格"],
        ["门派武学限制", "各技能 `valid_learn()`", "多数门派绝学要求本门身份/特定内功/善恶值"],
    ]))

    # ---------------------------------------------------------------- 5 地图
    A("\n## 5. 地图\n")
    A("房间对象字段：`short`（标题）、`long`（描述）、`exits`（方向→房间路径）、"
      "`objects`（固定 NPC/物品）、`coor/x,y,z`（平面坐标，用于寻路与小地图）。\n")

    area_room = defaultdict(list)
    for r in rooms:
        area_room[r["area"]].append(r)

    A("### 5.1 区域统计\n")
    rows = []
    for a in sorted(area_room, key=lambda x: (-len(area_room[x]), x)):
        rs = area_room[a]
        xs = [r["coor"][0] for r in rs if r["coor"][0] is not None]
        ys = [r["coor"][1] for r in rs if r["coor"][1] is not None]
        span = f"{min(xs)}–{max(xs)}, {min(ys)}–{max(ys)}" if xs and ys else "—"
        rows.append([a, len(rs), span])
    A(md_table(["区域", "房间数", "坐标范围(x,y)"], rows))

    A("\n### 5.2 九关（本包的主线玩法）\n")
    A("`/e/1`–`/e/9` 是同一张「大轮寺」地图的 9 份拷贝，每关 27 个房间。"
      "出生点 `e/9/shanmen`（第一关），出口指向 `e/1/tongguan`（通关）。注意**目录号与关卡号相反**。\n")
    A(md_table(["关卡目录", "房间数", "关卡名", "进入条件", "说明"], [
        ["`e/9`", 27, "第一关", "—", "出生点，无门槛"],
        ["`e/8`", 27, "第二关", "`enter < 2`", "进门置 `enter=2`"],
        ["`e/7`", 27, "第三关", "`enter < 3`", "进门置 `enter=3`"],
        ["`e/6`", 27, "第四关", "`enter < 4`", "进门置 `enter=4`"],
        ["`e/5`", 27, "第五关", "`enter < 5`", "进门置 `enter=5`"],
        ["`e/4`", 27, "第六关", "`enter < 6`", "进门置 `enter=6`"],
        ["`e/3`", 27, "第七关", "`enter < 7`", "进门置 `enter=7`"],
        ["`e/2`", 27, "第八关", "`enter < 8`", "进门置 `enter=8`"],
        ["`e/1`", 27, "第九关「大决战」", "`enter < 9`", "进门置 `enter=9`"],
        ["`e/1/tongguan`", 1, "通关", "打赢守关人", "置 `enter=10`，显示「恭喜！你已经通关了」"],
    ]))
    A("\n- 每过一关 `shanmen.c` 会 `set(\"enter\", N)`，计数 1→10。\n"
      "- 守关人（如第九关的 `无名`）在场上时不能上行；打赢才放行。\n"
      "- 关卡 NPC 模板在 `clone/npc/1`–`clone/npc/9`，强度按 `combat_exp = 10000 * i`、技能 `20 * i` 递增"
      "（i 为 1–3 的随机档）。\n"
      "- 关卡之间的连接：每关的「圣僧堂」`fatang2` 向上 → 下一关的 `shanmen`"
      "（`e/9 → e/8 → … → e/1 → tongguan`）。\n"
      "- 死亡时按 `enter` 值送回对应关卡起点（`feature/damage.c` 里的 `DEATH_ROOM1..10`）。\n")

    A("\n### 5.3 房间清单（附录 A 见文末）\n")
    A("完整 754 个房间的标题、坐标与出口见文末「附录 A」；"
      "每个房间的完整 `long` 描述与 `objects` 列表在配套 `tools/out/sj_data.json` 的 `rooms` 字段中"
      "（单条 50–200 字，可直接作为文字游戏的场景文案）。\n")

    # ---------------------------------------------------------------- 6 NPC
    A("\n## 6. NPC\n")
    A("NPC 继承 `inherit/char/npc.c`，常用字段：`set_name`、`set(\"long\")`、`set(\"combat_exp\")`、"
      "`set(\"max_qi\")`、`set(\"jiali\")`、`set_skill(...)`、`set(\"chat_msg_combat\")`（战斗 AI 招式表）、"
      "`create_family(...)`。\n")

    A("### 6.1 区域分布\n")
    cnt = Counter(n["area"] for n in npcs)
    mx = {}
    for n in npcs:
        mx[n["area"]] = max(mx.get(n["area"], 0), n["exp"] or 0)
    rows = [[a, c, mx.get(a, 0)] for a, c in cnt.most_common()]
    A(md_table(["区域", "NPC 数", "最高经验"], rows))

    A("\n### 6.2 高手榜（世界 NPC 经验前 40）\n")
    SYS_IDS = ("robot", "xjjl", "yuelao", "yuanbing", "mmr", "qiangfei",
               "wizard", "antirobot", "test", "zzz", "jianjie", "name")
    def is_sys(n):
        base = os.path.basename(n["path"])
        bad_name = n["name"] in ("name", "body guard", "邪道魔头", "陷阱精灵")
        return (n["exp"] or 0) >= 9000000 or bad_name or any(k in base for k in SYS_IDS)
    seen = set()
    pool = []
    for n in sorted([x for x in npcs if x["exp"] and not is_sys(x)],
                    key=lambda x: -x["exp"]):
        if n["name"] in seen:
            continue
        seen.add(n["name"])
        pool.append(n)
    top = pool[:40]
    rows = []
    for n in top:
        sk = sorted(n["skills"].items(), key=lambda x: -x[1])[:4]
        rows.append([n["name"], n["family"] or "—", n["exp"],
                     n["max_qi"] or "—", n["max_neili"] or "—",
                     "、".join(f"{k} {v}" for k, v in sk)])
    A(md_table(["姓名", "门派", "经验", "气血", "内力", "高等级武学"], rows))
    A("\n> 说明：已剔除 `robot`/`xjjl`/`yuelao` 等系统与活动模板 NPC，并按名字去重。"
      "这类模板经验值虚高（999 万～5000 万），不适合当 boss 数值参考。\n")

    A("\n### 6.3 NPC 数值梯度参考\n")
    A("按世界 NPC 的实战经验分段统计，可直接作为怪物数值模板：\n")
    buckets = [(0, 10000), (10000, 50000), (50000, 200000), (200000, 800000),
               (800000, 2000000), (2000000, 10000000)]
    rows = []
    for lo, hi in buckets:
        grp = [n for n in npcs if n["area"].startswith("d/") and n["exp"]
               and not is_sys(n) and lo <= n["exp"] < hi]
        if not grp:
            continue
        qis = sorted(n["max_qi"] for n in grp if n["max_qi"])
        lvls = sorted(max(n["skills"].values()) for n in grp if n["skills"])
        med = lambda a: a[len(a) // 2] if a else 0
        rows.append([f"{lo:,}–{hi:,}", len(grp), med(qis) or "—", med(lvls) or "—"])
    A(md_table(["经验段", "样本数", "中位气血", "中位最高武学"], rows))

    A("\n### 6.4 战斗 AI 模板\n")
    A("高手的 `chat_msg_combat` 就是一套出招列表，可直接作为 AI 技能池：\n")
    A("```lpc\nset(\"chat_chance_combat\", 50);            // 每回合发动几率\n"
      "set(\"chat_msg_combat\", ({\n"
      "    (: exert_function, \"yinyun\" :),       // 运功\n"
      "    (: perform_action, \"sword.chan\" :),   // 绝招\n"
      "    (: perform_action, \"cuff.an\" :),\n"
      "}));\n```\n")

    A("\n### 6.5 完整名单（附录 B）\n")

    # ---------------------------------------------------------------- 7 物品
    A("\n## 7. 物品\n")
    A("### 7.1 武器（151 件，按伤害排序）\n")
    rows = []
    for w in weapons:
        rows.append([w["name"], WEAPON_CN.get(w["type"], w["type"] or "—"),
                     w["damage"] if w["damage"] is not None else "—",
                     w["weight"] or "—", w["value"] or "—",
                     "双手" if w["two_handed"] else ""])
    A(md_table(["名称", "类型", "伤害", "重量", "价值", "备注"], rows))

    A("\n### 7.2 防具（83 件，按防御排序）\n")
    AEX = {"head": "头部", "neck": "颈部", "cloth": "衣服", "armor": "护甲", "surcoat": "外套",
           "waist": "腰带", "wrists": "护腕", "shield": "盾牌", "finger": "戒指",
           "hands": "手套", "boots": "鞋靴"}
    rows = []
    for a in armors:
        rows.append([a["name"], AEX.get(a["type"], a["type"] or "—"),
                     a["armor"] if a["armor"] is not None else "—",
                     a["weight"] or "—", a["value"] or "—"])
    A(md_table(["名称", "部位", "防御", "重量", "价值"], rows))
    A("\n> `clone/armor/gb_budai1..9.c`（丐帮布袋一到九袋）未在文件内 `set_name`，由基类生成名称。\n")

    A("\n### 7.3 药品（57 种）\n")
    FN = {"curing": "疗伤", "heal": "回复", "wound": "愈合"}
    rows = []
    for m in meds:
        parts = [f"{FN.get(x['fn'], x['fn'])}{x['type']} +{x['value']}" for x in m["effects"]]
        pos, neg = [], []
        for k, v in (m.get("boosts") or []):
            (pos if v > 0 else neg).append(f"{k} {v:+d}")
        pos = list(dict.fromkeys(pos))
        neg = list(dict.fromkeys(neg))
        if pos:
            parts.append("提升 " + "、".join(pos))
        if neg:
            parts.append("副作用 " + "、".join(neg))
        rows.append([m["name"], "；".join(parts) or "—", m["value"] or "—"])
    A(md_table(["名称", "效果", "价值"], rows))
    A("\n> 注：`clone/medicine/` 里混有丹方/医书类物品（如《三冈识略》《千金翼方》），"
      "其效果写在阅读逻辑中而非 `do_eat`，表中记为「—」。\n")

    A("\n### 7.4 食物与书籍\n")
    rows = [[f["name"], f["food_supply"] or "—", f["value"] or "—"] for f in D["foods"]]
    A("**食物（55 种）**\n")
    A(md_table(["名称", "饱食度", "价值"], rows))
    rows = [[b["name"], b["skill"] or "—", b["value"] or "—"] for b in D["books"]]
    A("\n**书籍（12 种）**\n")
    A(md_table(["名称", "对应武学", "价值"], rows))

    A("\n### 7.5 货币\n")
    A(md_table(["货币", "ID", "基准价值"], [[m["name"], f"`{m['id']}`", m["base_value"]] for m in D["moneys"]]))
    A("\n物价参考：包子 50、金创药 3000、长剑 1500；白银 `base_value = 100`（一两）。\n")

    # ---------------------------------------------------------------- 8 任务
    A("\n## 8. 任务与活动\n")
    A("### 8.1 任务类型（`adm/daemons/taskd.c`）\n")
    A(md_table(["类型", "内容", "奖励公式"], [
        ["`杀`", "击杀指定 NPC", "`reward = (player_exp / target_exp * 100) * 5 / 2`；要求 `player_exp ≥ target_exp*2/3`"],
        ["`请`", "把指定 NPC 请到某处", "同上，额外 `+ random(reward/2)`"],
        ["`找`", "寻找任务物品", "按物品表 `adm/etc/task_stuffs` 的 reward"],
        ["`送`", "护送", "按距离/经验计算"],
    ]))
    A("\n目标筛选规则：必须是 `/d/` 下的 NPC、非玩家、无主人、非本门派、"
      "所在房间可战斗、经验在玩家 2/3～3/2 之间。\n")

    A("### 8.2 任务物品表\n")
    A(md_table(["物品", "ID", "奖励"], [[t[0], f"`{t[1]}`", t[2]] for t in tasks]))

    A("\n### 8.3 其它系统\n")
    A(md_table(["系统", "位置", "说明"], [
        ["动态任务", "`adm/daemons/questd.c`", "读取 `/quest/dynamic_quest` 刷任务物品（该目录在本包中缺失）"],
        ["探险", "`adm/daemons/explored.c`", "根据尸体线索（门派招式特征）锁定目标，江湖传闻频道播报"],
        ["通缉/官府", "`feature/gf_wanted.c`、`include/guanfu.h`", "官府悬赏、坐牢、通缉倒计时"],
        ["比武/擂台", "`cmds/leitai/`", "玩家对战、比武大会"],
        ["结拜/婚姻", "`cmds/std/team.c`、`marry.c`", "组队、夫妻加成"],
        ["自创武器", "`adm/daemons/user_weapond.c`", "打造→镶嵌（imbue）→兵器谱排名"],
    ]))

    # ---------------------------------------------------------------- 9 复刻建议
    A("\n## 9. 复刻建议\n")
    A("### 9.1 数值换算\n")
    A(md_table(["原系统", "建议映射", "理由"], [
        ["`combat_exp`", "保留为「修为」数值", "所有技能上限都由它推导，改动会连锁"],
        ["武学等级 0–400", "保留 0–400 或压缩到 0–100（除以 4）", "300+ 级只影响小数级差异"],
        ["`qi/jing/neili`", "保留三资源", "三者分别驱动生存、施法、爆发"],
        ["`ap/dp/pp` 随机判定", "保留 A/(A+B) 概率模型", "简单、可解释、易调平衡"],
        ["战斗回合", "1 秒/回合，改为 3–5 秒动画回合", "适合微信小游戏节奏"],
    ]))

    A("\n### 9.2 内容优先级\n")
    A("1. **武学 + 门派**（%d 门、%d 派）是最有价值的资产，直接决定玩法深度。\n"
      "2. **房间文本**（%d 段 `long`）可直接做关卡描述，注意 GBK 转 UTF-8。\n"
      "3. **NPC 数值**（%d 个，%d 个有经验值）可作为怪物/敌人基线。\n"
      "4. **物品数值**（%d 武器 / 83 防具 / %d 药）可直接做装备表。\n"
      "5. **九关**结构适合做新手教学与主线章节。\n"
      % (len(skills), len(fams), len(rooms), len(npcs),
         sum(1 for n in npcs if n["exp"]), len(weapons), len(meds)))

    A("\n### 9.3 已知数据缺口\n")
    A("- 世界地图不完整：`d/city`（扬州）只剩 2 个房间文件，少林/武当/峨眉/丐帮/襄阳等门派地图没有房间文件，"
      "仅保留 NPC 与物品；房间出口中约 11% 指向不存在的文件。\n"
      "- `/quest/` 目录缺失，动态任务无法运行。\n"
      "- `defeated_enemy()` / `killed_enemy()` 在本包中未定义；经验/潜能主要来自 `do_attack()` 的命中结算"
      "（见 1.6）与少数 NPC 的 `die()` 覆盖，原版的「击败/击杀额外奖励」逻辑缺失。\n")

    A("\n---\n")
    A("## 附录 A：房间清单\n")
    A("字段：区域/子区、房间标题、坐标 (x,y,z)、出口方向。\n")
    for a in sorted(area_room):
        A(f"\n### {a}（{len(area_room[a])} 间）\n")
        rows = []
        for r in sorted(area_room[a], key=lambda x: x["id"]):
            short = r["short"] or os.path.basename(r["id"])
            coor = ",".join(str(c) if c is not None else "-" for c in r["coor"])
            exits = "；".join(f"{k}→{v}" for k, v in r["exits"].items()) or "—"
            sub = os.path.dirname(r["id"])
            rows.append([short, sub, coor, exits])
        A(md_table(["房间", "路径", "坐标", "出口"], rows))

    A("\n## 附录 B：NPC 清单\n")
    by_area = defaultdict(list)
    for n in npcs:
        by_area[n["area"]].append(n)
    for a in sorted(by_area):
        A(f"\n### {a}（{len(by_area[a])} 个）\n")
        rows = []
        for n in sorted(by_area[a], key=lambda x: -(x["exp"] or 0)):
            sk = sorted(n["skills"].items(), key=lambda x: -x[1])[:3]
            rows.append([n["name"], n["family"] or "—", n["exp"] or "—",
                         n["max_qi"] or "—",
                         "、".join(f"{k} {v}" for k, v in sk) or "—"])
        A(md_table(["姓名", "门派", "经验", "气血", "主要武学"], rows))

    A("\n---\n")
    A("## 附录 C：数据来源\n")
    A(md_table(["文件", "内容"], [
        ["`include/level.h`", "50 级称号"],
        ["`adm/daemons/combatd.c`", "战斗判定、伤害、内力、击杀结算"],
        ["`feature/skill.c`", "武学成长、映射、死亡惩罚"],
        ["`feature/damage.c`", "受伤、昏迷、死亡"],
        ["`feature/attack.c`", "敌人管理、PK 规则"],
        ["`adm/daemons/race/human.c`", "属性与派生公式"],
        ["`adm/daemons/taskd.c`", "任务生成与奖励"],
        ["`adm/daemons/chard.c`", "角色装配、尸体"],
        ["`adm/etc/task_stuffs`", "任务物品表"],
        ["`data/e2c_dict.o`", "武学 ID → 中文名"],
        ["`cmds/skill/{learn,practice,study,lingwu}.c`", "成长指令"],
    ]))

    text = "\n".join(L)
    with open(DOC, "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote", DOC, len(text), "chars", text.count("\n") + 1, "lines")


if __name__ == "__main__":
    build()
