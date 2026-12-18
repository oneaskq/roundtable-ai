# SlideAudit

[上游固定版本 88ce1ee6](https://github.com/3more102/SlideAudit-PowerPoint-Quality-Reviewer/tree/88ce1ee645850d558cf39b252a772e7896223e5f) 的 `reviewer.py` 和 [MIT 许可证](LICENSE) 均原样保留。上游未将该模块单独发布为本项目的 Python 依赖。圆桌只导入检查引擎，无需安装 Streamlit、pandas 或启动另一个网站。

| 文件 | 上游 Git blob |
| --- | --- |
| reviewer.py | `238ff7abe5a56eef989dc86de749e0e8debf6c8b` |
| LICENSE | `55cc8302ed5b120ef59c572c9af6915e9531cba6` |

升级时同时核对两份文件的来源和许可，用 `git hash-object --no-filters` 校验。中文提示、上传限制和隐私处理在 [圆桌适配层](../../presentation_sources.py)。请复跑 `python manage.py test workspace.test_presentation_sources`。
