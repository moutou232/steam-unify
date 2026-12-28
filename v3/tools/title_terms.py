"""Conservative game-title glosses. These are only suggestions for manual review."""

import re


def terms(rows):
    return {word: zh for pair in rows.split() for word, zh in [pair.split("=")]}


NOUNS = terms("""
space=太空 dungeon=地牢 zombie=僵尸 slime=史莱姆 monster=怪物 star=星辰
desktop=桌面 cat=猫咪 pixel=像素 gravity=重力 death=死亡 dragon=巨龙
cube=方块 night=夜晚 magic=魔法 battle=战斗 dream=梦境 midnight=午夜
block=方块 fantasy=幻想 forest=森林 ghost=幽灵 alien=外星人 blood=鲜血
color=色彩 horror=恐怖 christmas=圣诞 shadow=暗影 farm=农场 nightmare=噩梦
crystal=水晶 rocket=火箭 survival=生存 planet=星球 prison=监狱 candy=糖果
maze=迷宫 hell=地狱 soul=灵魂 castle=城堡 sky=天空 tank=坦克
animal=动物 tower=高塔 card=卡牌 chess=国际象棋 demon=恶魔 bullet=子弹
pocket=口袋 hero=英雄 dice=骰子 gun=枪械 goblin=哥布林 ninja=忍者
arcade=街机 galaxy=银河 frog=青蛙 drone=无人机 rhythm=节奏 love=爱情
island=岛屿 ball=球 fire=火焰 mind=心灵 paper=纸上 sakura=樱花
adventure=冒险 city=城市 box=箱子 robot=机器人 bunny=兔子 mahjong=麻将
metal=金属 chicken=小鸡 desert=沙漠 word=单词 time=时间 knight=骑士
chaos=混沌 summer=夏日 wizard=巫师 treasure=宝藏 pirate=海盗 duck=鸭子
square=方块 coin=金币 math=数学 war=战争 party=派对 witch=魔女
moon=月亮 garden=花园 train=火车 fishing=钓鱼 halloween=万圣节 steel=钢铁
office=办公室 food=美食 snow=冰雪 beast=野兽 world=世界 kingdom=王国
memory=记忆 quest=任务 hunter=猎人 defense=防御 game=游戏 arena=竞技场
girl=少女 factory=工厂 puzzle=谜题 light=光芒 life=人生 town=小镇
story=故事 journey=旅程 king=国王 room=房间 miner=矿工 warrior=战士
house=房屋 home=家园 boy=男孩 road=公路 empire=帝国 harvest=丰收
machine=机器 valley=山谷 zone=区域 hotel=酒店 path=道路 storm=风暴
company=公司 village=村庄 abyss=深渊 cafe=咖啡馆 land=国度 labyrinth=迷宫
lab=实验室 mansion=宅邸 snake=蛇 school=学校 car=汽车 truck=卡车
bus=公交车 taxi=出租车 boat=小船 ship=船舶 plane=飞机 flight=飞行
airplane=飞机 airport=机场 station=车站 railroad=铁路 railway=铁路 construction=建筑
bridge=桥梁 mechanic=机械师 garage=车库 driver=司机 driving=驾驶 racing=竞速
race=比赛 drift=漂移 golf=高尔夫 basketball=篮球 soccer=足球 football=足球
tennis=网球 pool=台球 baseball=棒球 bowling=保龄球 boxing=拳击 cooking=烹饪
farming=农耕 shop=商店 supermarket=超市 market=市场 store=商店 restaurant=餐厅
burger=汉堡 pizza=披萨 bakery=面包店 kitchen=厨房 sushi=寿司 chef=厨师
coffee=咖啡 business=商业 hospital=医院 doctor=医生 police=警察 thief=小偷
soldier=士兵 army=军队 military=军事 manager=经理 dog=狗狗 wolf=狼
bear=熊 horse=马 rabbit=兔子 sheep=绵羊 pig=小猪 cow=奶牛
bird=小鸟 shark=鲨鱼 fish=鱼 dinosaur=恐龙 mouse=老鼠 fox=狐狸
monkey=猴子 panda=熊猫 penguin=企鹅 eagle=鹰 zoo=动物园 aquarium=水族馆
pet=宠物 bee=蜜蜂 butterfly=蝴蝶 lion=狮子 tiger=老虎 elephant=大象
pirates=海盗 dragons=巨龙 ghosts=幽灵 heroes=英雄 knights=骑士 monsters=怪物
stars=群星 cats=猫咪 dogs=狗狗 dreams=梦境 shadows=暗影 souls=灵魂
legends=传说 dungeons=地牢 islands=岛屿 kings=国王 gods=众神 angels=天使
demons=恶魔 zombies=僵尸 ice=冰雪 water=水 ocean=海洋 sea=大海
sun=太阳 wind=风 rain=雨 cloud=云朵 mountain=高山 winter=冬季
autumn=秋日 beach=海滩 jungle=丛林 deep=深海 universe=宇宙 earth=地球
mars=火星 sword=宝剑 bow=弓箭 arrow=箭矢 shield=盾牌 blade=刀锋
cannon=大炮 bomb=炸弹 sniper=狙击手 archer=弓箭手 queen=女王 prince=王子
princess=公主 samurai=武士 vampire=吸血鬼 god=神明 devil=恶魔 angel=天使
skeleton=骷髅 fairy=精灵 viking=维京人 assassin=刺客 mage=法师 survivor=幸存者
fighter=战士 building=建造 mining=采矿 hunting=狩猎 parking=停车 cleaning=清洁
delivery=配送 crafting=制作 management=管理 trading=交易 sports=体育 climbing=攀岩
skiing=滑雪 shooting=射击 fighting=格斗 combat=战斗 music=音乐 piano=钢琴
guitar=吉他 dance=舞蹈 art=艺术 painting=绘画 drawing=绘画 sudoku=数独
jigsaw=拼图 solitaire=纸牌接龙 pinball=弹球 poker=扑克 casino=赌场 bingo=宾果
balloon=气球 marble=弹珠 gem=宝石 gold=黄金 diamond=钻石
""")
PREFIX = terms("""
dark=黑暗 sweet=甜蜜 idle=放置 lost=失落的 neon=霓虹 tiny=迷你
little=小 endless=无尽 cyber=赛博 eternal=永恒 wild=狂野 crazy=疯狂
deadly=致命 deep=深邃 cozy=温馨 infinite=无限 retro=复古 happy=快乐
hidden=隐藏的 cursed=被诅咒的 stellar=星际 fallen=陨落的 iron=钢铁 forgotten=被遗忘的
phantom=幻影 medieval=中世纪 broken=破碎的 silent=寂静的 bad=坏 strange=奇异的
mini=迷你 galactic=银河 incremental=增量 hollow=空洞 crimson=绯红 new=全新
ultimate=终极 ancient=远古 golden=黄金 good=好 mystic=神秘 epic=史诗
unknown=未知的 immortal=不朽的 red=红色 black=黑色 blue=蓝色 white=白色
green=绿色 yellow=黄色 purple=紫色 pink=粉色 orange=橙色 rainbow=彩虹
silver=银色 big=大 small=小 giant=巨型 old=古老的 modern=现代
classic=经典 cute=可爱 scary=恐怖 secret=秘密 great=伟大的 evil=邪恶
brave=勇敢的 lonely=孤独的 beautiful=美丽的 funny=搞笑 random=随机 simple=简易
real=真实 peaceful=宁静的 brutal=残酷的 perfect=完美 mysterious=神秘 lucky=幸运
impossible=不可能的 angry=愤怒的 amazing=奇妙的 dangerous=危险的 invisible=隐形 frozen=冰封
colorful=多彩 virtual=虚拟 realistic=拟真 electric=电动 fast=极速 extreme=极限
futuristic=未来 super=超级 magical=魔法 last=最后的 final=最终 my=我的
your=你的 our=我们的 first=第一个 another=另一个 only=唯一的 lone=孤独的
dead=死亡
""")
END = terms("""
simulator=模拟器 simulation=模拟 tycoon=大亨 clicker=点击器 manager=经理 survivor=幸存者
survivors=幸存者 escape=逃生 hunter=猎人 hunters=猎人 defense=防御战 runner=跑酷
rush=冲刺 wars=大战 jump=跳跃 dash=冲刺 racer=赛车 journey=之旅
master=大师 fight=格斗 shooter=射击 warrior=战士 breaker=破坏者 slayer=杀手
party=派对 attack=突袭 hunt=狩猎 odyssey=奥德赛 warfare=战争 fighter=战士
keeper=守护者 legend=传说 legends=传说 drift=漂移 loop=循环 defender=保卫战
adventures=冒险 tale=传说 tales=故事 tactics=战术 builder=建造者 battles=大战
rescue=救援 clash=冲突 smash=大乱斗 racing=竞速 puzzle=解谜 puzzles=谜题
quest=冒险 run=跑酷 heroes=英雄 saga=传奇 story=物语 stories=故事
siege=围攻 guardian=守护者 collector=收藏家 madness=狂热 mania=狂热 challenge=挑战
adventure=冒险 evolution=进化 battle=大战 battlefields=战场 battlefield=战场 online=在线
idle=放置版 champion=冠军 championship=锦标赛 creator=创造者 maker=制作器 survival=求生
""")


def gloss(original):
    raw = original.strip().rstrip("™®")
    if not re.fullmatch(r"[A-Za-z0-9 -]{5,50}", raw):
        return ""
    if re.search(r"[a-z][A-Z]|[0-9][A-Za-z]", raw):
        return ""
    words = raw.lower().split()
    suffix = ""
    while words and re.fullmatch(r"[1-9]\d{0,3}|ii|iii|iv|vi|vr|3d|2d", words[-1]):
        suffix = " " + words.pop().upper() + suffix
    if words[:1] == ["the"]:
        words.pop(0)
    if len(words) < 2 or len(set(words)) != len(words):
        return ""
    result = ""
    if words[:2] == ["fast", "food"]:
        return "快餐" + END[words[2]] + suffix if len(words) == 3 and words[2] in END else ""
    if words[-1] == "gold":
        return ""
    if len(words) == 2:
        a, b = words
        front = PREFIX.get(a) or NOUNS.get(a)
        end = (NOUNS.get(b) if a in PREFIX else END.get(b)) or NOUNS.get(b) or END.get(b)
        if front and end and front != end:
            result = front + end
    elif len(words) == 3:
        a, b, c = words
        if b == "of" and c in NOUNS and (a in NOUNS or a in END):
            result = (
                NOUNS[c]
                + "之"
                + {
                    "dance": "舞",
                    "king": "王",
                    "sea": "海",
                    "island": "岛",
                    "city": "城",
                    "night": "夜",
                    "land": "地",
                    "tower": "塔",
                    "moon": "月",
                    "fire": "火",
                }.get(a, NOUNS.get(a) or END.get(a, ""))
            )
        elif a in PREFIX and b in NOUNS and c in END:
            result = PREFIX[a] + NOUNS[b] + END[c]
        elif a in NOUNS and b in NOUNS and c in {"simulator", "tycoon", "manager"}:
            result = NOUNS[a] + NOUNS[b] + END[c]
        elif a == "escape" and b == "from" and c in NOUNS:
            result = "逃离" + NOUNS[c]
    if not result or re.search(r"(.{1,4})\1", result):
        return ""
    return result + suffix
