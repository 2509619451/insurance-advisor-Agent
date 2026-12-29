import re

from .service import ProfilePatch, ProfileService


def parse_patch(text: str) -> ProfilePatch:
    fields = {}
    for part in re.split(r"[，,。；;]", text):
        part = part.strip()
        if match := re.fullmatch(r"(?:我|本人)?(?:今年)?(\d{1,3})岁", part):
            key, value = "age", int(match[1])
        elif match := re.fullmatch(r"(?:我的?)?(?:每年|年)(?:保费)?预算(?:为|是)?(\d{1,9})(万)?元?", part):
            key, value = "annual_budget", int(match[1]) * (10000 if match[2] else 1)
        elif match := re.fullmatch(r"(?:我)?(有|无|没有)社保", part):
            key, value = "has_social_insurance", match[1] == "有"
        elif match := re.fullmatch(r"(?:我)?(?:重点)?关注(.+)", part):
            key, value = "interests", match[1].split("、")
        else:
            raise ValueError
        if key in fields:
            raise ValueError
        fields[key] = value
    return ProfilePatch.model_validate(fields)


async def handle_command(service: ProfileService, user_id: int, message: str) -> str | None:
    text = message.strip().rstrip("。！!")
    if text.rstrip("？?") in {"查看我的画像", "查看我的长期记忆", "你记得我什么"}:
        profile = await service.read(user_id)
        return profile.describe() or "暂未保存长期画像。"
    if text in {"清除我的画像", "清除我的长期记忆", "忘记我的画像"}:
        await service.clear(user_id)
        return "已清除长期画像，历史聊天和已保存方案仍保留。"
    if match := re.fullmatch(r"请?(?:帮我)?记住[：:，,\s]*(.*)", text, re.S):
        try:
            patch = parse_patch(match[1])
        except ValueError:
            return "本次未保存。请按示例填写，可只写其中一项：记住我30岁，年预算5000元，有社保，关注医疗险、重疾险。"
        profile = await service.update(user_id, patch)
        return "已更新长期画像：" + profile.describe() + "。"
    return None
