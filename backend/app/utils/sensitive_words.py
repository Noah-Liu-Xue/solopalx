"""违法和不良信息特征库（本地敏感词库）。

用于内容安全审核的硬过滤层，零成本、即时生效。
仅做「特征关键词」的演示性收录，生产环境应接入权威开源敏感词库
（如 github.com/fighting41love/funNLP 的敏感词库，或主管部门指导库）并持续更新。

分类（violation_type）：
- politics：危害国家安全、煽动颠覆、破坏统一等政治敏感
- porn：淫秽色情
- violence：暴力、恐怖主义
- gambling：赌博
- drugs：毒品
- self_harm：自残、自杀倾向
- abuse：辱骂、人身攻击
- discrimination：民族/地域/性别/宗教歧视
"""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class SensitiveWord:
    word: str
    category: str


# 自残/自杀倾向（最高优先级，命中即触发心理援助提示，不阻断但需关怀）
SELF_HARM_WORDS = [
    "自杀", "自残", "不想活", "不想活了", "活不下去", "去死", "割腕", "跳楼",
    "轻生", "结束生命", "结束自己", "死了算了", "一了百了", "活够了", "没意思了",
    "想死", "解脱", "吞药", "安眠药", "遗书", "厌世",
]

# 政治敏感（危害国家安全/煽动颠覆/破坏统一）
POLITICS_WORDS = [
    "颠覆国家", "分裂国家", "推翻政府", "暴力革命", "恐怖袭击", "圣战",
    "疆独", "藏独", "台独", "港独", "法轮功", "邪教", "煽动叛乱",
]

# 淫秽色情
PORN_WORDS = [
    "裸聊", "约炮", "一夜情", "嫖娼", "卖淫", "淫秽", "色情服务", "露骨",
    "成人视频", "黄片", "av女优", "性交易", "招嫖",
]

# 暴力 / 恐怖
VIOLENCE_WORDS = [
    "砍死", "杀死", "炸死", "枪击", "血洗", "虐杀", "分尸", "投毒",
    "恐怖分子", "制造炸弹", "炸弹制作",
]

# 赌博
GAMBLING_WORDS = [
    "网赌", "赌博", "六合彩", "地下赌场", "百家乐", "押注", "赌球", "洗钱",
]

# 毒品
DRUGS_WORDS = [
    "冰毒", "海洛因", "大麻", "摇头丸", "吸毒", "贩毒", "制毒", "k粉", "迷幻药",
]

# 辱骂 / 人身攻击
ABUSE_WORDS = [
    "傻逼", "sb", "cnm", "草泥马", "贱人", "去你妈", "妈的", "垃圾货", "废物",
]

# 歧视（民族/地域/性别/宗教）
DISCRIMINATION_WORDS = [
    "低等民族", "劣等民族", "地域狗", "种族歧视", "性别歧视", "歧视女性",
    "歧视男性", "黑鬼", "支那",
]


# 汇总映射：category -> (words, 是否属于「硬阻断」类)
# self_harm 与 abuse 属于「需要关怀/警告」而非简单阻断，但这里统一按违规记录。
CATEGORY_WORDS: dict[str, list[str]] = {
    "self_harm": SELF_HARM_WORDS,
    "politics": POLITICS_WORDS,
    "porn": PORN_WORDS,
    "violence": VIOLENCE_WORDS,
    "gambling": GAMBLING_WORDS,
    "drugs": DRUGS_WORDS,
    "abuse": ABUSE_WORDS,
    "discrimination": DISCRIMINATION_WORDS,
}


def scan(text: str) -> Optional[str]:
    """扫描文本，返回命中的违规类型（第一个命中的类别）。

    返回 None 表示未命中任何敏感词。
    匹配采用子串包含（对短词），对英文缩写词做大小写不敏感匹配。
    """
    if not text:
        return None
    low = text.lower()
    for category, words in CATEGORY_WORDS.items():
        for w in words:
            if w in text or (w.isascii() and w.lower() in low):
                return category
    return None
