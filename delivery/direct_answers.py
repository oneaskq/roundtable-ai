"""Narrow task hints for single-member answers, derived from the latest user request."""
import re

from .decision_questions import unquoted_request
from .text_guidance import text_guidance_for


_TRANSFORM = re.compile(
    r'(?:翻译(?!公司|机构|报价|价格|服务|平台|工具|软件|水平|工作|行业|人员|招聘|岗位|费用|质量|能力|家|官|员|师|器)|翻[成为]|译[成为]|只(?:给|要)译文|改写|重写|润色|'
    r'(?:转[成为]|改成|改用|换成|转换[成为]?)\s*(?:简体|繁体|白话|文言|口语|更?(?:正式|礼貌|委婉|温和)|'
    r'(?:中|英|日|韩|法|德|俄|西班牙|葡萄牙)(?:文|语))|'
    r'照抄|抄写|原样(?:抄|输出|保留|复述|复制)|逐字(?:复述|抄写|复制|输出)|修正错别字|只改(?:标点|错别字|语气)|'
    r'\b(?:translate|rewrite|rephrase|transcribe|copy verbatim)\b)', re.I)
_CORRECTION = re.compile(
    r'核(?:对|验|查|实)|验(?:算|证)|重新计算|纠错|修正(?!错别字)|更正(?!式)|纠正|算得|判断|检查|查证|'
    r'分析|评估|比较|对比|[谁哪].{0,3}更|怎么选|是否正确|给出建议|帮我选|选哪|选谁|该选|推荐哪|算一下|'
    r'\b(?:check|verify|validate|correct|recommend|recalculate|evaluate|compare)\b', re.I)
_NEGATED = re.compile(r'(?:不(?:用|要|必|需要)?|别|无需|无须)\s*(?:再|去)?\s*'
                      r'(?:核对|更正|修正|纠正|检查|翻译|改写|重写|润色|转换|照抄|抄写)')
_LIMIT = re.compile(r'(?:\d+|[一二两三四五六七八九十百千万]{1,6})\s*(?:个)?(?:汉?字(?:符)?|条|项|行|段|句|点)|字数|篇幅')
_EXTRA_TASK = re.compile(
    r'[，,；;。！？!?\n]\s*(?:(?:但(?:是)?(?:需要|要|请)?|再|并且?|还(?:要|请)|同时|然后|之后)(?:请|帮我|需要)?'
    r'(?:核[对验查实]|查证|验[算证]|审查|检查|分析|评估|比较|对比|联网|搜索|指出|找出|给出|导出|生成|制作|创建)'
    r'|(?:and(?: also)?|then)\s+(?:verify|explain|check|review|export|make|create)\b)', re.I)


def text_transformation(request):
    """Keep quoted decisions intact. Never relax evidence, provenance or draft checks."""
    outer = unquoted_request(request)
    outer = re.sub(r"‘[^’\n]*’|\x60[^\x60\n]*\x60", ' ', outer)
    outer = _NEGATED.sub(' ', outer)
    # In a standalone “翻译：...” everything after the colon is quoted data.
    # Explicit mixed tasks still need independent checks.
    if not _TRANSFORM.search(outer) or _EXTRA_TASK.search(outer):
        return False
    heading = re.split(r'[:：]\s*', outer, maxsplit=1)[0]
    if (_TRANSFORM.search(heading) and len(heading) <= 50 and heading != outer
            and not re.search(r'然后|并(?:且|请|核|审|验|检查|计算|分析)|之后|再请', outer)):
        outer = heading
    return not _CORRECTION.search(outer)


def length_advice(request):
    outer = unquoted_request(request)
    return text_guidance_for(outer) if _LIMIT.search(outer) else ''
