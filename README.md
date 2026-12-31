# 微信视频号批量发布工具 · Windows 桌面版

**WeChat Channels & TikTok Batch Publisher for Windows**

这是一款免费开源的 **微信视频号批量发布工具**，适用于 Windows 10 / 11。支持 Excel / CSV 文案导入、批量上传、定时发表、断点续发、发布去重和近 7 天播放 Top50 分析，也支持 TikTok、YouTube 批量发布和微信公众号 AI 图文草稿。

<a href="https://github.com/itai365com-pixel/wechat-channels-publisher-windows/releases/download/v1.12.34/wechat-channels-publisher-windows-v1.12.34-x64.exe"><img src="docs/screenshots/download-windows.png" width="261" alt="下载 v1.12.34 Windows x64 安装包"></a>

[免费下载 v1.12.34 Windows 安装包](https://github.com/itai365com-pixel/wechat-channels-publisher-windows/releases/download/v1.12.34/wechat-channels-publisher-windows-v1.12.34-x64.exe) · [版本说明与 SHA256 校验](https://github.com/itai365com-pixel/wechat-channels-publisher-windows/releases/tag/v1.12.34) · [中文更新日志](CHANGELOG.md)

[项目主页](https://itai365com-pixel.github.io/wechat-channels-publisher-windows/) · [视频号使用指南](#如何批量发布视频号视频) · [TikTok 使用指南](#tiktok-批量发布) · [YouTube 使用指南](#youtube-批量发布) · [多平台发布](#从一个页面启动多平台发布) · [公众号 AI 图文草稿](#微信公众号-ai-图文草稿)

在各平台页分别配置账号、素材、文案和发布设置。切到「多平台发布」，勾选要发的平台并启动，队列按各自设置并行发布。

<a href="docs/screenshots/multiplatform-v1.12.21.png"><img src="docs/screenshots/multiplatform-v1.12.21.png" width="59%" alt="v1.12.21 多平台发布页，勾选视频号和 TikTok 后启动已载入的示例队列"></a> <a href="docs/screenshots/top10-analysis.png"><img src="docs/screenshots/top10-analysis.png" width="39%" alt="视频号近 7 天播放 Top10 分析报告，显示示例播放数据与选题建议"></a>

左图为多平台发布，右图为视频号 Top10 分析。截图均使用示例数据，点击可查看原图。

离线安装包内置 Python 和视频号使用的 Chromium。TikTok 和 YouTube 发布需要 Google Chrome。登录、发布和读取统计时需要联网。

## 适用场景

- **课程、教程和连载视频**：用表格为每条作品准备不同的短标题、简介和话题，按文件编号选择本次发布范围。
- **集中准备、分批更新**：统一设置合集、原创声明和视频标注，选择立即发表、定时发表或批量保存草稿。
- **视频号内容复盘**：核对哪些作品已经发表，查看近 7 天新发作品中累计播放量最高的 10 条。

## 如何批量发布视频号视频

<a href="docs/screenshots/batch-publishing-v1.12.21.png"><img src="docs/screenshots/batch-publishing-v1.12.21.png" width="70%" alt="v1.12.21 视频号页的示例文案、发布队列和独立发布设置"></a>

1. 下载并运行 Releases 里的 `.exe`，从开始菜单打开「视频号批量发布助手」。单条发布也有单独入口。
2. 选择本地账号并用微信扫码登录。可点击「添加账号」新增视频号，或用「打开独立窗口」分别录入各账号的发布设置。
3. 选择视频文件夹和文案表格，点击「读取表格 / 更新预览」。支持 `.xlsx`、`.csv` 和 `.tsv`。
4. 在预览里核对文件名、短标题和简介。可以输入 `ep001-ep010` 选择一段连续编号的视频。
5. 设置合集、原创声明、视频标注和发表时间，核对后提交。发布结果以视频号后台核验为准。

「添加到合集」可以手动输入，也可从下拉列表选择最近填写的 3 个不同合集。各视频号的合集历史和发布设置保存在本机。

安装目录中有一份示例文案表，也可使用下面的格式。简介里的 `#话题` 会原样填写。

```csv
文件名,短标题,简介
ep001.mp4,示例短标题,这里填写视频简介 #话题
ep002.mp4,第二条短标题,这里填写第二条视频简介
```

## 视频号批量上传与 Excel / CSV 文案

- 自动恢复上次使用的视频文件夹、文案表格和工作表。两个「选择」窗口分别记住各自的目录。
- 读取表格和编辑时会将短标题里的中英文逗号及间隔号（·）替换为空格。超出 16 字的短标题会自动精简，数字小数点会转为「点」，例如 18.6% 会显示为 18点6%。旧队列中尚未提交的短标题也会在续发前优化，原表格、简介和话题保留原样。
- 视频号使用单个浏览器标签顺序上传。

## 视频号定时发布与队列续发

- 可保存草稿、立即发表或定时发表。平台定时发表的作品间隔可选 1、3、5 分钟，时间按曼谷时区填写。
- 助手默认每个视频号账号每天最多提交 120 条（曼谷时间）。已有的较低限额设置继续生效。草稿不计入额度，结果未知的提交保留额度。
- 立即发布固定使用 1 个浏览器标签顺序处理；每条视频后台核验成功后随机等待 5–10 分钟再发布下一条。定时发布按表格时间执行。达到每日额度后自动等到曼谷次日额度恢复。等待期间可最小化窗口，请保持电脑和程序运行。
- 平台定时发表仍使用预览时间，错过提交时间时暂停并提示检查。

## 发布记录、断点续发和已发布去重

- 「上次发布记录」显示当前账号最近一次批次的作品及核验状态。新建或继续队列时，按本地视频指纹跳过已核验发表的作品。
- 发表前若发布页跳回后台，助手会尝试恢复一次，并重新核验指定合集。
- 视频号封面生成超时后，助手会提取视频首帧作为个人主页及分享卡片的 3:4 封面。校验预览无误后继续发布。
- 遇到登录弹窗时暂停原队列。扫码登录原账号后先查后台，跳过已确认发表的作品。曾点击发表但仍未找到对应记录时保留「待核对」。
- 点击发表后最多等待 10 分钟核验后台记录。若仍显示「待核对」，可点击「核对待确认」查询后台。找到唯一匹配后，助手更新本地记录，续发时会跳过该作品。
- 点击「暂停队列」后，已开始的条目结束即暂停。重新打开程序时，可通过「继续已有队列」恢复原队列及轮间等待。

## 视频号数据分析与近 7 天播放 Top50

点击「近7天Top50与分析」，按最近 7 个曼谷自然日内发表作品的当前累计播放量取前 50 条。助手只读取入榜作品的详情，自动生成并打开本地 HTML 报告，包含完播、平均观看、互动、留存、播放来源和每日趋势。符合条件的作品不足 50 条时按实际数量生成。可在同一窗口刷新固定名单的详情。

## TikTok 批量发布

<a href="docs/screenshots/tiktok-batch-publishing-v1.12.21.png"><img src="docs/screenshots/tiktok-batch-publishing-v1.12.21.png" width="70%" alt="v1.12.21 TikTok 页的示例泰文文案、话题和本批条数"></a>

1. 在批量发布助手顶部切换到「TikTok」，填写 TikTok Studio 显示的 `@用户名`。
2. 选择视频目录和 Excel（`.xlsx`）、CSV 或 TSV 文案表，点击「读取表格 / 保存队列」。必填列为「视频文件名」和「TikTok 文案」（也可用「泰文文案」），「话题」与「曼谷发布时间」可选。
3. 首次点击「登录发布浏览器」，在打开的 Google Chrome 窗口登录同一账号。发布浏览器的登录会话和队列按账号保存在本机。
4. 核对视频与文案，填写本批条数或留空处理全部待处理项，再点「一键批量发布」。工具按队列逐条提交，并在 TikTok Studio 作品列表核验公开状态。

```csv
视频文件名,TikTok 文案,话题,曼谷发布时间
lesson001.mp4,คำจีนวันนี้: 你好 แปลว่า สวัสดี,#เรียนภาษาจีน,
lesson002.mp4,คำจีนวันนี้: 谢谢 แปลว่า ขอบคุณ,#เรียนภาษาจีน,
```

- 填写「曼谷发布时间」时使用文本格式 `YYYY-MM-DD HH:MM`。助手在电脑上等到时间再提交，等待期间请保持软件运行。
- 助手默认每个 TikTok 账号最近 60 分钟最多提交 2 条，每个曼谷自然日最多 10 条。达到额度后等待下一时段。
- 队列按账号和视频内容识别已登记的作品。提交结果未知时会先核对后台再决定下一步。也可手动在 Studio 排期，核对后在队列里登记。

## YouTube 批量发布

从 v1.12.22 起，切换到「YouTube」，点击「登录发布浏览器」，在打开的 Chrome 登录 Google 并进入要发布的频道。助手会读取频道 ID，也可以预先填入指定频道的 ID。

TikTok 和 YouTube 页可以勾选「使用当前 Chrome」，复用已登录的浏览器会话。先在 Chrome 144 或以上版本打开 `chrome://inspect/#remote-debugging`，启用远程调试。助手连接时，在 Chrome 弹窗允许连接，并核对工具识别到的账号或频道。

1. 选择视频文件夹和文案表，支持 XLSX、CSV、TSV。可以点「保存示例表」获取模板。
2. 表格填写「文件名」「标题」，也可填写「简介」「标签」。简介中的 `#话题` 原样保留，标签列使用逗号分隔。
3. 读取表格后核对预览、公开范围和儿童受众。默认公开范围为私享。点击「开始批量发布」，或到「多平台发布」勾选 YouTube。
4. 助手在 Studio 核对作品、文案和公开范围后才标记已核验。同频道已核验的相同文件自动跳过。若出现待核对记录，可选中该行打开 Studio 查看，再次启动时先核对已有作品。

## 从一个页面启动多平台发布

「多平台发布」直接使用各平台页已经准备好的队列。

1. 在「视频号」页选账号、素材和文案，更新预览并核对发布设置。
2. 在「TikTok」页加载账号队列或导入表格，按需设置本批条数。
3. 在「YouTube」页登录频道、读取文案表并选好公开范围和儿童受众。
4. 切到「多平台发布」，核对账号与队列，勾选要发布的平台并启动。

各平台可以使用自己的素材和文案。勾选多个平台时，各队列并行运行，独立核验和去重。

### 在工具内使用视频号后台

在顶部打开「浏览器」，点击「打开视频号并扫码」。登录后勾选「使用内嵌浏览器发布（视频号）」，批量发布、定时发表和批量保存草稿会在工具内运行。复选框默认关闭，取消勾选即可使用外部浏览器。内嵌模式使用独立的会话，需要安装 Microsoft Edge WebView2 Runtime。TikTok 和 YouTube 使用各自页面的浏览器设置。

「网页浏览」默认打开 [词映 AI 导航](https://ai.tugei.com/)。可输入其他网址，按回车或点「前往」。视频号的工作标签单独保留给扫码和发布。

## 微信公众号 AI 图文草稿

1. 打开「微信公众号」，填入 OpenAI API Key，选择写作模型，输入选题并生成可编辑的草稿。
2. 在「AI 正文配图」里选择段落和配图模型，生成图片并预览。
3. 在「公众号同步设置」填写 AppID、AppSecret 和该账号的永久封面素材 ID。点击「同步当前草稿」上传正文图片、保存图文草稿并回读核对。该入口只写入草稿箱。

## 常见问题

### 视频号定时发布需要提前多久？

平台定时发表的首条时间需比当前时间提前超过 2 小时。作品间隔与工具的分轮等待分别设置。

### 重启或换电脑后，如何避免重复发布？

保留本地队列和发布历史。同一账号下，有已核验记录的相同视频内容会被跳过。发表结果待核对的条目，请先在视频号后台确认，再决定是否重试。换电脑时，先核对旧电脑的发布记录和素材路径。

### 上传失败后还能继续批量发布吗？

先查看日志中显示的文件和失败原因。若旧队列的短标题需要修改，可重新读取表格、核对或编辑预览，只选尚未提交的作品新建队列。其他提交前失败可在解决原因后通过「继续已有队列」重试。

## 数据存放位置

视频号扫码会话保存在安装目录的 `cookies/`，队列、额度和报告保存在 `.local/gui/`。TikTok 队列和发布浏览器会话保存在 `.local/gui/tiktok/`。换电脑后需重新登录，并重新选择素材和表格。公开仓库和安装包只包含程序与示例。

「词映官网」按钮可打开 [词映](https://www.tugei.com/)。

## 从源码运行和构建

在 Windows x64 上安装 Python 3.12，打开 PowerShell 并进入仓库目录。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local\browsers'
.\.venv\Scripts\python.exe -m patchright install chromium
.\.venv\Scripts\python.exe desktop_launcher.pyw
```

启动单条版时，在最后一条命令后添加 `--single`。如需编译离线安装包，先安装 Inno Setup，再把 `--compiler` 指向本机的 `ISCC.exe`。安装包输出到 `dist/Windows/`。

```powershell
.\.venv\Scripts\python.exe packaging\windows\build_installer.py --compiler 'C:\path\to\ISCC.exe'
```

## 上游与许可

本项目基于 [dreammis/social-auto-upload](https://github.com/dreammis/social-auto-upload) 的源码，加入 Windows 桌面发布界面、视频号和 TikTok 批量队列及视频号数据分析。上游源码基线为 [`3847fff`](https://github.com/dreammis/social-auto-upload/commit/3847fff01f5434a8a32829833163cd6723cabc59)。

原项目版权为 Copyright (c) 2023 dreammis。项目使用 [MIT 许可证](LICENSE)，安装包中的第三方组件附有各自的许可。此项目是非官方辅助工具，与微信、腾讯或 TikTok 无隶属关系。
