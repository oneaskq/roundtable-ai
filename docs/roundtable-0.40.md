# 圆桌 0.40 · 文件制作、改稿与代码检查

这一版本把办公文件纳入同一段对话。可以请一个 AI 直接制作，可以再请其他模型对照要求复核，也可以自己整理内容、一键排版下载。原有决策讨论和代码任务仍可使用。

## 用一份课堂问卷试一遍

登录后新建对话，试试这句话。

> 做一份四页 PPT、Word 报告、Excel 统计表和一份 PDF。图书馆延时开放调查收回 80 份有效问卷，其中 60 人明确支持，其余选项未知。请复算比例、保留人数和合计，指出样本能代表谁，再给出一条可以验证的建议。

1. 核对要发送的资料、输出格式、参与模型和调用上限。只选一个模型时仅发起一次制作请求，系统仍会检查文件。选两个或三个模型时可进行交叉复核。不同模型可能犯同一种错。
2. 在成果卡片下载单个文件，或下载包含成品及文字稿的 ZIP。展开检查记录，核对谁负责起草和复核、是否返修、各文件实际通过了哪些检查。模型看到稿件和检查记录，无法据此判断实际放映画面。
3. 在同一对话追问“把标题改成图书馆调研小结”。核对续改的版本和要输出的格式，再确认。旧版可在「历史文件」找回。
4. 如果已有文字，在回答下点「导出文件」，或在添加材料时粘贴文字并选择导出。修改预览文字后即可下载，不调用模型，也不创建成果版本。Excel 接受一张 Markdown 表、CSV 或制表符分列的数据。

**另一款 AI 已经做好 PPT 时**，上传 PPTX 后点文件名。预览中可按页查看文字、表格、复算和版式提示。点「逐页检查」，补上老师的要求并确认选模。请模型给出页码、原句、依据和改法。例如，60 ÷ 80 等于 75%，只说明这批问卷里有四分之三明确支持。没有抽样依据时，无法推断全校也有 75% 的同学支持。

## 文件能做到哪一步

| 类型 | 制作和回读 | 对已有文件的操作 |
| --- | --- | --- |
| PPTX | 用原生文本框和表格排版，检查顺序、页数、版式及明确百分比等式。 | 在指定可见页替换一处能唯一定位的文字，可另存带版式提示的备注副本。 |
| DOCX | 标题、段落、列表、表格和页码。逐段逐格回读。 | 替换正文或表格内的一处文字。跳过受保护或带修订的文件。 |
| XLSX | 单张工作表，保留学号前导零，数值和百分比使用对应类型。独立读取每个单元格。 | 读取可见单元格和地址。简单工作簿可改一个已有值，保留原类型。含公式、受保护或含复杂对象的工作簿仅供核对。 |
| PDF | 嵌入中文字体，按页回读并核对正文、表格文字的顺序。 | 提取和重排页面，例如 `1,3-5,2`。书签、表单、批注可能丢失。也可以编辑提取的文字并重排成新文件。 |

**编辑 PDF 或 Word 的文字**时，点材料预览里的「编辑文字并重新排版」。核对提取内容，删去多余页码、换行，再选 Word 或 PDF 下载。本操作只用预览中的纯文字，保留井号、星号和题号，不会自动解释成 Markdown。图片、表格结构和原版式不保留。无需调用模型或重传原文件。

**修改 Excel 的占比**时，如果系统从表内数据算出不同结果，会标明工作表、地址、原值和复算值。点「填入建议」后仍可手动调整。核对分母与统计口径，再确认下载。需要检查修改效果时，可以重新上传副本。

修改原稿前点「确认修改并选择原件」。系统校对上传时的 SHA-256，匹配后生成新副本，回读通过才允许下载。一次替换不跨段落或单元格。下载副本不会改动对话里的材料，后续如果要审查副本，请把它作为新材料上传。请保留原件，复杂字体、图形和排版仍需在常用办公软件中确认。

- 上传单份文件最多 2 MiB，提取的正文最多 12,000 字符。PPTX 最多 60 页，跳过隐藏页正文、备注及图片和图表内容。PDF 上传最多 40 页。XLSX 最多 12 张工作表，每张最多 1,500 行、64 列，合计最多 12,000 个单元格。隐藏表和隐藏行列不发给模型，公式仅显示文字。
- 单份原生输出最多 2 MiB。Word、PPT 和 PDF 根据文字和表格制作，暂不抓取外部图片。生成为 Excel 时不写入可执行公式或自动链接。ZIP 中的 CSV 是文字源稿，需要核对数值时优先打开 XLSX。
- 上传材料会保存提取内容、校验值和元数据，原始文件与手工修改副本不存入数据库。AI 任务的已交付文件随成果版本保存。下载时核对所属用户、源稿、长度和文件摘要。删除成果时关联文件随之删除。

## 检查和返修

- 例如“做成四页 PPT，附一份 Excel 统计表”，圆桌会向用户确认两个文件格式并说明页数包含封面。能明确识别页数时，按排版后实际回读的页数检查，超页或缺页会反馈给制作模型。范围、近似页数、另算封面等要求由模型和用户核对。
- PPT 内出现 `60 ÷ 80 = 80%` 这类明确算式时，系统按原数复算并提示所在页。上传文件中只有唯一匹配的算式才会提供替换建议。分子、分母是否来自可靠材料仍需核实。
- 标明人数或票数、占比以及合计的完整表格，只有分项加总等于合计、末行写明 100% 时才会复算。按显示精度核对，允许为凑足 100% 分配舍入尾差。多选、加权、缺少分母的表格会跳过。上传 PPTX 会提示页码和表格位置，单张连续数据表的 XLSX 会标出单元格地址。提示与原文分开保存。
- 对 AI 制作的四种文件，这类表格有明确矛盾时不交付。多模型流程可进行一次返修，再做文件检查和复核。仍未通过会说明原因，能保留的稿件会标为待复核。单模型流程不自动追加调用。
- 代码文件可以在对话里生成、下载或上传检查。Python 会检查编译、未定义名称和局部变量提前引用。JavaScript 与 CSS 会标出语法树错误附近的行号。HTML 只做基础检查。以上检查不会运行上传代码或安装依赖。运行和独立用例验收应以单独的实际执行记录为准。

## 直接采用的开源组件

| 用途 | 上游实现 | 圆桌接入位置 |
| --- | --- | --- |
| 解析稿件 | [markdown-it-py](https://github.com/executablebooks/markdown-it-py) | [文稿解析](../delivery/office/content.py) |
| 演示文稿 | [python-pptx](https://github.com/scanny/python-pptx) 和 [SlideAudit 固定版本及许可](../workspace/vendor/slideaudit/README.md) | [制作](../delivery/office/slides.py)、[逐页检查和备注](../workspace/presentation_sources.py) |
| Word | [python-docx](https://github.com/python-openxml/python-docx) | [排版与回读](../delivery/office/word.py)、[改稿副本](../workspace/revised_copies.py) |
| Excel | [XlsxWriter](https://github.com/jmcnamara/XlsxWriter) 和 [openpyxl](https://openpyxl.readthedocs.io/en/stable/) | [写入与独立回读](../delivery/office/spreadsheet.py)、[上传提取](../workspace/spreadsheet_sources.py) |
| PDF | [ReportLab](https://docs.reportlab.com/reportlab/userguide/)、[pypdfium2](https://github.com/pypdfium2-team/pypdfium2) 和 [Noto Sans SC 字体与许可](../delivery/office/fonts/README.md) | [生成与回读](../delivery/office/pdf.py)、[提取与页面副本](../workspace/visual_sources.py) |
| 代码 | [Pyflakes](https://github.com/PyCQA/pyflakes)、[Tree-sitter Python 绑定](https://github.com/tree-sitter/py-tree-sitter)、[JavaScript](https://github.com/tree-sitter/tree-sitter-javascript) 和 [CSS](https://github.com/tree-sitter/tree-sitter-css) 语法包 | [静态检查](../delivery/code_checks.py) |
| Windows 本机可选 | [OfficeCLI v1.0.165](https://github.com/iOfficeAI/OfficeCLI/releases/tag/v1.0.165) | [本机适配器](../workspace/officecli.py) |

### 启动与更新

Windows 本机双击 [打开圆桌.cmd](../打开圆桌.cmd)。沿用项目的 Python 3.14.10 及以上 3.14.x 和 OpenSSL 3.5.9 及以上 3.5.x 要求。启动器会核对 [依赖锁](../requirements.lock)，缺失或版本不同时自动安装，首次安装需要联网。启动时应用 [0016 成果文件迁移](../workspace/migrations/0016_artifact_output.py)。如果旧版进程仍在运行，请先保存工作并按启动器提示重启。

服务器沿用 [生产依赖](../requirements-production.txt)，确认使用同一份依赖锁、字体文件和版本代码。按现有发布流程备份、执行迁移、收集静态资源，同步更新网页和任务进程。文件排版不要求安装桌面版 Office。本机和服务器分开更新，当前线上版本可在[网站健康检查](https://yuanzhuo-ai.com/health/)中查看。

OfficeCLI 可选，仅 Windows 本机开发模式、直接回环请求、用户确认的特定 PPT 等式修改会调用。普通修改和服务器使用 python-pptx。需要时将 [官方 Windows x64 版本](https://github.com/iOfficeAI/OfficeCLI/releases/download/v1.0.165/officecli-win-x64.exe) 放在 `.runtime/officecli/1.0.165/officecli.exe`。适配器执行前核对 SHA-256 为 `cd983991c456c820fc85121dabcf4694d58a86a627821cbdde3b4c5452688ed5`。二进制不随代码分发，可用 `ROUNDTABLE_LOCAL_OFFICECLI=0` 关闭。子进程使用临时副本和受限环境变量，有超时限制，未做操作系统级沙箱隔离。参见[上游威胁模型](https://github.com/iOfficeAI/OfficeCLI/blob/v1.0.165/.oss-scanner/threat_model.md)。

### 验收

后端使用隔离测试数据库。可执行 `.venv314\Scripts\python.exe manage.py test delivery.test_office_exports workspace.test_office_copies workspace.test_presentation_sources delivery.test_file_team_views`。浏览器验收见 [connected.cjs](../tests/browser/connected.cjs) 和 [模型测试数据](../tests/browser/django_fixture.py)。

本次课堂样例采用模拟问卷和预设模型回复，实际运行网页、文件处理、检查、返修流程和下载。另用桌面 Word、Excel、PowerPoint 检查下载样例。它验证文件和流程，不能代表真实模型的纠错率、线上可用性或发布状态。
