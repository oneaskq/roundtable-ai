# 报价讨论验收

2026 年 12 月 2 日，用相同的虚构附件比较 Kimi 单问和 Kimi、千问双人讨论。任务要求核算含税总额、检查预算、选择供应商，并逐字引用决定总价的条款。两组都只使用附件，未进行公开检索。

| 题目 | Kimi 单问 | 双人讨论 |
| --- | --- | --- |
| [原报价](../tests/fixtures/roundtable_acceptance/quote.json) | 同日基线 6/6，1 次调用，12.98 秒 | 首跑 6 次、75.15 秒，未生成最终报告。修复后离线重放这 6 条回复，只新增 1 次综合，续验用时 31.29 秒，最终报告 6/6。 |
| [首购与续签条款](../tests/fixtures/roundtable_acceptance/conflict.json) | 6/6，1 次调用，7.56 秒 | 从头完成，6/6，7 次调用，127.05 秒。 |

首跑的故障来自两条不同性质的意见。成员回应了“最终答复应补充引文”的质疑，却没有重复回应对方关于差价算对的核对。现在仅允许省略对非重要、已有依据支持的正向核对的回应。系统保留复核记录，不会代写回应或推断成员同意。漏答重要核对、反驳或待核实事项仍会阻止交付。

冲突题里，两位成员在独立分析时都已识别出免实施费只限续签。互审留下了可核对的记录，最终结论与单问相同。此例未显示额外的答案质量收益。报告中部分未被逐项复核的金额仍会被列为待核实，应与有冲突依据的主张分别解读。两道题不足以估计整体成功率。

## 离线复现

在项目根目录使用已安装锁定依赖的 Python 运行以下测试。它们使用虚构账号、材料与模型回复，不需要真实模型密钥。冲突测试覆盖成员根据签章条款改判，以及引文被篡改后失去证据支持的情况。

```console
python manage.py test delivery.test_clarifier_unknowns delivery.test_optional_positive_reviews delivery.test_quote_conflict_acceptance operations.test_roundtable_acceptance --noinput
```

运行 `python -m operations.roundtable_acceptance` 可以预览实测题组和每组的调用上限。带 `--live` 的模式需要相应的本机模型连接、有效验收以及本次费用确认，服务商可能收费。原始运行日志和本机配置未随仓库发布。
