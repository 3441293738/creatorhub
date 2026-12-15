<p align="center">
  <a href="https://3441293738.github.io/creatorhub/">
    <img src="assets/logo.svg" alt="CreatorHub Logo" width="92" height="92">
  </a>
</p>

<h1 align="center">CreatorHub</h1>

<p align="center">
  <strong>简体中文</strong> · <a href="README_EN.md">English</a>
</p>

<p align="center">
  <a href="https://github.com/3441293738/creatorhub/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/3441293738/creatorhub?style=flat-square&color=fe2c55"></a>
  <a href="https://github.com/3441293738/creatorhub/stargazers"><img alt="GitHub Stars" src="https://img.shields.io/github/stars/3441293738/creatorhub?style=flat-square&color=f59e0b"></a>
  <a href="#平台能力"><img alt="11 Platforms" src="https://img.shields.io/badge/Platforms-11%20Global%20%26%20CN-06b6d4?style=flat-square"></a>
  <a href="https://github.com/3441293738/creatorhub/releases/latest"><img alt="Windows Installer" src="https://img.shields.io/badge/Desktop-Windows%20x64%20%7C%20macOS%20%7C%20Linux-10b981?style=flat-square"></a>
  <a href="https://3441293738.github.io/creatorhub/guide/#ai-agent"><img alt="MCP Server" src="https://img.shields.io/badge/AI%20%26%20MCP-Ready-7c3aed?style=flat-square"></a>
</p>

<p align="center">
  本地优先的 11 平台 AI 创作与矩阵运营工作台，支持 <strong>抖音 / 小红书 / 海外小红书 (RedNote) / 快手 / 视频号 / 哔哩哔哩 / TikTok / Instagram / X (Twitter) / Facebook / YouTube</strong>。
</p>

<p align="center">
  <a href="https://3441293738.github.io/creatorhub/">在线预览</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#平台能力">平台能力</a> ·
  <a href="https://3441293738.github.io/creatorhub/guide/">使用指南</a> ·
  <a href="https://creatorhub-help.chatgpt666.com/">AI 故障诊断</a> ·
  <a href="https://github.com/3441293738/creatorhub/releases/latest">下载安装</a> ·
  <a href="#赞助商">赞助商</a> ·
  <a href="#赞赏与交流">赞赏与交流</a> ·
  <a href="#授权说明">授权说明</a>
</p>

<p align="center">
  <a href="https://3441293738.github.io/creatorhub/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="assets/hero-banner-dark.svg">
      <img alt="CreatorHub 本地优先 11 平台 AI 创作与矩阵运营工作台架构预览" src="assets/hero-banner.svg" width="100%">
    </picture>
  </a>
</p>

一站打通**多平台账号矩阵与 AdsPower 指纹托管**、**关键词与首页个性化推荐流采集**、**主页作品 / 评论 / 弹幕监控与爆款增长预警**、**三层视频图文文案提取与 AI 爆款拆解**、**节点式 AI 生图生视频无限画布与视频二创工坊**、**跨平台错峰矩阵群发与私信互动**，以及**内置流式 AI 助手与本地 MCP Server**。账号登录态、SQLite 数据库与媒体文件 100% 保存在本机，各平台详细能力以[使用指南](https://3441293738.github.io/creatorhub/guide/#welcome)为准。

> 在线预览使用脱敏示例数据，仅展示界面与交互；真实登录、采集、下载、二创和发布需要在本地运行。

## 核心能力

| 模块 | 核心能力 | 文档入口 |
|---|---|---|
| **采集与选题洞察** | 11 平台关键词采集、**首页个性化推荐流采集与选题去重**、无水印视频/图集/原图封面与命令行下载 | [关键词采集](https://3441293738.github.io/creatorhub/guide/#collection) · [推荐流采集](https://3441293738.github.io/creatorhub/guide/#feed-collections) |
| **监控与增长预警** | 主页作品 / 评论 / 弹幕秒级监控、**作品播放量与点赞量滑动窗口增长监控与预警**、飞书 / 钉钉 / Bark / Telegram / Webhook 推送 | [主页监控](https://3441293738.github.io/creatorhub/guide/#monitor) · [增长预警](https://3441293738.github.io/creatorhub/guide/#growth-monitor) · [通知中心](https://3441293738.github.io/creatorhub/guide/#notifications) |
| **文案提取与 AI 拆解** | 原生字幕直读 / ASR 语音转写 / 视觉 OCR 三层流水线，融合高赞评论输出结构化拆解，支持 TXT / SRT / Markdown / Excel 与旁路归档 | [文案提取与拆解](https://3441293738.github.io/creatorhub/guide/#transcripts) |
| **AI 二创与无限画布** | **节点式 AI 生图生视频无限画布**（原生接入即梦 Seedance / 海螺 H3 / 可灵 / 中转网关）、**持久化角色/产品/场景资产库**、爆款结构复刻、FFmpeg GPU 编译与剪映草稿导出 | [视频二创与画布](https://3441293738.github.io/creatorhub/guide/#remix) |
| **矩阵群发与互动** | 11 平台一键/错峰矩阵群发、本地与平台双草稿箱、自定义封面、全平台聚合私信、自动评论与先审后发 | [发布与群发](https://3441293738.github.io/creatorhub/guide/#publish) · [矩阵与私信](https://3441293738.github.io/creatorhub/guide/#matrix) |
| **环境隔离与 AI / MCP** | 独立 Profile / 代理池 / **AdsPower 指纹浏览器免扫码托管**、可配置风控中心、全局流式 **AI 助手**与本地只读 **MCP Server** | [浏览器与 AdsPower](https://3441293738.github.io/creatorhub/guide/#browser-environment) · [AI 助手与 MCP](https://3441293738.github.io/creatorhub/guide/#ai-agent) |

## 平台能力

| 平台 | 主要功能 |
|---|---|
| 抖音 | 主页作品 / 评论 / 弹幕监控、关键词与推荐流采集、抖音官方 CLI 增强、下载、发布与私信管理 |
| 小红书 | 主页笔记 / 评论监控、关键词与推荐流采集、下载、图文/视频发布（支持存草稿）与私信管理 |
| 海外小红书 | 四域名隔离（`rednote.com`）、关键词与推荐流采集、主页作品与只读评论监控、下载、本账号作品管理与图文视频发布 |
| 快手 | 主页作品 / 评论监控、关键词与推荐流采集、下载与发布 |
| 视频号 | 本账号作品、数据与发布（支持合集与剧集/小程序/公众号链接挂载）；连接本机微信后支持关键词与推荐流采集、主页作品 / 评论监控与加密视频下载 |
| TikTok | 关键词与推荐流视频采集、主页作品 / 评论监控、下载、视频发布与用户互动 |
| 哔哩哔哩 | 关键词与推荐流采集、UP 主空间视频与动态监控、评论 / XML 弹幕监控、无损下载、分区投稿 / 图文动态发布与私信管理 |
| Instagram | 关键词 / 话题与推荐流采集、主页作品与评论监控、轮播与 Reels 下载、单图 / 轮播 / Reels / Story 发布与 Direct 私信管理 |
| X (Twitter) | 关键词与推荐流推文采集、主页作品与回复监控、原图与最高码率视频下载、纯文本 / 最多 4 图 / 单视频发推（含回复权限与首评串推）、转推 / 引用与私信管理 |
| Facebook | SSR + 动态 GraphQL 协议直采与隔离浏览器回退、关键词与推荐流动态采集、个人/公共主页/群组作品与评论监控、帖子/Reels/Watch 媒体下载、多目标发布（个人动态 / Profile+ 公共主页 `i_user` 切换 / 群组 / Story 与首评）、7 种表情赞/分享/加群/加好友与 Messenger 私信管理 |
| YouTube | SSR `ytInitialData` + Innertube Web (`/youtubei/v1/*`) + `SAPISIDHASH` 协议直采与隔离浏览器回退、关键词筛选与推荐流采集、频道视频与 Shorts 主页监控及评论监控、`yt-dlp` + FFmpeg 无损合流下载、YouTube Studio 视频/Shorts 上传（多频道切换/标签/播单/缩略图/首映/首评）、点赞/点踩/订阅/评论互动与真实观看养号 |

> 以上十一大平台均统一支持**作品播放量/点赞量增长监控预警**、**汇总预览库**、**文案提取与 AI 拆解**及**视频二创与跨平台矩阵群发**。视频号读取他人内容和下载视频需要先在「设置 → 视频号微信通道」连接本机已登录的桌面微信；TikTok 当前支持单视频发布，暂不支持图文发布与直播。详细能力与限制见[使用指南](https://3441293738.github.io/creatorhub/guide/#welcome)。

## 快速开始

### Windows 安装版（推荐）

1. 在 [Releases](https://github.com/3441293738/creatorhub/releases/latest) 的 Assets 中下载 `CreatorHub-Setup-版本-windows-x64.exe`。
2. 双击运行安装向导，可保持默认位置或自由选择其他磁盘目录（如 `D:\CreatorHub`）安装，完成后通过快捷方式启动。
3. 新版启动后自动准备工作台，打开面板并登录账号即可使用。

适用于 Windows 10/11 x64，无需手动安装 Python；安装与首次启动请保持联网。版本更新见[更新与备份](https://3441293738.github.io/creatorhub/guide/#backup)。

### 源码运行（开发者 / macOS / Linux）

准备 Python 3.10+ 和桌面环境，其他依赖与平台要求见[安装指南](https://3441293738.github.io/creatorhub/guide/#install)。

```bash
git clone https://github.com/3441293738/creatorhub.git
cd creatorhub
```

Windows：

```powershell
.\start.cmd
```

macOS / Linux：

```bash
chmod +x start.sh
./start.sh
```

首次运行自动准备虚拟环境、Python 依赖、浏览器组件和 `config.yaml`，随后打开 `http://127.0.0.1:8000`。

## 使用文档

详细功能、平台差异、操作步骤和配置统一维护在 **[使用指南](https://3441293738.github.io/creatorhub/guide/)**：

- 按平台上手：[抖音](https://3441293738.github.io/creatorhub/guide/douyin/) · [小红书](https://3441293738.github.io/creatorhub/guide/xhs/) · [海外小红书](https://3441293738.github.io/creatorhub/guide/rednote/) · [快手](https://3441293738.github.io/creatorhub/guide/kuaishou/) · [视频号](https://3441293738.github.io/creatorhub/guide/shipinhao/) · [TikTok](https://3441293738.github.io/creatorhub/guide/tiktok/) · [哔哩哔哩](https://3441293738.github.io/creatorhub/guide/bilibili/) · [Instagram](https://3441293738.github.io/creatorhub/guide/instagram/) · [Twitter](https://3441293738.github.io/creatorhub/guide/twitter/) · [Facebook](https://3441293738.github.io/creatorhub/guide/facebook/) · [YouTube](https://3441293738.github.io/creatorhub/guide/youtube/)
- 日常使用：[全平台矩阵与汇总预览](https://3441293738.github.io/creatorhub/guide/#matrix) · [推荐流采集与选题](https://3441293738.github.io/creatorhub/guide/#feed-collections) · [作品增长监控与预警](https://3441293738.github.io/creatorhub/guide/#growth-monitor) · [文案提取与 AI 拆解](https://3441293738.github.io/creatorhub/guide/#transcripts) · [视频二创与 AI 无限画布](https://3441293738.github.io/creatorhub/guide/#remix) · [AI 助手与 MCP](https://3441293738.github.io/creatorhub/guide/#ai-agent) · [浏览器与 AdsPower 托管](https://3441293738.github.io/creatorhub/guide/#browser-environment) · [更新与备份](https://3441293738.github.io/creatorhub/guide/#backup)
- 故障排查：[在线 AI 故障诊断（CreatorHub AI Doctor）](https://creatorhub-help.chatgpt666.com/) — 遇到报错时，在工作台「系统设置 → 日志与诊断」导出脱敏诊断包（`.zip`）后上传，自动完成体检与源码级原因定位（详见[常见问题](https://3441293738.github.io/creatorhub/guide/#faq)与[问题反馈](https://3441293738.github.io/creatorhub/guide/#help)）
- 开发参考：[配置示例](config.example.yaml) · [更新日志](CHANGELOG.md) · [文档维护](guide/README.md)

## 技术栈

基于 **Python 3.10+**、**FastAPI**、**SQLite**、**React 19**、**FFmpeg** 与兼容 Playwright 的浏览器自动化栈（按平台使用系统 Chrome/CDP、[Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright)、Fingerprint Chromium 或 **AdsPower Local API**），并支持通过官方 Python SDK 接入本地只读 **MCP Server**。

## Star History

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/3441293738/creatorhub/star-history/assets/star-history-dark.svg">
  <img alt="CreatorHub Star History Chart" src="https://raw.githubusercontent.com/3441293738/creatorhub/star-history/assets/star-history.svg">
</picture>

## 赞助商

<p align="center">
  <a href="https://www.adspower.net/share/creatorhub" target="_blank" rel="noopener noreferrer">
    <img src="assets/sponsors/adspower-banner.jpg" alt="AdsPower 指纹浏览器：全球 1000 万+ 出海用户优选的多账号安全管理工具" width="100%">
  </a>
</p>

<p align="center">
  <a href="https://www.adspower.net/share/creatorhub" target="_blank" rel="noopener noreferrer"><strong>AdsPower 指纹浏览器</strong></a>，全球 1000 万+ 出海用户优选的多账号安全管理工具。
  <br>
  为每个账号创建独立浏览器环境，一台电脑安全管理上千账号，有效降低封号风险，适用于一切账号多开和 IP 隔离业务（CreatorHub 已原生支持 AdsPower Local API 免扫码接管托管）。
  <br>
  注册即赠 <strong>AdsPower 周卡会员一张</strong>（客户端左下角“免费试用”中手动激活）：<a href="https://www.adspower.net/share/creatorhub" target="_blank" rel="noopener noreferrer">立即注册领取 ↗</a>
</p>

<br>

<p align="center">
  <a href="https://www.ipwo.net/?code=PPBFE3E2F" target="_blank" rel="noopener noreferrer">
    <img src="assets/sponsors/ipwo-banner.jpg" alt="IPWO 住宅代理：195+ 地区，多协议适配，动态 / 静态 / 不限量代理" width="100%">
  </a>
</p>

<p align="center">
  <a href="https://www.ipwo.net/?code=PPBFE3E2F" target="_blank" rel="noopener noreferrer"><strong>IPWO 住宅代理</strong></a>资源，适用于爬虫开发、数据研究、市场分析等场景，为开发者探索更多数据应用方向提供支持。
  <br>
  覆盖 195+ 地区，包含动态代理 / 静态代理 / 不限量代理，支持 HTTP / HTTPS / SOCKS5 多种协议。
  可免费试用，优惠折扣码：<code>0201</code>。
</p>

## 赞赏与交流

如果 CreatorHub 对你有帮助，欢迎自愿赞赏，支持项目持续维护与改进。

欢迎加入 **CreatorHub 交流群**，交流使用经验、问题反馈和功能建议。

<table>
  <tr>
    <th align="center" width="25%">赞赏支持</th>
    <th align="center" width="25%">微信交流群</th>
    <th align="center" width="25%">QQ 交流群</th>
    <th align="center" width="25%">作者个人微信（需备注来意）</th>
  </tr>
  <tr>
    <td align="center" valign="middle">
      <a href="assets/community/wechat-reward.jpg">
        <img src="assets/community/wechat-reward.jpg" alt="CreatorHub 作者微信赞赏码" width="200">
      </a>
    </td>
    <td align="center" valign="middle">
      <a href="assets/community/wechat-group.png">
        <img src="assets/community/wechat-group.png" alt="CreatorHub 微信交流群二维码" width="200">
      </a>
    </td>
    <td align="center" valign="middle">
      <a href="assets/community/qq-group.jpg">
        <img src="assets/community/qq-group.jpg" alt="CreatorHub QQ 交流群二维码，群号 1048219261" width="200">
      </a>
    </td>
    <td align="center" valign="middle">
      <a href="assets/community/wechat-personal.jpg">
        <img src="assets/community/wechat-personal.jpg" alt="作者个人微信二维码（添加时请明确备注来源信息与添加理由）" width="200">
      </a>
    </td>
  </tr>
  <tr>
    <td align="center"><sub>自愿赞赏，金额随心</sub></td>
    <td align="center"><sub>日常交流 / 反馈优先加群</sub></td>
    <td align="center"><sub>QQ 扫码或搜群号 <b>1048219261</b></sub></td>
    <td align="center"><sub><b>请明确备注来源与添加理由</b></sub></td>
  </tr>
</table>

<p align="center">
  使用微信扫码赞赏或加入微信交流群；QQ 群可用 QQ 扫码，或搜索群号 <b>1048219261</b> 加入。点击图片可查看原图。
  <br>
  赞赏金额随心，感谢每一份支持！日常使用问题与报错排查请优先使用 <a href="https://creatorhub-help.chatgpt666.com/">在线 AI 故障诊断</a>、交流群或 <a href="https://github.com/3441293738/creatorhub/issues">GitHub Issues</a>。
</p>

> **添加作者个人微信备注要求（好友申请限制）：**
> 由于近期添加好友申请较为频繁，个人微信现已采取限制措施，日常交流与使用咨询请优先加入上方微信群 / QQ 群。确需添加作者个人微信（如入群受阻、商业使用书面确认、项目合作等），**请在好友验证备注中明确写清来源信息及添加理由**（例如：`来自 GitHub/CreatorHub - 商业使用确认`、`来自 CreatorHub - 微信群无法加入`、`来自 CreatorHub - 合作咨询`）。**无备注、未注明来源或未说明添加理由的申请将不予通过，敬请谅解。**

## 友链

- [LINUX DO](https://linux.do/) — 感谢社区提供的帮助与支持。

## 使用须知

本项目用于技术学习与合规的内容管理，不提供账号、Cookie、代理或平台数据。使用时请遵守目标平台规则及所在地法律法规，并尊重内容版权和个人隐私。

## 授权说明

本项目采用**源码公开（Source-Available）**自定义授权（详见 [LICENSE](LICENSE)），而非标准 OSI 开源协议：

- **个人非商业用途**：免费授权，可直接下载、运行、学习及个人日常使用，无需提前申请。
- **商业用途（不收取授权费，须书面确认）**：企业、团队、工作室、MCN 等商业主体用于内部业务场景时，**不收取任何授权费**，但须在使用前通过上方[作者微信](#赞赏与交流)（添加好友请备注来源与商业使用确认）或 [GitHub Issue](https://github.com/3441293738/creatorhub/issues) 联系作者完成书面确认（说明使用主体与使用场景即可）。
- **限制条款**：未经作者另行明确书面许可，禁止将本项目（含源码、安装包或修改衍生版本）直接或变相出售、付费分发、去版权换皮套壳，或封装为商业 SaaS / 付费代管服务对外提供。
- **免责声明**：本软件按“现状（AS IS）”提供，个人免费使用及商业书面确认均不包含商业 SLA、售后保障或连带法律责任。
