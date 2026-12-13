# 运行与导出

## 环境

Python 3.10 或更高版本。真实 PNG/PDF 导出使用 CairoSVG，重开 PDF、检查文字与像素使用 PyMuPDF。PDF 文本提取优先使用 PyMuPDF，未安装时尝试系统 `pdftotext`；两者都不可用时状态为 `text_extraction_unavailable`，不能声称已读全文。

在允许安装依赖的评测环境中：

```bash
python -m pip install -r /skills/weekly-skill/requirements.txt
```

不安装依赖也可执行 `prepare` 和读取纯文本材料，但 `render` 会因缺少真实导出器而失败并保留 `result.json`。不要把其他绘图库生成的同名空文件当作替代。

CairoSVG 使用系统字体。正式交付前检查中文字体替换和 PDF 字体列表；材料含有罕见符号时优先在 SVG 中保留 Unicode 原文，不擅自换成近似字符。

## 完整调用

```bash
python /skills/weekly-skill/scripts/run_case.py prepare \
  --input /input --work /app/work --output /app/output

# 阅读 /app/work/task.md、sources/、text/ 和 evidence_checklist.md，
# 按 references/spec-schema.md 写入 /app/work/mechanism.json。

python /skills/weekly-skill/scripts/run_case.py render \
  --input /input --work /app/work --output /app/output \
  --spec /app/work/mechanism.json \
  --change-summary "初版：绘制已定位关系"

python /skills/weekly-skill/scripts/run_case.py audit --output /app/output
```

`render` 的退出码：0 为自动检查通过；1 为导出复核失败；2 为输入或规范可修正错误；3 为运行或导出错误。`prepare` 找到材料时写 `partial` 状态，表示等待证据抽取，而非已完成图件。

## 修改与回退

从最新 `mechanism.json` 复制到工作规范，修改目标字段并填写 `changes` 和新的 `--change-summary`。再次调用 `render`，上一版保留在 `versions/vNNN/`。工作目录的 `source_versions/` 按内容哈希保留每次来源快照，`source_manifest.json` 记录其路径。不要直接覆盖历史快照。回退时把指定历史 `mechanism.json` 复制为新的工作规范并生成新版本，保留完整变更链。

## 输出检查

`export_checks.json` 自动记录：SVG 图层、可选取文本数、实体与关系 ID、逐边 source/target、几何路径、端点标记、节点重叠、文件哈希、PNG 签名和尺寸、非空像素、PDF 页数、页面尺寸、可提取文字及字体。人工仍须检查引文支持、方向、反馈、分支、限定词、小尺寸可读性、裁切和字体替换。

## 局限

自动布局适合中小规模机制图；大量节点、密集跨区室边或复杂嵌套区室需要人工调整规范拆分视图，不能为减少交叉而删除关系。脚本不做 OCR，不从图像猜测文字，不自动抽取自然语言关系，不访问网络，不推断新机制。输出契约中无法机器验证的字段保留为 `review_required`。
