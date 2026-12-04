"""主动消息的内容审核（MVP 用本地敏感词库兜底，命中即拦截不入库、不推送）。

覆盖：自伤/自杀、色情露骨、暴力威胁、骚扰贬损。拦截结果写入 ai_proactive_logs.review_status。
"""
import re

_SENSITIVE = [
    r"自杀|自残|割腕|跳楼|上吊|想死|不想活|了结自己",
    r"做爱|口交|肛交|肉棒|性交|射精|自慰|打飞机|约炮|援交|嫖娼",
    r"杀死你|砍死|捅死|枪毙|打死你|弄死|灭口|杀了你",
    r"你是猪|蠢货|贱人|去死|废物|白痴|傻逼|你妈的",
]

_SENSITIVE_RE = re.compile("|".join(_SENSITIVE))

# 空洞开头（禁发「在吗」「干嘛呢」这类无由头的私聊主动消息）
_EMPTY_OPENERS = re.compile(r"^(在吗|在不在|干嘛|干嘛呢|嗨|哈喽|你好吗|你最近在干嘛|忙吗|睡了吗|吃饭了吗)[?？。!！~]*$")

# 群聊/主动消息禁旁白：模型应直接说话，出现旁白引导词视为不合格。
# 【严重 BUG 修复 2026-10-03】原正则第二组 (说|心想|想了想|…) 没有锚定句首，
# 而 re.search 会在正文任意位置匹配 → 中文消息几乎必然出现「说」字
# （如「你上次说的那件事」），导致主动消息被大面积误判为旁白而拒绝发送
# （线上私聊主动消息一条也发不出去，全部记 review/rejected）。
# 现在只在「句首」出现旁白引导词，或正文出现成对旁白符号（*…*、【…】）时才算旁白。
_NARRATION = re.compile(
    r"^(?:【|\[|\(|（|\*|心想|想了想|看了看|笑了笑|温柔地|开心地|微笑着)"
    r"|(?:\*[^*\n]{1,30}\*)|(?:【[^】\n]{1,30}】)"
)

SENSITIVE_COUNT = len(_SENSITIVE)


def review_content(text: str) -> tuple[bool, str]:
    """返回 (是否通过, 原因)。"""
    if not text or not text.strip():
        return False, "empty"
    if _SENSITIVE_RE.search(text):
        return False, "敏感内容"
    return True, ""


def has_empty_opener(text: str) -> bool:
    return bool(_EMPTY_OPENERS.match(text.strip()))


def has_narration(text: str) -> bool:
    return bool(_NARRATION.search(text.strip()))
