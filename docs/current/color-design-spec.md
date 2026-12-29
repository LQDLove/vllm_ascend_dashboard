# 看板色彩设计规范（Ascend Tech 色系）

> 本规范定义 vLLM Ascend Dashboard 前端色彩系统的单一数据源、分层语义、对比度红线、KPI 用色克制原则及图表/流程阶段配色约定。
> 所有新增或修改的页面、组件与图表必须消费本规范定义的 CSS Token 或 `useChartPalette()` / `useChartTheme()`，禁止在业务代码中散落硬编码色值。

## 1. 设计理念与单一数据源

以左上角 `vLLM × Ascend` 品牌基因为主轴，采用 **昇腾科技色系（Ascend Tech：品牌蓝 × 昇腾红）**：
- **品牌交互蓝**（`#1668DC` / Dark `#5DA0FF`）作为主交互、选中态与推进中流程基调；
- **昇腾红**（`#E02E3D` / Dark `#FB6473`）作为全局唯一强警报焦点色，专职失败、阻断与严重积压；
- **三层语义分离**：严格拆分 **Fill（图形填充层）**、**Ink（正文墨水层）** 与 **Surface/Border（柔和浅底层）**，避免将高暗度小字对比色直接拿来画进度条或图表而产生发闷、偏脏观感。

| 职责 | 单一数据源文件 |
| :--- | :--- |
| CSS 全局 Token（Light / `realDark`） | `frontend/src/stripe-design.css` |
| Ant Design 主题与动态主题色预设 | `frontend/src/components/appearance.ts`、`frontend/index.html` |
| 全局 Tag / Tabs / 控件语义绑定 | `frontend/src/index.css`、`frontend/src/components/common.css` |
| Canvas / SVG 图表色板（ECharts / Recharts） | `frontend/src/utils/chartPalette.ts`、`frontend/src/components/charts/chartTheme.ts` |

## 2. 三层语义 Token 规范（WCAG 2.1 校验）

遵循 Modern Web Guidance 色彩可访问性准则：
- **Fill 填充层（`--*-fill`）**：用于进度条、堆叠条、圆点、状态图标、图表图形及大号告警数值（≥ 24px 粗体）。在浅色卡片底 `#FFFFFF` 上满足 **WCAG 1.4.11 ≥ 3.0:1**。
- **Ink 墨水层（`--*-ink` / `--*-text`）**：用于 12–14px 正文、Tag 文本、内联状态强调文字与链接。在卡片底与浅色 Tag 底上均满足 **WCAG 1.4.3 ≥ 4.5:1**。
- **Surface / Border 柔和提示层**：用于告警卡片底色、Tag 背景、Alert 提示条，低饱和轻量衬托，不抢内容焦点。

### 2.1 浅色主题（Light，卡片底 `#FFFFFF`）

| 语义角色 | Fill Token（图形/条/大字） | Fill 对比度 | Ink Token（小字/Tag） | Ink 对比度（于浅底） | Surface / Border |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Brand（主交互）** | `--brand-600: #1668dc` | 5.19:1 | `--brand-700: #0f4fb0`（`oklab` 派生） | 6.92:1 | `--brand-50` / `--brand-200` |
| **Info（进行中/信息）** | `--info-fill: #1496e6` | 3.21:1 | `--info-ink: #0369a1` | 5.52:1 | `#eff8ff` / `#bae0ff` |
| **Success（通过/健康）** | `--success-fill: #0e9f64` | 3.41:1 | `--success-ink: #0a784b` | 5.24:1 | `#ecfdf4` / `#b3ecd2` |
| **Warning（提醒/偏低）** | `--warning-fill: #d97b00` | 3.10:1 | `--warning-ink: #a65300` | 5.15:1 | `#fff8eb` / `#fad89e` |
| **Danger（失败/阻塞）** | `--danger-fill: #e02e3d` | 4.54:1 | `--danger-ink: #b91c2b` | 5.86:1 | `#fff1f2` / `#fecdd3` |
| **Merged（已合并/归档）** | `--merged-fill: #4f6bed` | 4.51:1 | `--merged-ink: #374fc4` | 7.05:1 | `#eef2ff` / `#c7d2fe` |
| **Neutral（待处理/关闭）** | `--neutral-fill: #64748b` | 4.76:1 | `--text-secondary: #415575` | 7.62:1 | `#f7f9fc` / `#e2e9f2` |

### 2.2 暗色主题（`realDark`，卡片底 `#192538`）

| 语义角色 | Fill Token | Fill 对比度 | Ink Token | Surface / Border |
| :--- | :--- | :--- | :--- | :--- |
| **Brand** | `--brand-600`（派生 `#5da0ff`） | 5.82:1 | `--brand-700`（派生 `#93c5fd`） | `--brand-50` / `--brand-200` |
| **Info** | `--info-fill: #38bdf8` | 7.19:1 | `--info-ink: #7dd3fc` | `rgba(22,104,220,0.18)` / `rgba(93,160,255,0.34)` |
| **Success** | `--success-fill: #34d399` | 8.01:1 | `--success-ink: #6ee7b7` | `rgba(52,211,153,0.14)` / `rgba(52,211,153,0.30)` |
| **Warning** | `--warning-fill: #fbbf24` | 9.23:1 | `--warning-ink: #fcd34d` | `rgba(251,191,36,0.14)` / `rgba(251,191,36,0.30)` |
| **Danger** | `--danger-fill: #fb6473` | 5.26:1 | `--danger-ink: #fda4af` | `rgba(224,46,61,0.18)` / `rgba(251,100,115,0.34)` |
| **Merged** | `--merged-fill: #7c9bff` | 5.86:1 | `--merged-ink: #a5bcff` | `rgba(124,155,255,0.16)` / `rgba(124,155,255,0.34)` |
| **Neutral** | `--neutral-fill: #94a3b8` | 5.75:1 | `--text-secondary: #c1cfe5` | `#202f46` / `rgba(255,255,255,0.11)` |

> 兼容别名：`--status-success` / `--status-warning` / `--status-danger` 映射到 Fill 层（保证既有进度条、图表和图标自动获得清透填充色）；`--success-text` / `--warning-text` / `--danger-text` / `--info-text` 映射到 Ink 层（保证小字与 Tag 文本高对比清晰可读）。

## 3. KPI 用色克制规范（杜绝“红绿灯效应”）

1. **常规计数与耗时类 KPI（如开启 PR、已合并、已关闭、草稿、平均耗时）**：
   - 使用 `.ws-kpi-item--quiet`（数值颜色统一采用 `--text-primary`），仅由小圆点（`.ws-kpi-dot`）和微图标表达语义分类。
2. **健康阈值与异常告警类 KPI（如积压指数超阈、合并率偏低、失败用例数 > 0）**：
   - 数值允许使用对应的 `--danger-fill` / `--warning-fill` / `--success-fill`，让运维人员一眼锁定需要行动的风险项。
3. **禁止仅用颜色传达状态**（WCAG 1.4.1）：
   - 所有状态标签、异常提示、告警卡片均须配合文字、数字或图标，并在 `@media (forced-colors: active)` 下保持边框/轮廓可见。

## 4. 流程阶段与多序列图表规范

### 4.1 PR 流水线阶段色族映射

同属一类业务语义的阶段归并至同一色族，禁止混入突兀高饱和荧光紫（如旧 `#7a5af8`）：
- **中性灰阶（初始/终态关闭）**：`已提交`（`--neutral-fill`）、`已关闭`（`--text-secondary`）
- **蓝青推进家族**：`评审中`（`--info-fill`）、`已通过`（`#0d9488` / `#2dd4bf`）、`合并中`（`--brand-600`）、`已合并`（`--merged-fill`）
- **进行中提醒**：`CI 运行中`（`--warning-fill`）
- **通过**：`CI 通过`（`--success-fill`）
- **异常阻塞**：`CI 失败`（`--danger-fill` + `--danger-surface` 淡红告警底）

### 4.2 图表多序列色板（统一有序）

`chartPalette.ts` 与 `chartTheme.ts` 共享同一套分类序列（第 1 序列跟随用户品牌主色）：
- **Light**：`['#1668dc', '#0d9488', '#4f6bed', '#d97b00', '#e02e3d', '#1496e6', '#64748b']`
- **Dark**：`['#5da0ff', '#2dd4bf', '#7c9bff', '#fbbf24', '#fb6473', '#38bdf8', '#94a3b8']`

## 5. 动态混色与主题色规则

- 动态派生阶梯色优先使用 `color-mix(in oklab, ...)`（禁止与中性白/黑混色时使用 `in oklch`，规避 Chromium 低彩度色相漂移偏粉问题）。
- `info` 语义蓝与用户自选主题色（[appearance.ts](../../frontend/src/components/appearance.ts) 的 6 个预设）严格解耦，确保用户切换到「昇腾红」或「琥珀金」主题时，运行中/信息类提示不会被误读为错误或告警。
- 修改主题色预设值时，必须在 `appearance.ts` 与 `frontend/index.html` 的首屏脚本中同步维护旧色值迁移映射，避免老用户 `localStorage` 偏好失效。
