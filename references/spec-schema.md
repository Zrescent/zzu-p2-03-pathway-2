# mechanism.json 规范

## 文档级字段

- `title`：非空字符串，只概括材料支持的机制。
- `synthetic`：布尔值。合成测试必须为 `true`，且所有证据的 `source_type` 必须为 `synthetic`。
- `compartments`：区室数组。每项含唯一 `id` 和 `label`。无区室信息时留空，脚本显示“Compartment not stated”，不推测区室。
- `entities`、`relations`、`evidence`：非空数组。空关系不得作为成功图交付。
- `limitations`、`notes`：字符串数组，进入图下注记与 `result.json`。
- `changes`：人工声明的修改对象、前后内容、理由和证据；运行器另外保存 JSON diff 和版本快照。
- `contract_confirmations`：人工核对 `output_contract` 叶字段的记录，每项含 `path`、`evidence`，可含 `note`。不能用它跳过科学验证。

## 实体

| 字段 | 必需 | 规则 |
|---|---|---|
| `id` | 是 | 稳定且唯一，不随显示名改动 |
| `name` | 是 | 原文名称，保留大小写和符号 |
| `type` | 是 | `gene`、`protein`、`family`、`complex`、`small_molecule`、`other` |
| `species` | 否 | 原文物种；未知留空，不从基因名推断 |
| `compartment` | 否 | 已声明的区室 ID；未知留空 |
| `synonyms` | 否 | 原文同义名字符串数组，不用同义名合并不同层级实体 |
| `display_label` | 否 | 仅用于消歧或适应版面，原名仍保留在 `name` |

同名、同类型、同物种、同区室的多个 ID 会被拒绝。不同层级或物种仍须使用不同 ID，并用不丢失原名的显示标签消除图中歧义。家族成员不能因同属一个家族而自动获得家族间关系。

## 关系

| 字段 | 必需 | 规则 |
|---|---|---|
| `id` | 是 | 稳定且唯一，对应 SVG 的 `edge-<id>` |
| `type` | 是 | `activation`、`inhibition`、`binding`、`modification`、`transport` |
| `source`、`target` | 是 | 已定义实体 ID；方向从原文抽取，不能为布局反转 |
| `evidence_ids` | 是 | 至少一个已定义证据 ID；兼容单个 `evidence_id` |
| `directed` | 否 | 除结合默认 `false` 外，其余默认 `true`；原文方向不明必须设为 `false` |
| `uncertain` | 否 | 布尔值；为真时显示独立问号菱形 |
| `uncertainty_note` | 建议 | 说明何种解释或方向不确定 |
| `modification` | 条件必需 | 修饰关系的原文修饰名，如 phosphorylation；未知留空 |
| `feedback` | 否 | 仅原文明确反馈时设为 `true`，自反馈环也必须设置 |
| `conflict_note` | 否 | 记录相反证据及各自条件，不删除不利结果 |
| `qualifier`、`conditions` | 否 | 保留细胞类型、处理条件和原文限定，不补造实验参数 |

相互冲突的关系使用不同关系 ID 和各自证据并列录入。不要用多数投票替代原始材料判断。

## 证据

每项字段如下：

- `id`：稳定唯一 ID。
- `source_id`：准备阶段 `source_manifest.json` 中的 `SRCnnn`。
- `locator`：PDF 页码、原图/分图号、表格行列或文本段落。只写“全文”不足以定位。
- `quote`：直接支持该实体或关系的原文短句；不得把抽取者改写冒充引文。
- `source_type`：`primary`、`secondary`、`synthetic` 或 `user_provided`。
- `bibliographic`、`doi`、`url`：仅在材料明确提供时填写，未知留空。
- `notes`：证据限制、物种或条件差异、图表解读说明。

`evidence_map.json` 将每个关系连接到证据、原始文件和 SHA-256。脚本验证引用完整性、SVG 方向和文件结构，但不能代替阅读者判断引文是否真的支持关系。

## 最小结构

```json
{
  "title": "Synthetic A activates B",
  "synthetic": true,
  "compartments": [{"id": "C1", "label": "Synthetic compartment"}],
  "entities": [
    {"id": "A", "name": "A", "type": "protein", "species": "Synthetic species", "compartment": "C1"},
    {"id": "B", "name": "B", "type": "protein", "species": "Synthetic species", "compartment": "C1"}
  ],
  "relations": [
    {"id": "R1", "type": "activation", "source": "A", "target": "B", "evidence_ids": ["E1"]}
  ],
  "evidence": [
    {"id": "E1", "source_id": "SRC001", "locator": "Paragraph 1", "quote": "A activates B.", "source_type": "synthetic"}
  ],
  "limitations": ["Synthetic interface test only."]
}
```
