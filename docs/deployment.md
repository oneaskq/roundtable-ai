# 圆桌（Roundtable）服务器上线部署指南

这份文档用最直白的步骤，教你把「圆桌」部署到一台 Linux 服务器上，让朋友或团队通过浏览器访问使用。

整体打包好了 4 个自动配合的组件（用 Docker Compose 一键拉起）：

- **Caddy**：网站大门口，自动帮你向 Let's Encrypt 免费申请并续期 HTTPS 证书，同时高效分发网页静态资源。
- **Web（Gunicorn + Django）**：圆桌主程序，负责页面、账号登录、安全校验与数据保存。
- **Worker（后台协作工人）**：专门在后台慢慢跑多 AI 讨论，不会卡住网页，关掉浏览器也能继续算完。
- **PostgreSQL（带 TLS 加密）**：正式生产数据库，稳定支持多人同时使用。

---

## 第一步：准备三样东西

1. **一台 Linux 云服务器**（推荐 Ubuntu 22.04/24.04 或 Debian 12，2 核 4G 以上，开放 `80` 和 `443` 端口），已安装 Docker 和 Docker Compose 插件。
2. **一个域名**（例如 `roundtable.yourdomain.com`），先把域名的 `A` 记录解析到这台服务器的公网 IP。
3. **一个能发 SMTP 邮件的邮箱**（用于忘记密码时发送找回链接），比如腾讯企业邮、QQ 邮箱授权码、163 邮箱授权码、Resend 或 Postmark。

---

## 第二步：下载代码并运行初始化脚本

登录服务器终端，依次执行：

```bash
git clone https://github.com/oneaskq/roundtable-ai.git
cd roundtable-ai
bash deployment/bootstrap.sh
```

这个 `bootstrap.sh` 脚本会全自动帮你做好两件最容易踩坑的事：
1. 生成本地数据库所需的 HTTPS 证书（存放在 `deployment/certs/`，满足生产环境强制 `PGSSLMODE=verify-full` 的要求）。
2. 自动创建 `.env.production` 配置文件，并填好高强度随机密钥（`DJANGO_SECRET_KEY`、`MFA_ENCRYPTION_KEY`、数据库密码和默认邀请码）。

> **重要提醒**：`.env.production` 里有你的核心加密密钥（尤其是 `MFA_ENCRYPTION_KEY`），**绝对不要提交到 Git**，但也**一定要抄一份保存到你自己的安全密码管理器里**——如果服务器重装且丢了这个密钥，数据库里加密存的 API 密钥和 MFA 凭证将无法解密。

---

## 第三步：补全 `.env.production` 里的域名和邮箱

打开 `.env.production`（例如 `nano .env.production`），把下面几项改成你的真实信息：

```ini
# 1. 你的真实域名（三个地方保持一致，PUBLIC_BASE_URL 带 https://）
ROUNDTABLE_DOMAIN=roundtable.yourdomain.com
DJANGO_ALLOWED_HOSTS=roundtable.yourdomain.com
PUBLIC_BASE_URL=https://roundtable.yourdomain.com

# 2. 发信邮箱（以 TLS 587 端口为例；若邮箱用 SSL 465 端口，则把 EMAIL_USE_TLS=0、EMAIL_USE_SSL=1）
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_HOST_USER=noreply@yourdomain.com
EMAIL_HOST_PASSWORD=你的邮箱授权码或SMTP密码
DEFAULT_FROM_EMAIL=圆桌 <noreply@yourdomain.com>
EMAIL_USE_TLS=1
EMAIL_USE_SSL=0

# 3. 谁可以注册账号
# - open 允许所有人自助注册。登录后默认使用服务器模型，费用由运营方承担。
# - closed：只能由管理员在后台创建账号（最严格，默认）
# - invite：拿到 ROUNDTABLE_INVITE_CODE 邀请码的人可以自己注册（最适合给朋友/小团队用）
ROUNDTABLE_REGISTRATION_MODE=invite

# 4. 服务器共享接口费的每小时总上限（所有使用服务器默认密钥的账号共用）
ROUNDTABLE_GLOBAL_HOURLY_REQUEST_LIMIT=200
ROUNDTABLE_UNLIMITED_HOURLY=0
```

**公开不限次数**需要同时将 `ROUNDTABLE_REGISTRATION_MODE` 设为 `open`、将 `ROUNDTABLE_UNLIMITED_HOURLY` 设为 `1`，并重新加载网站与讨论进程。此时每个注册用户都可以直接使用已验收的服务器模型，无需邀请码或个人密钥。已切换到个人密钥的账号继续使用个人密钥。个人和全站小时上限均停用，仍记录实际用量，每轮仍需用户确认调用范围。没有站内累计费用上限，服务商余额和限流仍然适用。发布检查会继续标出公开注册和无费用上限两项风险。

恢复限额时将 `ROUNDTABLE_UNLIMITED_HOURLY` 设回 `0` 并重载两个进程。当前小时内已记录的调用会计入恢复后的上限。关闭新注册需单独将注册策略设回 `closed`。

### 使用托管 PostgreSQL

使用内建数据库可直接进入第四步。使用托管服务时，先在服务商处建立数据库和账号，并允许这台服务器连接。将 `POSTGRES_HOST` 设置为服务商证书覆盖的主机名，填写对应的 `POSTGRES_PORT`、`POSTGRES_DB`、`POSTGRES_USER` 和 `POSTGRES_PASSWORD`。

把服务商提供的根 CA 证书以 PEM 格式保存到宿主机，例如 `/etc/roundtable/provider-ca.pem`，确保容器用户可以读取。在 `.env.production` 中设置：

```ini
COMPOSE_FILE=docker-compose.yml
ROUNDTABLE_DB_CA_FILE=/etc/roundtable/provider-ca.pem
PGSSLROOTCERT=/certs/ca.crt
PGSSLMODE=verify-full
```

`COMPOSE_FILE` 让下面所有使用 `--env-file .env.production` 的命令仅加载应用服务。默认的内建部署还会自动加载 `docker-compose.override.yml`，由它启动 PostgreSQL 并等待数据库就绪。启动前运行 `docker compose --env-file .env.production config --services`，托管模式应仅列出 web、worker 和 caddy。

---

## 第四步：一键启动服务

```bash
docker compose --env-file .env.production up -d --build
```

第一次构建镜像大概需要 1～2 分钟（镜像内会自动安装中文/英文 OCR，方便用户上传截图和扫描版 PDF）。

查看服务状态。内建数据库和 web 应为 healthy，worker 与 caddy 应为运行中。

```bash
docker compose --env-file .env.production ps
```

等 Caddy 拿到 HTTPS 证书后，打开 `https://你的域名/` 检查产品介绍、主图、示例和联系邮箱。点「进入网页版」应打开 `/app/`，点「下载手机版」应打开 `/download/`。旧地址 `/about/#example` 应跳到首页讨论示例。新增模型时，用户可以在网页版的「选择模型」里查看当前可用成员。

保持 `PUBLIC_BASE_URL` 为站点源地址，不要加上 `/app/`。代理须将 `/app/`、`/manifest.webmanifest` 和 `/sw.js` 转发至 Django。网页 App 的启动路径为 `/app/`，标识和作用域仍为 `/`，原用户无需重装。官网主域名首页由代理添加备案页脚，应用页和安装页由模板显示，其他域名需使用自己的备案信息。

### 检查材料上传、修改和文字识别

默认镜像已安装中英文 OCR，Caddy 对材料上传和副本接口允许最大 9 MB 的请求体，其他请求维持 4 MB。若使用其他部署方式，请核对以下设置。

- 在运行 Web 的环境中，以应用账号执行 `tesseract --list-langs`，确认有 `chi_sim` 和 `eng`。Ubuntu 可安装 `tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng`。
- 应用对单份 PPTX、DOCX、XLSX、PDF 限制为 8 MiB，其他文件为 2 MiB。手机可先选择不超过 24 MiB 的图片，浏览器在需要时处理后再上传。代理还需要容纳 multipart 表单边界和文件名。请检查每一层公网 HTTPS 代理，包括 CDN 和独立的 Nginx 站点配置。
- Nginx 可仅对下列四条路径设置 `client_max_body_size 8256k;` 和 `client_body_buffer_size 8256k;`，用内存容纳正常请求。按同时上传人数评估内存。沿用原来的转发目标、请求头、访问控制和超时设置。先用实际运行的配置执行 `nginx -t`，成功后再重载。
  - `/api/draft-sources/<uuid>`
  - `/api/conversations/<uuid>/sources`
  - `/api/sources/<uuid>/revised-copy`
  - `/api/sources/<uuid>/presentation-notes`

用带图片且大于 2 MiB 的合成 PPTX 测试上传、重选原件、修改、下载和再次复核。文件超过 8 MiB 时应被拒绝，其他类型仍受各自限制。

通过公网域名，用测试账号在新对话和已有对话中各上传一张 1 至 2 MiB、含有清晰文字的 JPG。点开材料核对识别结果，无需发起讨论。遇到 413 时，先看响应类型。HTML 通常来自代理，应用返回的 JSON 会说明具体限制。若小图也无法识别，检查 Web 进程能否找到 OCR 程序和语言包。

---

## 第五步：创建管理员账号 & 配置服务器默认 AI 模型

### 1. 创建第一个管理员账号

```bash
docker compose --env-file .env.production exec web python manage.py createsuperuser
```

按提示输入邮箱和至少 12 位的密码即可。

### 2. 配置并验收服务器默认模型（按顺序执行）

测试报告须在测试完成后 24 小时内审核。已批准的连接长期有效，原先超过 30 天的批准记录也适用。停用的记录继续停用。更换密钥、模型、服务地区或推理配置后，请重新验收。

圆桌支持同时接入 DeepSeek、千问（Qwen）、Kimi 等服务商，至少配置 **两位不同的模型** 才能组建多 AI 讨论团：

```bash
# 第一步：配置模型（把 deepseek 换成 kimi 或 qwen 分别执行）
docker compose --env-file .env.production exec web python manage.py configure_model --provider deepseek
docker compose --env-file .env.production exec web python manage.py configure_model --provider kimi

# 第二步：真实验收模型（会按提示发少量测试请求确认接口可用）
docker compose --env-file .env.production exec web python manage.py verify_model --provider deepseek --interactive
docker compose --env-file .env.production exec web python manage.py verify_model --provider kimi --interactive

# 第三步：把已通过验收的模型组成默认讨论团队
docker compose --env-file .env.production exec web python manage.py configure_team --interactive
```

配置保存在共享数据卷 `roundtable_data` 里，`web` 和 `worker` 会同时生效。

### 3. 运行上线前配置自检

```bash
docker compose --env-file .env.production exec web python manage.py check_release
```

确认所有环境与安全配置检查（生产环境开关、密钥来源、域名与 HTTPS、数据库证书、邮件、注册策略、全局调用上限等）均为 `[passed]`（`承诺能力接入范围` 和 `pending` 项属于全量正式公测前的产品验收清单，不影响给朋友/小团队内部使用）。

---

## 第六步：日常运维小抄

### 查看试用情况

在应用环境执行 `python manage.py product_metrics --days 30`，得到过去 30 天内保留数据的汇总。包括新账号开始讨论的人数、回答方式、调用量、用时、复盘和反馈。只输出汇总，不列出邮箱、对话、答案或复盘正文。管理员和员工账号不参与统计。

用时从创建到完成，包含排队和等待用户补充。首轮后的次日和第七日回访按连续 24 小时窗口统计，仅计已过完整观察窗口的账号。删除对话、撤回反馈或关闭账号会影响结果。当前汇总不能替代服务商费用账单。

### 查看运行日志

```bash
# 查看网站、后台工人或 Caddy 证书日志
docker compose --env-file .env.production logs -f web worker
docker compose --env-file .env.production logs -f caddy
```

### 更新到最新代码

在已安装 Docker 的 Linux 主机上运行 `bash tests/check-production-image.sh`，可用当前提交和合成备份检查生产镜像中的文件。

```bash
git pull
docker compose --env-file .env.production up -d --build
```

启动时 `web` 会自动执行新版本数据库迁移（`migrate`）和静态文件收集（`collectstatic`）。

### 定期备份数据

内建数据库可用下面的命令备份到项目目录之外。托管数据库使用服务商的备份与恢复工具。另行备份保存模型连接的 `roundtable_data` 数据卷和用于解密的 `.env.production`。

```bash
umask 077
mkdir -p "$HOME/roundtable-backups"
docker compose --env-file .env.production exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$HOME/roundtable-backups/roundtable-$(date +%F).dump"
```

也可以查看圆桌自带的逻辑快照命令（适合定期做数据核对）：

```bash
docker compose --env-file .env.production exec web python manage.py backup_snapshot --help
```

### 常用排错

- **打不开 HTTPS 网页**：确认服务器安全组/防火墙已放行 `80` 和 `443` 端口，且域名 `A` 记录已生效（可用 `docker compose --env-file .env.production logs caddy` 查看证书申请详情）。
- **页面提示「排队超时」**：检查 `docker compose --env-file .env.production ps` 里 `worker` 是否在运行，并用 `docker compose --env-file .env.production logs worker` 查看原因。
- **修改了 `.env.production` 没生效**：运行 `docker compose --env-file .env.production up -d` 重新创建容器加载新环境变量。
