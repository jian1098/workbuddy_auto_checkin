# workbuddy_auto_checkin

WorkBuddy「Buddy 加油站」的每日自动化：**签到领积分**、**派猫猫旅行并领回礼物**，外加 **Trae（国内版 trae.cn）每日签到领积分**、**Qoder CN 每日领取 Credits** 与 **豆包「天天领额度」每日签到**，结果推送到飞书。另含可选的 **WorkBuddy AI 国际版（workbuddy.ai）每日活跃与等级任务**，与国内版凭据、接口完全独立。

> Trae / Qoder / 豆包签到只在 GitHub Actions 版里有，WPS 金山文档版目前只做 WorkBuddy。

跑在 GitHub Actions 上，按 cron 每天定时执行，不需要任何常开设备。

> **两种运行方式，签到逻辑完全一致，二选一：**
>
> | | GitHub Actions 版（本 README） | [WPS 金山文档版](wps/README.md) |
> | --- | --- | --- |
> | 适合 | 习惯 GitHub 的用户 | **不想碰 GitHub / 零命令行** 的用户 |
> | 托管 | GitHub Actions 免费定时任务 | 金山文档智能表格脚本 + 免费定时任务 |
> | 配置 | Fork 仓库 + 填两个 Secret | 建表格 → 粘脚本 → 填两个单元格 |
> | 结果 | Actions 日志 / 飞书卡片 | 直接回写表格 / 飞书卡片 |
>
> 两种版本的 token 都由本机导出一次（[第 4 步](#第-4-步导出登录凭证二选一)）：
> 装了 Python 就跑 `refresh_buddy_token.py`；没装 Python 直接下载仓库里的
> **`refresh_buddy_token.exe`** 双击运行，无需任何环境。
> 要顺带签 Trae 的，再跑一次 `refresh_trae_token.py` 浏览器登录导出 Trae 凭证（[第 5 步](#第-5-步把两个-secret-填进仓库)）。

## 特性

- **云端定时** — 免费 runner + `schedule` 触发，本机关机照常执行
- **一次做多件事** — 国内 WorkBuddy 签到/猫猫、Trae 签到在同一次运行里完成；WorkBuddy AI 国际版由独立 workflow 执行每日活跃与等级任务
- **幂等** — 先查状态再决定是否领取；已签不重领，已派不重派，Qoder 重复领取服务端幂等返回 `CLAIMED`
- **结论解耦** — 猫猫模块任何异常都不影响签到结论；整体成败只看签到
- **零明文入库** — 仓库不含任何凭据；token 由本机脚本导出后写入 GitHub Secret

## 工作原理

```text
本机（一次性）                      GitHub                           外部
┌──────────────────┐    gh secret   ┌────────────────────┐
│ refresh_*.py     │ ─────────────► │ Secret:            │
│  读登录态 → 解密 │                │  WB_ACCESS_TOKEN   │
└──────────────────┘                │  FEISHU_WEBHOOK    │
                                    │  TRAE_*（可选）    │
                                    └─────────┬──────────┘
                                              │ 每天 cron
                                    ┌─────────▼──────────┐        ┌──────────────┐
                                    │ Actions: wb_auto.py│ ─────► │ copilot.     │
                                    │  签到 / 领奖 / 派出│ ◄───── │ tencent.com  │
                                    └─────────┬──────────┘        └──────────────┘
                                              │ webhook
                                    ┌─────────▼──────────┐
                                    │ 飞书群机器人卡片    │
                                    └────────────────────┘
```

### 为什么 token 必须在本机导出

桌面端把会话写在 `workbuddy-desktop.info` 里，其中 `accessToken` 是 Electron `safeStorage` 保护的 `$wbEncrypted` 信封（AES-256-GCM，密钥由客户端运行时持有）。云端 runner 既没有这份文件，也没有解开它所需的运行时，因此**无法在云端现取 token**。

`refresh_buddy_token.py` 的做法是：读出加密信封 → 以 `ELECTRON_RUN_AS_NODE=1` 起一个 WorkBuddy 子进程 → 把信封通过 stdin 递进去，由客户端自己的运行时解密 → 从 stdout 取回明文 token。解密材料全程不落盘。

## 快速开始

### 开始前要有

- 一个 GitHub 账号
- 一台装过 WorkBuddy **并且登录过**的电脑（只在配置时用一次）
- 一个飞书群（自己建一个只有自己的也行），用来收消息
- 电脑上有 Python 3.8+（没有也行——用仓库里的 `refresh_buddy_token.exe`，见第 4 步）

### 容易搞混的一点，先说清楚

下面所有命令和配置里出现的仓库名，指的都是**你自己**的那个仓库（`你的用户名/workbuddy_auto_checkin`），**不是**原作者的 `FXmonkey/workbuddy_auto_checkin`。原作者的仓库只是让你 Fork 的源头，你的凭证和定时任务都配在你自己的仓库里。

### 第 1 步：把项目复制到自己账号下

两种方式都行，**推荐 Fork**，一键搞定：

**方式 A：Fork（推荐）**

1. 打开项目页 `https://github.com/FXmonkey/workbuddy_auto_checkin`
2. 点右上角 **Fork** → **Create fork**
3. 完成后你就有了 `你的用户名/workbuddy_auto_checkin`
4. **fork 完必须多做一步**：进你 fork 出来的仓库 → 点上方 **Actions** 页签 → 页面中间会有一行提示，点 **I understand my workflows, go ahead and enable them** 启用。**不启用的话定时任务不会跑。**

**方式 B：新建仓库再上传**

1. GitHub 右上角 **+** → **New repository**，名字随便填，选 **Private**，点 **Create repository**
2. 仓库页点 **Add file → Upload files**
3. 把整个项目文件夹拖进去（**必须包含 `.github` 这个文件夹**，它是定时任务的定义），点 **Commit changes**

> 两种方式的取舍：Fork 少一步，但要多做上面第 4 小步的启用；新建仓库没有这个坑，但网页上传时容易漏掉 `.github` 这种以点开头的文件夹。二选一即可。

### 第 2 步：把脚本下载到自己电脑

后面要在你电脑上跑一次脚本导凭证，所以先把代码拿到本地。两种都行：

- 网页下载：你的仓库页 → 绿色 **Code** 按钮 → **Download ZIP** → 解压
- 或用 git：`git clone https://github.com/FXmonkey/workbuddy_auto_checkin.git`

### 第 3 步：拿一个飞书机器人地址

1. 在飞书里建一个群（只有你自己也行）
2. 群设置 → **群机器人** → **添加机器人** → **自定义机器人**
3. 复制它给你的地址，形如 `https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx`

### 第 4 步：导出登录凭证（二选一）

**先选运行形式：**

- **没装 Python？** 直接双击仓库里的 **`refresh_buddy_token.exe`**（用法与 `.py` 完全一致，把下面命令里的 `python refresh_buddy_token.py` 换成 `refresh_buddy_token.exe` 即可）。首次运行 Windows SmartScreen 可能拦截，点 **更多信息 → 仍要运行**。
- 装了 Python：继续往下按命令操作（脚本零第三方依赖，只需 Python 3.8+）。

**方式 A：电脑上装了 gh CLI —— 自动写入，最省事**

在项目文件夹里运行：

```
python refresh_buddy_token.py --gh-repo 你的用户名/workbuddy_auto_checkin
```

脚本会解密并直接把 token 写进你仓库的 Secret，屏幕显示「已写入」即可跳到第 5 步。

**方式 B：没装 gh CLI —— 先打印出来，再手动粘贴**

在项目文件夹里运行：

```
python refresh_buddy_token.py
```

屏幕上会打印一长串字符（下图涂黑的部分就是它），**完整复制 `----- 以下为 token -----` 到 `----- 以上为 token -----` 之间**的内容，下一步手动粘进 GitHub。

![](assets/refresh_token输出.jpg)



### 第 5 步：把两个 Secret 填进仓库

打开**你自己的仓库** → **Settings** → 左侧 **Secrets and variables** → **Actions** → 点绿色的 **New repository secret**：

![](assets/github_配置action的飞书、wb_access_token.png)

需要填两条：

| Name | Secret 里填什么 |
| --- | --- |
| `WB_ACCESS_TOKEN` | 第 4 步方式 B 复制的那串字符 |
| `FEISHU_WEBHOOK` | 第 3 步拿到的飞书机器人地址 |

> 方式 A 已经自动写入 `WB_ACCESS_TOKEN` 的，这里只需要再填 `FEISHU_WEBHOOK` 一条。
> 填完这个页面应该能看到两条记录（如上面截图所示）。

**可选：顺带签 Trae** —— 再加下面的 Secret（不加就只签 WorkBuddy，飞书里 Trae 一栏显示「跳过」）：

| Name | Secret 里填什么 |
| --- | --- |
| `TRAE_REFRESH_TOKEN` | Trae 的 refreshToken（必填） |
| `TRAE_DEVICE_ID` | Trae 客户端的设备号（强烈建议填） |
| `TRAE_USER_ID` | Trae 用户 ID（选填） |

这三个值用仓库里的 `refresh_trae_token.py` 拿（登录流程参考 [auto-checkin](https://github.com/iicookies/auto-checkin) 的 `login.py trae`）：

```
python refresh_trae_token.py --gh-repo 你的用户名/workbuddy_auto_checkin   # 装了 gh：自动写入三个 Secret
python refresh_trae_token.py                                             # 没装 gh：打印出来手动粘贴
```

脚本会打开浏览器让你用手机号 + 验证码登录 Trae，登录后浏览器跳回 `127.0.0.1:18080`（正常现象），
脚本拿到 refreshToken 后先换一次 token 校验，再写入 / 打印 `TRAE_REFRESH_TOKEN`、`TRAE_DEVICE_ID`、`TRAE_USER_ID`。

- **设备号**：Trae 按设备去重，用客户端真实的 16 位数字设备号最稳。脚本会自动从
  `%APPDATA%\TRAE SOLO CN\User\globalStorage\storage.json`（或 `Trae CN` / `Trae` 目录下同名文件）里
  读 `iCubeAuthInfo://icube-dc:` 后面的 16 位数字，所以**最好在装过并登录过 Trae 客户端的电脑上跑**。
  读不到时退回服务端绑定的设备号，有可能被风控返回 9074「当前参与用户太多」，屏幕上会提示设备号来源。
- **和本机 auto-checkin 共用同一个 refreshToken 时**：如果服务端换 token 时让旧 refreshToken 失效，两边会互相挤掉。
  出现「refreshToken 被拒」就重跑 `refresh_trae_token.py` 更新 Secret。

**可选：顺带签 Qoder CN** —— 再加一条 Secret（不加就跳过，飞书里 Qoder 一栏显示「跳过」）：

| Name | Secret 里填什么 |
| --- | --- |
| `QODER_TOKEN` | Qoder CN 桌面端登录态里解出的访问令牌（必填） |
| `QODER_BASE_URL` | API 域（选填，仅当令牌不是 CN 版签发时需要） |

令牌用仓库里的 `refresh_qoder_token.py` 拿（只能在装有并登录过 **Qoder CN 桌面端**的 Windows 电脑上跑）：

```
python refresh_qoder_token.py --gh-repo 你的用户名/workbuddy_auto_checkin   # 装了 gh：自动写入 Secret
python refresh_qoder_token.py                                             # 没装 gh：打印出来手动粘贴
```

脚本从 `%APPDATA%\com.qodercn.app*` 读 `auth.v1.dat`，用本机 DPAPI + AES-256-GCM 解出会话里的令牌
（解密链参考 [auto-signin-kit](https://github.com/hiclaw168-163/auto-signin-kit)（MIT）的 qoder 域实现）。
脚本会显示令牌有效期；到期后（云端报 HTTP 401）打开 Qoder 桌面端重新登录，再重跑一次即可。

**可选：顺带签豆包「天天领额度」** —— 再加一条 Secret（不加就跳过，飞书里豆包一栏显示「跳过」）：

| Name | Secret 里填什么 |
| --- | --- |
| `DOUBAO_COOKIE` | doubao.com 的完整 Web 会话 Cookie（sessionid / sid_tt / uid_tt 等） |

两条路任选（接口契约参考 [auto-signin-kit](https://github.com/hiclaw168-163/auto-signin-kit)（MIT）的 doubao 域取证）：

- **脚本（Windows，需装并登录过豆包 / 豆包工作桌面端）**：`python refresh_doubao_cookie.py --gh-repo 你的用户名/workbuddy_auto_checkin`
  （没装 gh 就省掉 `--gh-repo` 按输出手动粘贴；加 `--check` 可先远程校验会话）。客户端运行期间
  Profile 库可能被独占，提示锁库时关掉豆包客户端再跑一次。
- **浏览器手动（任何平台）**：打开 <https://www.doubao.com> 登录 → F12 → Network → 找任意 doubao.com
  请求 → 复制请求头里的完整 Cookie 值 → 手动填进 Secret。

会话失效后（云端报登录已过期 `710012*`），重新登录豆包并重跑脚本 / 重新抓一次 Cookie。

**可选：WorkBuddy AI 国际版（workbuddy.ai）** —— 与国内版 `WB_ACCESS_TOKEN` 不通用，单独配置：

| Name | Secret 里填什么 |
| --- | --- |
| `WORKBUDDY_INTL_TOKENS` | 国际版多账号，每行一条 `备注|AT|uid|RT`（也兼容 `token` / `备注|token` / `备注|token|uid`；带 RT 可自动续期） |
| `WORKBUDDY_TOKEN` | 国际版单账号兜底（登录态） |
| `WORKBUDDY_INTL_MODELS` | 可选，保活模型链，逗号分隔 |

国际版凭据用仓库里的 `workbuddy_intl_login.py` 获取（设备授权登录，免手机号，支持 Google / GitHub / X）：

```
python workbuddy_intl_login.py          # 打开浏览器授权后输出 备注|AT|uid|RT
```

把输出行填进 `WORKBUDDY_INTL_TOKENS` 即可。该流程由 `.github/workflows/workbuddy_intl.yml` 独立执行：探测签到活动 → 未领则领取 → `/v2/report` 活跃上报 → 保活对话/网页会话 → 积分前后回读；Actions 中等级任务默认关闭（`--no-tasks`），本地如需只读核对可去掉该参数。轮换后的 RT/AT 会缓存在 Actions cache（`.workbuddy-intl-state`），不会提交进仓库；飞书卡片沿用 `FEISHU_WEBHOOK`，内容只保留领取结果、活跃连登天数、积分变动和余额。

### 第 6 步：手动跑一次验证

1. 打开你的仓库 → 点上方 **Actions** 页签
2. 左侧选择对应 workflow：国内/Trae 为 **WorkBuddy&Trae每日签到自动化**，国际版为 **WorkBuddy AI 国际版每日活跃与任务**
3. 右侧点 **Run workflow** 下拉，再点绿色的 **Run workflow**
4. 等十几秒，刷新页面，飞书应该收到对应卡片（国际版任务较多时可能需要更久）

> 这个页面显示绿色不代表签到一定成功（猫猫出问题不影响整体结论）。**以飞书收到的消息为准。**

## 配置项

### Actions 侧（`wb_auto.py`）

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `WB_ACCESS_TOKEN` | 否† | — | WorkBuddy 访问令牌。缺失则跳过 WorkBuddy 签到与猫猫 |
| `TRAE_REFRESH_TOKEN` | 否† | — | Trae refreshToken，每次运行换一次 accessToken。缺失则跳过 Trae |
| `TRAE_DEVICE_ID` | 建议 | 服务端 `BoundDeviceID` | Trae 客户端 16 位设备号，签到按设备去重 |
| `TRAE_USER_ID` | 否 | — | Trae 用户 ID，换 token 时一并提交 |
| `QODER_TOKEN` | 否† | — | Qoder CN 访问令牌。缺失则跳过 Qoder |
| `QODER_BASE_URL` | 否 | `https://openapi.qoder.com.cn` | Qoder API 域；令牌只对签发它的端点有效，国际版客户端需覆盖 |
| `DOUBAO_COOKIE` | 否† | — | 豆包 Web 会话 Cookie。缺失则跳过豆包 |
| `FEISHU_WEBHOOK` | 建议 | — | 飞书自定义机器人地址。缺失则不推送，仅打印日志 |
| `WB_ENDPOINT` | 否 | `https://copilot.tencent.com` | 接口地址 |
| `WB_RESULT_FILE` | 否 | — | 写入 Markdown 汇总表，供 Actions 的 step summary 使用 |

† `WB_ACCESS_TOKEN`、`TRAE_REFRESH_TOKEN`、`QODER_TOKEN` 与 `DOUBAO_COOKIE` 至少配一个，都没配则直接退出（exit 2）。

### Actions 侧（`workbuddy_intl_daily.py`，可选）

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `WORKBUDDY_INTL_TOKENS` | 否† | — | 国际版多账号，换行或 `&` 分隔；每条 `备注|AT|uid|RT`（带 RT 自动续期） |
| `WORKBUDDY_TOKEN` | 否† | — | 国际版单账号兜底 |
| `WORKBUDDY_INTL_MODELS` | 否 | 官方免费四个 | 保活模型链，逗号分隔 |
| `WORKBUDDY_INTL_STATE_DIR` | 否 | 脚本同级目录 | 令牌库/AT 文件目录；Actions 中指向 `.workbuddy-intl-state` 并走 cache |
| `FEISHU_WEBHOOK` | 建议 | — | 复用同一个飞书机器人接收国际版报告 |
| `QYWX_TOKEN` / `WECHAT_WEBHOOK` | 否 | — | 企业微信机器人（完整 URL 或 key） |
| `PLUSPLUS_TOKEN` / `PUSHPLUS_TOKEN` | 否 | — | PushPlus 推送 |

† `WORKBUDDY_INTL_TOKENS` 与 `WORKBUDDY_TOKEN` 至少配一个；都没配则国际版 workflow 只输出 warning 并跳过，不影响国内版/Trae workflow。

### 本机侧（`refresh_buddy_token.py`）

| 变量 | 说明 |
| --- | --- |
| `WORKBUDDY_AUTH_FILE` | 覆盖凭据文件路径。用于非默认安装或凭据位置变动 |
| `WORKBUDDY_EXE` | 覆盖客户端可执行文件路径。自动探测失败时使用 |

凭据文件按 `%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\workbuddy-desktop.info` 探测；客户端按 `WORKBUDDY_EXE` → `%LOCALAPPDATA%\Programs\WorkBuddy\WorkBuddy.exe` → 常见盘根目录 → 注册表 `DisplayIcon` 的顺序探测。

## 行为矩阵

| 情况 | 行为 | `result` |
| --- | --- | --- |
| 今天未签到 | 调用领取接口 | `CLAIMED` |
| 今天已签到 | 不重复领取，读状态汇报 | `ALREADY` |
| 活动未开启 | 直接汇报，不做写操作 | `INACTIVE` |
| 猫猫已到家 | 先领这趟的旅行积分，再判断派出 | `DEPARTED` / `LIMIT_REACHED` |
| 猫猫在途中 | 汇报位置与预计到家时间，不派出 | `IN_TRIP` |
| 猫猫空闲且名额未用完 | 派出一趟 | `DEPARTED` |
| 今日名额已用完 | 读服务端 `daily_limit_reached`，不派出 | `LIMIT_REACHED` |
| 认证被拒（401/403） | 提示重新运行 `refresh_buddy_token.py` | `AUTH` |
| 网络不可达 | 有限重试后汇报，不误报成功 | `NETWORK` |
| 猫猫模块异常 | 捕获后单独汇报，不影响签到 | `ERROR` |
| 旅行状态取值未知 | 原样汇报，不做写操作 | `UNKNOWN_STATE` |
| 领取返回无法识别 | 汇报原始返回，不臆断成功 | `UNKNOWN` |
| Trae 今天未领 | 调用 claim | `CLAIMED` |
| Trae 今天已领 | 不重复领取 | `ALREADY` |
| Trae 限流（9074） | 退避重试 3 次（20s / 40s），重试前先查状态 | `RATE_LIMIT` |
| Trae refreshToken 被拒 / 认证失败 | 提示重跑 `refresh_trae_token.py` 更新 Secret | `AUTH` |
| Qoder 有可领的 Credits 活动 | 逐个领取（服务端幂等） | `CLAIMED` |
| Qoder 本周期已领过 | 不重复领取，汇报数额 | `ALREADY` |
| Qoder 无活动 / 活动已结束 | 直接汇报，不做写操作 | `INACTIVE` |
| Qoder 令牌被拒（401/403） | 提示桌面端重新登录后重跑 `refresh_qoder_token.py` | `AUTH` |
| 豆包今天未签 | 调用签到接口（服务端幂等） | `CLAIMED` |
| 豆包今天已签 | 读取幂等回执，不重复领取 | `ALREADY` |
| 豆包活动下线/换季 | 汇报 campaign not found，需更新脚本内置 scene | `INACTIVE` |
| 豆包账号暂不可领取（710010702） | 汇报「服务端判定暂不可领取」：活动换季/服务端故障/风控均可触发，此时官方客户端签到同样失败；幂等接口后续运行自动补签 | `INACTIVE` |
| 豆包会话失效（710012*） | 提示重新登录后重跑 `refresh_doubao_cookie.py` | `AUTH` |
| 未配置某一项凭证 | 该项跳过，不计入整体成败 | `SKIPPED` |

派出名额的判断读服务端下发的 `daily_limit_reached`，而不是硬撞 `depart` 接口等它报错。

## 退出码

| 码 | 含义 |
| --- | --- |
| `0` | 已配置的签到（WorkBuddy / Trae / Qoder / 豆包）全部成功 |
| `1` | 有签到未达成（猫猫失败不在此列） |
| `2` | `WB_ACCESS_TOKEN`、`TRAE_REFRESH_TOKEN`、`QODER_TOKEN` 与 `DOUBAO_COOKIE` 都没配 |

workflow 中脚本以 `exit 0` 收尾，只对未完成项发 `::warning::`，因此一次运行显示绿色不代表签到一定成功——**以日志、step summary 与飞书卡片为准**。

## 接口

均从客户端 `app.asar` 中核对并经线上实测，非网络流传版本。所有响应统一是 `{code, msg, data}` 信封，业务字段在 `data` 内，脚本用 `unwrap()` 统一解包。

```text
POST /v2/billing/meter/checkin-activity-status   查询今日签到状态
POST /v2/billing/meter/daily-checkin             领取签到积分（已签返回 code 10001）

GET  /v2/activity/growth/buddy/travel/status     查询旅行状态
POST /v2/activity/growth/buddy/travel/claim      领取已到家的旅行积分
GET  /v2/activity/growth/buddy/travel/config     获取可派目的地
POST /v2/activity/growth/buddy/travel/depart     派出一趟
```

Trae（实现参考 auto-checkin 的 `checkin.py`）：

```text
POST api.trae.com.cn/cloudide/api/v3/trae/oauth/ExchangeToken   refreshToken 换 accessToken
POST api.trae.cn/trae/api/v2/ug/checkin_credits/status          查询今日是否已领
POST api.trae.cn/trae/api/v2/ug/checkin_credits/claim           领取每日积分
POST api.trae.cn/trae/api/v2/pay/ide_user_ent_usage             查询当前积分
```

鉴权头 `Authorization: Cloud-IDE-JWT <token>`，并带 `x-device-id`（设备去重）与 `X-User-Region: CN`。

Qoder CN（协议细节参考 [auto-signin-kit](https://github.com/hiclaw168-163/auto-signin-kit)（MIT）的 qoder 域）：

```text
GET  openapi.qoder.com.cn/sash/api/v1/me/campaigns            查询活动列表
POST openapi.qoder.com.cn/sash/api/v1/me/campaigns/{id}/claim 领取 Credits（空请求体，重复领取幂等返回 CLAIMED）
GET  openapi.qoder.com.cn/sash/api/v2/me/usage                查询 Credits 余额（套餐 + 加量 remaining，尽力而为）
```

鉴权头 `Authorization: Bearer <token>`，且必须带 `Cosy-ClientType: 10`——缺这个头服务端返回空的活动列表。

豆包（接口契约参考 [auto-signin-kit](https://github.com/hiclaw168-163/auto-signin-kit)（MIT）的 doubao 域取证）：

```text
POST www.doubao.com/alice/ug/campaign/landing/checkin/?<公共查询参数>   签到（body {"scene": "<campaign>"}）
POST www.doubao.com/alice/ug/campaign/v3/detail/?<公共查询参数>         活动详情（只读，refresh_doubao_cookie.py --check 用）
```

公共查询参数固定为 `version_code=20800&language=zh&device_platform=web&doubao_device_platform=web&aid=497858&real_aid=497858&pkg_type=release_version`（缺了会报 invalid param）。鉴权只靠 Cookie，无请求签名；签到服务端幂等，已签返回 `idempotent: true`，登录过期返回 `710012*`，活动换季返回 `code=2 campaign not found`。

时间戳字段（`arrive_at` / `depart_at` / `server_now`）为**秒级**，与毫秒混用会算出错误的剩余时间。

## 项目结构

```text
wb_auto.py                    云端执行主体：WorkBuddy 签到、领奖、派出，Trae / Qoder / 豆包签到，推送
refresh_buddy_token.py        本机一次性操作：导出 WorkBuddy token / 写入 Secret
refresh_buddy_token.exe       上者的免 Python 打包版（Windows x64，双击即用）
refresh_trae_token.py         本机一次性操作：浏览器登录 Trae，导出 TRAE_* / 写入 Secret
refresh_qoder_token.py        本机一次性操作：解密 Qoder CN 桌面端登录态，导出 QODER_TOKEN / 写入 Secret
refresh_doubao_cookie.py      本机一次性操作：解密豆包桌面端 Cookie 库，导出 DOUBAO_COOKIE / 写入 Secret
.github/workflows/daily.yml   cron 定义与执行步骤
wps/                          WPS 金山文档版（脚本 + 说明，见 wps/README.md）
```

> `refresh_buddy_token.exe` 由 `refresh_buddy_token.py` 经 PyInstaller 打包（零第三方依赖），
> 每次改动 `.py` 后需要重新构建。未做代码签名，SmartScreen 的提示属正常现象。

## 安全设计

- 仓库内不含任何凭据；token 只存在于 GitHub Secret 与运行时内存
- 解密助手只含固定代码，加密信封走 stdin，不经过 argv；密钥用后清零，不写临时文件
- 明文 token 不进入命令行、环境变量或日志；`--gh-repo` 模式下经 stdin 交给 `gh`
- 所有响应打印前过 `masked()` 脱敏，长字符串仅保留首尾若干字符
- 写操作仅在网络异常时有限重试，依赖服务端幂等避免重复提交

## 常见问题

**令牌过期** — token 由客户端签发，有效期约 28 天（`expiresIn` 2419200）。日志或飞书出现「认证被拒」时，本机重跑 `python refresh_buddy_token.py --gh-repo OWNER/REPO` 覆盖即可（`OWNER/REPO` 换成你自己的仓库；exe 同理：`refresh_buddy_token.exe --gh-repo OWNER/REPO`）。

**Qoder 令牌过期** — Qoder CN 的令牌由桌面端签发（`refresh_qoder_token.py` 会显示有效期）。云端报「登录态被拒（HTTP 401）」时：打开 Qoder CN 桌面端**重新登录**，再重跑 `python refresh_qoder_token.py --gh-repo OWNER/REPO` 更新 Secret。脚本不解 refresh token，不与桌面端争抢会话。

**豆包 Cookie 过期** — 云端报「登录已过期（code=710012*）」时：打开豆包客户端/网页重新登录，再重跑 `python refresh_doubao_cookie.py --gh-repo OWNER/REPO`（或按第 5 步浏览器方式重新抓一次 Cookie）。脚本提示「Cookie 库被占用」时，关掉豆包客户端再跑一次（Profile 库被活动面板 webview 独占）。

**豆包报 710010702「系统错误」** — 这不是登录失效（失效是 `710012*`），含义是「Cookie 有效，但服务端判定当前账号暂不可领取」：活动换季、服务端故障、账号风控都会触发，**此时官方客户端点签到同样失败**（2026-12-04 抓包实测：官方带签名请求也返回失败）。接口幂等，无需处理，后续 cron 运行会自动补签；连续多天仍失败且官方客户端也没恢复时，再考虑重新登录 / 重新抓 Cookie。

**fork 之后 Actions 页签是空的** — fork 来的仓库默认不启用 Actions。进 Actions 页签，点页面中间的 **I understand my workflows, go ahead and enable them** 启用一次即可。

**Actions 页签看不到 workflow** — 确认 `.github/workflows/daily.yml` 已入库，且仓库的 Actions 功能未被禁用。

**飞书没收到卡片** — 网络异常与 5xx 会自动重试 3 次；仍失败时看日志中 `[飞书]` 行的原因：
`19001` 表示 webhook 地址无效或复制不完整（检查 Secret `FEISHU_WEBHOOK`）；机器人若开启了
**签名校验**，推送会被拒（重试无用），建机器人时不要勾选。当天 cron 有三个时段，某次失败
后下一次运行会自动再推一遍当天结果（脚本幂等，不会重复领）。

**偶发 302** — 高频轮询旅行状态时网关会短暂跳转，请求层已对 3xx 退避重试。按日频执行不会触发。

**非默认安装路径** — 用 `WORKBUDDY_EXE` 指定客户端，用 `WORKBUDDY_AUTH_FILE` 指定凭据文件。

## 已知限制

- 只覆盖签到与猫猫旅行；**不含**断登补签、连登兑换、盲盒、任务领取等成长中心其它玩法
- 依赖客户端私有接口，客户端升级可能改变接口或凭据格式，届时需更新脚本
- 仅支持 `sym-v1` / `suite 1` 格式的加密信封；其它格式会明确返回 `UNSUPPORTED_ENVELOPE` 而非发送无效请求
