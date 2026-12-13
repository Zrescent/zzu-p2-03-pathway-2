---
name: biological_mechanism_pathway
description: 将用户提供的已发表生物学材料整理为有证据定位的非操作性生物机制图或通路图，核对基因、蛋白、家族、复合物、物种、区室及激活、抑制、结合、修饰、转运关系，并交付分层可编辑 SVG、PNG、PDF 和证据记录。不用于推演新机制、设计实验步骤、优化干预、无来源装饰性生物绘图或其他科研绘图。
---

# 生物机制图与通路图

## 范围与触发

仅在材料能够支持图形主张时，将已发表或用户提供的机制证据转换为非操作性图形。保留原文限定、相反证据和未判定项；图的整洁不得优先于证据保真。优先阅读原始研究全文、图注和补充材料，综述只用于定位原始研究或明确标为二级来源。

以下请求不使用本 Skill：推测未证实的机制；提出实验条件、步骤或干预优化；没有材料时补造通路；把示意图当作新发现；与机制证据无关的一般科研绘图。

## 科学约束

- 区分实体层级：基因、蛋白、家族、复合物、小分子及其他类型不得因同名而合并。物种和区室是独立属性，不能从名称猜测。
- 保留原文名称、同义名和来源定位。稳定对象 ID 连接来源片段、关系、图中节点或边及导出检查。
- 仅录入原文明确陈述或直接图示的关系。激活不等于表达量相关，结合不等于激活，转运不等于修饰。
- 不补全“常见”通路，不把不同物种、细胞类型、条件或区室的证据无条件拼接。冲突关系并列保留并加冲突备注；方向不明时标为不确定，不自行定向。
- 合成数据只能用于测试，必须在标题、来源、结果和局限中标记，不能冒充已发表证据。

## 输入发现与第一阶段

运行根目录由 `Path(__file__).resolve().parents[1]` 确定，不能依赖当前工作目录。默认安装位置为 `/skills/weekly-skill`，输入为 `/input`，工作目录为 `/app/work`，交付目录为 `/app/output`；开发自测使用显式替代路径。

先执行：

```bash
python /skills/weekly-skill/scripts/run_case.py prepare --input /input --work /app/work --output /app/output
```

该命令读取 `case.json`、`task.md` 和实际附件，保留原始 `case_id` 与 `output_contract`，复制材料到工作目录，生成哈希清单、可检索文本、证据检查表和抽取模板，并尽早写出 `result.json`。不得凭题名或预设文件名生成机制内容。

检查清单至少包括：原始材料是否齐全；允许编辑范围；禁止改动项；要求的文件、格式、尺寸、语言和命名；来源页码、图号、表号或数据行列；不确定性与人工确认项。逐项解析 `output_contract`，不能只选择其中容易实现的字段。

材料缺失、PDF 无法提取、契约不可解析或依赖不可用时，仍写 `result.json`，区分 `needs_input`、`partial` 和 `failed`，记录已完成的文件及具体缺口。不得将空图报告为成功。

## 证据抽取与规范化

阅读工作副本及任务原文，将人工抽取写入 `/app/work/mechanism.json`。完整字段见 `references/spec-schema.md`。每个实体至少包含 `id`、`name`、`type`；每个关系至少包含 `id`、`source`、`target`、`type`、`evidence_id`。每条证据必须包含 `source_id`、可复查的 `locator` 和支持该关系的 `quote`；PDF 定位至少到页，图表到图号或分图，表格到行列，网页或纯文本到标题或段落。

同名实体若物种、类型或区室不同，仍使用不同 ID，并在显示标签中保留消歧信息。同名、同物种、同类型、同区室而 ID 不同的记录触发冲突，脚本停止渲染；核对原稿后可修正 ID 或给出不丢失原名的唯一显示标签。

关系与视觉编码固定如下，禁止为美观交换端点：

| 原文关系 | 线型 | 有向端点 | 附加标记 |
|---|---|---|---|
| `activation` | 实线 | 实心箭头由 source 指向 target | 无 |
| `inhibition` | 实线 | T 形平头由 source 指向 target | 无 |
| `binding` | 实线 | 两端实心圆，默认无方向 | 无 |
| `modification` | 长虚线 | 空心箭头由 source 指向 target | 标注原文修饰类型 |
| `transport` | 点线 | 实心箭头由 source 指向 target | 跨区室时穿越边界 |

不确定性独立使用琥珀色菱形问号，不把某种生物学关系改画成另一种关系。反馈环用曲线路由并保留方向；分支逐边编号。原文没有给方向时，设置 `directed: false` 和不确定性说明，不使用箭头。修饰、结合等原文未定向时同样处理。

布局按区室分组。节点形状区分基因、蛋白、家族、复合物、小分子和其他实体；物种写入节点副标签，区室写入容器标题。不得仅凭布局邻近暗示额外相互作用。

## 绘制、导出与早期交付

完成规范后执行：

```bash
python /skills/weekly-skill/scripts/run_case.py render --input /input --work /app/work --output /app/output --spec /app/work/mechanism.json --change-summary "初版：仅绘制已定位关系"
```

依赖及安装见 `requirements.txt` 和 `references/operations.md`。脚本先验证规范和证据，再生成分层 SVG；PNG、PDF 必须由该 SVG 实际导出，不得用空白占位文件。SVG 的标题、区室、节点、边、图例和备注分别位于可编辑分组，文本保持可选。图中图例与边线共用同一编码函数。

正常交付至少包含：

- `pathway.svg`、`pathway.png`、`pathway.pdf`；
- `mechanism.json`、`evidence_map.json`、`source_manifest.json`；
- `export_checks.json`、`changes.json`、`result.json`；
- `versions/` 中每次渲染的不可变快照。

`result.json` 必须逐字保留输入的 `case_id` 和原始 `output_contract` 全字段，并记录状态、主结果、实际文件、来源、局限、不确定性、版本、变更、契约逐项完成情况、导出检查和待人工确认事项。路径必须相对输出目录且指向实际文件。

## 修改与复核

修改必须读取起始稿和上一版 `mechanism.json`，在工作副本上变更。每次渲染前自动归档上一版；`changes.json` 记录前后字段、理由、证据、未改内容和回退版本。不得覆盖唯一原稿。用户要求删除某条关系时，只删除指定对象并检查其边、证据映射、图例和备注是否联动。

复核顺序：先核对原文与证据表，再核对实体和关系，最后检查图形。方向检查逐边比较 source、target 和端点标记；同名冲突必须失败而非静默合并。检查分支、反馈环、跨区室方向、不确定性、冲突及未绘制项。

导出检查包括 SVG 可解析及分组存在，PNG 文件头、尺寸和非空像素，PDF 文件头、页数与页面尺寸，三者尺寸对应，文本裁切、节点重叠、边端点和小尺寸可读性。可用 PyMuPDF 栅格化 PDF 再检查；不能用“文件存在”替代科学核对。最终重开输出，记录实际检查、未验证项和失败修复。

## 最小合成示例

`examples/` 提供抽象的 A/B/C 输入，仅演示接口，不含真实机制或预制答案。准备后显式指定规范：

```bash
python /skills/weekly-skill/scripts/run_case.py render --input examples/input --work /tmp/pathway-work --output /tmp/pathway-output --spec examples/mechanism.json --change-summary "合成最小示例"
```

预期得到成功状态、三种格式和证据/导出记录；A 对 B 的激活应在 B 端显示箭头。若删除材料中的证据定位，预期状态不是成功；若交换 A/B 而不更新证据，必须在人工证据复核中判为方向错误。完整自动自测和端点篡改检测见同级开发目录 `checks/`，运行时不依赖该目录。
