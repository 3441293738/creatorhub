# CreatorHub UI 与动效设计规范（Apple HIG + Liquid Glass）

本文档是 CreatorHub Web 工作台的视觉、材质、交互与动效唯一规范源。后续所有页面优化、组件新增与交互打磨均需遵循本规范，保证全站呈现一致的 **iOS / macOS Liquid Glass** 原生质感。

---

## 1. 技术栈与文件边界（必须遵守）

CreatorHub 前端为 **零 CDN 原生模块化 CSS + Vanilla JS + React 19 + Radix UI + esbuild**：

- **可编辑源码**：
  - `app/web/appearance.css`：浅色/深色与 11 平台主题色 Semantic Tokens、玻璃材质变量。
  - `app/web/workbench.css`：工作台核心视觉、组件样式、动效曲线与各面板精修。
  - `frontend/styles/base.css`：基础壳层与矩阵模块基础样式（由 `build.mjs` 内联进 `app/web/index.html`）。
  - `frontend/agent.css` / `frontend/agent*.jsx`：全局 AI 助手浮窗样式与逻辑。
  - `frontend/ui/motion.js` / `frontend/ui/primitives.jsx`：Web Animations API 动效原语与 Radix UI 封装。
  - `frontend/matrix/*.jsx`、`frontend/html/*.html`、`frontend/app/*.js`、`frontend/workbench.jsx`。
- **禁止直接手改构建产物**：`app/web/index.html`、`app/web/app.js`、`app/web/agent.css`、`app/web/workbench.js`。
- **严禁引入** Tailwind CDN、外部字体 CDN 或重型第三方动画库（如 Framer Motion / GSAP）。
- **改动验证**：修改源码后运行 `npm run build:ui`，并用 esbuild 校验 `workbench.css` / `agent.css` 0 警告；如需桌面端打包同步跑 `npm run build:desktop`。遵守 `AGENTS.md` / `GEMINI.md` 中的 No Tests Policy，不创建任何测试文件。

---

## 2. 核心设计原则（保留多平台品牌色 + iOS 质感）

### 2.1 色彩与多平台品牌隔离
- **保留多平台品牌主色**：抖音红、小红书暖红、快手橙、视频号绿、B 站蓝等均通过 `appearance.css` 的 `--acc` / `--acc-solid` / `--acc-soft` / `--acc-ring` / `--brand` 驱动，**严禁硬编码 Apple 蓝覆盖平台色**。
- **中性背景承载内容**：
  - 浅色画布：`#f5f5f7`（`--bg`）衬托 `#ffffff`（`--surface` / `--surface-card`）。
  - 深色画布：深邃暗底（`#090b10`）衬托克制提亮的卡片表面，**靠表面亮度阶梯 + 顶部 1px 镜面高光（`--glass-rim` / `--glass-specular`）分层，而非高对比灰边框**。
- **降噪边框规范（去“框套框”）**：
  - 主容器与子卡片边框使用低对比半透明细线：
    - 浅色：`color-mix(in srgb, var(--line) 46%, transparent)`
    - 深色：`rgba(255, 255, 255, .075)`（悬停 `color-mix(in srgb, var(--acc) 32%, rgba(255, 255, 255, .12))`）
  - 内嵌子区使用柔和填充层：浅色 `rgba(118, 118, 128, .055)`，深色 `rgba(255, 255, 255, .038)`。

### 2.2 排版与数字节奏
- **系统字体栈**：`-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Segoe UI Variable", "Segoe UI", "Microsoft YaHei", system-ui, sans-serif`。
- **标题收紧字距**：大标题/KPI 数值使用 `letter-spacing: -.02em ~ -.03em`，增强 Apple 排版紧致感。
- **强制等宽数字**：所有 KPI、粉丝数、任务计数、徽章数字、时间戳必须设置 `font-variant-numeric: tabular-nums`。
- **字号下限**：正文 `13–14px`，辅助说明不低于 `11.5–12px`；移动端表单输入框 `font-size: 16px` 防 iOS Safari 自动缩放。

### 2.3 Liquid Glass 材质与层级规范
- **仅对悬浮/导航/浮窗使用真玻璃模糊**（不要给每个普通表格行或子卡片乱加 `backdrop-filter` 拖慢渲染）：
  - 顶栏、侧栏、命令面板、下拉菜单、AI 助手浮窗、Toast、悬浮操作条：`backdrop-filter: blur(20px~30px) saturate(180%~195%)` + `border: 1px solid var(--glass-border)` + `inset 0 1px 0 var(--glass-rim)` 顶部镜面高光。
- **连续大圆角体系**：
  - 浮窗/大模态框：`22px–26px`
  - 页面主卡片 / Bento KPI 卡：`20px–22px`
  - 子卡片 / Inset Grouped 容器：`16px`
  - 工具按钮 / 胶囊徽章 / 搜索胶囊：`999px`（胶囊）或 `10px–12px`（表单控件）。

### 2.4 原生结构模式（反“后台模板味”）
- **Inset Grouped 分组列表**：多个同类操作入口、排期条目、历史记录、设置开关组，统一收进**一个连续圆角容器**，行间用 `0.5px–1px` **缩进细线**（`::after`，与文字左对齐而非贯通全宽）分隔，避免每行独立套边框盒子。
- **iOS 风格搜索与表单控件**：
  - 搜索框优先采用柔和微填充底 + 极淡描边（避免厚黑边框 `--control-line`），聚焦时过渡到 `--surface` + `0 0 0 3px var(--acc-ring)` 柔和光环。
  - 开关控件统一为 `44×26px` 胶囊滑块 + 弹簧滑珠；单选/视图切换统一为 Segmented Control 胶囊槽 + FLIP 滑动白/玻璃指示块。
- **禁止装饰性硬彩条**：KPI 卡与主卡片不加顶部 2px 彩色硬边条（如旧版 `.stat::after`），改用柔和色底 Squircle 图标 + 镜面高光。
- **悬浮窗空间礼仪**：桌面端浮窗（如 `#agent-dialog`）顶部与吸顶顶栏（`--header-h`）保持清晰间距，不压住顶部导航；首屏核心操作（如空态快捷建议胶囊）必须在常见桌面高度（≥ 768px）下无需滚动直接可见。

---

## 3. 动效与交互物理规范（借鉴 WWDC Fluid Interfaces / emilkowalski apple-design）

### 3.1 统一曲线 Tokens（定义于 `app/web/workbench.css` 与 `frontend/ui/motion.js`）
- `--spring-sheet: cubic-bezier(.32, .72, 0, 1)`：主流体曲线，用于浮窗展开、抽屉滑入、面板切页、卡片悬停抬起、图片缓缩放、FLIP 滑块（`260ms–380ms`）。
- `--spring-pop: cubic-bezier(.22, 1.14, .36, 1)`：轻弹性曲线，用于下拉菜单、顶部 Toast 弹入、悬浮提示胶囊、图标反馈（`200ms–320ms`）。
- 退场统一快而干脆：`140ms–180ms cubic-bezier(.4, 0, 1, 1)`，绝不拖泥带水。

### 3.2 物理方向与触感铁律
- **即时按压响应（Instant Feedback）**：所有可点击按钮、卡片、列表行在 `:active` 即刻触发缩放反馈（按钮 `scale(.95–.972)`、卡片 `scale(.98)`、整行 `scale(.992)`），不等待释放。
- **原点一致（Transform Origin）**：
  - 右下角发射的浮窗（如 `#agent-dialog`）必须以右下角发射按钮为原点展开与回收，且支持随时中断重开（`data-state="open" | "closing"` + `inert` + 超时兜底，绝不单靠 `animationend`）。
  - 下拉菜单使用 `var(--radix-dropdown-menu-content-transform-origin)`。
  - 顶部固定 Toast（`#toasts`）必须从上方微降进入、向上微收退出，不可反向从下往上飘。
- **只动画合成层属性**：动效仅驱动 `transform` 与 `opacity`，**严禁过渡 `width` / `height` / `top` / `left`** 触发布局重排；滑动指示器统一通过 `frontend/ui/motion.js` 的 `selectionMarker` 做 FLIP `transform`。
- **可中断与状态优先**：任何写入、聚焦、选中态切换都不等待动画结束；动画只是真实状态的视觉伴随。
- **无障碍兜底（强制）**：所有新增动画与玻璃效果必须同步支持 `@media (prefers-reduced-motion: reduce)`、`html[data-motion="reduced"]`、`@media (prefers-reduced-transparency: reduce)`、`html[data-transparency="reduced"]` 以及 `@media (pointer: coarse)` 下的 `44×44px` 触控热区。

---

## 4. 全站推广进度与待办清单

### 已完成（全站统一 Apple HIG + Liquid Glass）
- [x] `frontend/ui/motion.js` & `app/web/workbench.css`：弹簧曲线 Token（`--spring-sheet` / `--spring-pop`）、FLIP 滑块（`.theme-switch` / `.pswitch` / `.tabbar` / `.wb-tablist` / `.mx-view-seg` / `#uimodal .fp-segment` / `.pxp-modes` / `.mx-studio-tabs` / `.rx-*` 分段控件）、顶部 Toast 物理方向修正。
- [x] `[data-panel="overview"]`（矩阵指挥概览 + 经典回退概览）：深色去重框、Bento KPI 卡、Inset Grouped 排期与快捷操作列表、封面图悬停缓放大、圆顶柱状图生长动效与「作品 / 评论」色点图例。
- [x] `frontend/agent.jsx` & `frontend/agent.css`：AI 助手浮窗双向弹簧开合（不丢草稿与流式输出）、顶栏安全留白、首屏快捷胶囊免滚动可见、历史对话 Inset Grouped 列表与左对齐、全平台视角 `对话选项` 摘要修正。
- [x] 全局微修与基础控件（`app/web/appearance.css` / `app/web/workbench.css`）：`#busy-spinner` 灵动岛毛玻璃下移至顶栏下方；全站输入框/搜索框（`.wb-search-field` / `.mx-search-box`）iOS 轻填充与聚焦光环；`.switch-row` 与 `.ui-toggle` 统一 44×26px 胶囊开关；全站按钮圆角与弹簧按压。
- [x] 全站抽屉、弹窗与浮层：`.wb-sheet` 右侧抽屉、`#uimodal` / `#repost` / `#douyin-cli-auth-modal` 编辑弹窗、`.wb-announcement` 公告中心、`.activity-drawer` 活动任务中心、`.pswitch-popover` 折叠平台弹层、`.command-dialog` 命令面板、`.tip` 与 `#backtop` 统一升级为 Liquid Glass 顶底栏/浮层与弹簧进出场。
- [x] 核心业务页面全站拉齐：
  - **账号矩阵（`accounts`）**：分组容器去重框、账号卡片悬停/选中弹簧微动效、健康筛选胶囊、吸顶毛玻璃批量操作条；
  - **汇总预览库（`media-hub`）与灯箱（`#preview` / `.mx-studio-dialog`）**：Apple Photos 封面缓放大、毛玻璃角标、灯箱与媒体工作台展开/切换手感；
  - **矩阵数据与私信（`hub` / `dm`）**、**发布与群发（`publish`）**、**任务队列与风控（`queue` / `risk-control`）**、**系统设置（`settings`）**、**通知渠道（`notifications`，补齐全平台视角添加入口与 Webhook 分区）**、**链接下载与实时进度卡（`share-download`）**；
  - **视频二创工坊（`remix-studio`）**：顶栏、项目画廊卡片（缓放大 + 毛玻璃角标）、配方/分镜/对比/素材选择等卡片低噪边框，以及分段控件 FLIP 滑动指示块；
  - **桌面端壳层（`frontend/desktop/style.css`）**：同步 `--spring-sheet` / `--spring-pop` 曲线 Token 与 `prefers-reduced-transparency` 无障碍兜底。

### 后续收尾（按需执行）
- 如需同步更新对外文档截图，按 `frontend/README.md` 运行 `npm run build:ui` 与 `python -m preview.capture_screenshots`。
