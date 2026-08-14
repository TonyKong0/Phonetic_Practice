# Sound Step Tailscale 私有部署

本文描述 Sound Step 的小规模生产部署边界。部署目标是 10 人以内的学习者，通过 Tailscale 私有网络访问 Flask 应用；应用继续使用 SQLite 和本地音频，不依赖公网 Web 端口或云端数据库。

本分支只准备代码、容器配置、运维脚本和迁移 runbook。不会执行 Tailscale 登录、云服务器操作、真实数据库备份或真实数据迁移。生产密钥、管理员密码和 Tailscale 凭据必须在服务器上通过密码管理器或受控环境变量注入，不能写入仓库。

## 运行结构

~~~text
学习者、家长或老师设备
    |
Tailscale 客户端
    |
https://sound-step.<tailnet>.ts.net
    |
Tailscale Serve（宿主机）
    |
127.0.0.1:8501
    |
Docker: learner Gunicorn -> Flask -> SQLite Volume

开发者管理员设备
    |
Tailscale ACL 管理员组
    |
https://sound-step-admin.<tailnet>.ts.net
    |
独立 Tailscale 身份：tailscale-admin sidecar
    |
Docker 内部网络 -> admin:18501
    |
Docker: admin Gunicorn -> Flask -> 同一 SQLite Volume
~~~

宿主机只把应用容器端口绑定到回环地址。学习/家长端由宿主机的 Tailscale Serve 提供 HTTPS；管理员端由 `tailscale-admin` sidecar 的 Tailscale Serve 提供 HTTPS。云安全组不开放 80、443、8501、18501 或其他 Web/Docker 端口。

## 生产配置

在服务器上创建未纳入 Git 的 .env，从 .env.example 复制结构后生成新的随机值：

~~~env
PHONICS_ENV=production
PHONICS_SECRET=<在服务器本地生成的至少 32 字节随机值>
PHONICS_MANAGER_PASSWORD=<在服务器本地生成的至少 16 字符家长/老师密码>
PHONICS_ADMIN_PASSWORD=<在服务器本地生成的至少 16 字符管理密码>
PHONICS_DATABASE=/var/lib/sound-step/phonics.db
PHONICS_BACKUP_DIRECTORY=/var/lib/sound-step/backups
PHONICS_SESSION_COOKIE_SECURE=true
PYTHON_BASE_IMAGE=python:3.9-slim
~~~

如果服务器所在网络无法访问 Docker Hub，可将 `PYTHON_BASE_IMAGE` 改为可验证的区域镜像，例如 `docker.m.daocloud.io/library/python:3.9-slim`。该值只影响基础镜像来源，不改变应用运行时的 Python 版本约束；应在目标网络中先执行一次 `docker pull` 验证。

生产启动会拒绝缺失或过短的密钥、家长/老师密码、开发者管理员密码，以及未启用 Secure Cookie 的配置。学习者账户仍使用昵称和四位 PIN；两类管理入口均使用长密码，不与学习者 PIN 混用。

## Docker 与 Gunicorn

首次构建和启动：

~~~bash
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8501/healthz
curl http://127.0.0.1:18501/healthz
~~~

容器内的固定启动参数为：

~~~text
learner: gunicorn --workers 1 --threads 4 --timeout 60 --bind 0.0.0.0:8501 app:app
admin:   gunicorn --workers 1 --threads 4 --timeout 60 --bind 0.0.0.0:18501 app:app
~~~

两个服务都使用单 Worker。SQLite 文件位于命名 Volume `/var/lib/sound-step`，不挂载整个项目 `data/` 目录。应用持有共享运行锁；恢复和导入脚本申请独占锁，运行中的任一服务都会阻止覆盖数据库。备份使用 SQLite Online Backup API 生成一致性副本，不申请独占锁，也不会覆盖运行库。`/healthz` 必须返回 `{"ok": true}`；响应不包含路径、版本、用户数量或其他敏感信息。

## Tailscale Serve

在阿里云宿主机上手动完成 Tailscale 安装和设备授权：

~~~bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up \
  --hostname=sound-step \
  --advertise-tags=tag:sound-step
~~~

在 Tailscale 管理后台：

1. 启用 MagicDNS 和 HTTPS Certificates。
2. 批准并标记 Sound Step 宿主机。
3. 禁止普通用户管理 Tailnet。
4. 不启用 Tailscale SSH；服务器 SSH 仅由云安全组限制到管理员固定公网 IP。
5. 按下方 ACL 限制普通用户只能访问 Sound Step HTTPS。

应用健康后，在宿主机执行学习/家长入口配置：

~~~bash
sudo tailscale serve --https=443 http://127.0.0.1:8501
sudo tailscale status
sudo tailscale serve status
curl http://127.0.0.1:8501/healthz
~~~

学习/家长入口地址以 `tailscale serve status` 输出为准，通常形如 `https://sound-step.<tailnet>.ts.net`。同一 Tailscale 节点不能凭两个主机名取得两套 ACL tag，因此管理员入口使用 Compose profile 中的独立 `tailscale-admin` 设备身份。启动它并在容器中完成一次受控的 Tailnet 登录：

~~~bash
docker compose --profile tailscale-admin up -d
docker compose exec tailscale-admin tailscale up \
  --hostname=sound-step-admin \
  --advertise-tags=tag:sound-step-admin
docker compose exec tailscale-admin tailscale serve --https=443 http://admin:18501
docker compose exec tailscale-admin tailscale serve status
~~~

该命令会显示一次性登录 URL；在 Tailscale 管理后台由受权管理员完成批准和 tag 分配。不要在仓库、Compose 文件或 shell 历史中保存 auth key。管理员入口随后为 `https://sound-step-admin.<tailnet>.ts.net`。它通过 Docker 内部 DNS 访问 `admin:18501`，不需要、也不允许把管理员端口暴露到宿主机公网。不要将管理员端配置为学习入口的路径或复用其 cookie 域。未登录或未获授权的 Tailscale 设备不能访问这些地址。

## ACL 边界示例

下面是占位示例，不包含真实 Tailnet、账号或密钥。实际 ACL 应由唯一 Tailnet 管理员替换用户组和设备标签：

~~~json
{
  "tagOwners": {
    "tag:sound-step": ["autogroup:admin"],
    "tag:sound-step-admin": ["autogroup:admin"]
  },
  "acls": [
    {
      "action": "accept",
      "src": ["group:sound-step-users"],
      "dst": ["tag:sound-step:443"]
    },
    {
      "action": "accept",
      "src": ["group:sound-step-admins"],
      "dst": ["tag:sound-step-admin:443"]
    }
  ],
  "ssh": []
}
~~~

推荐邀请家长或老师使用独立普通账号，或只共享 sound-step 服务器设备；不要多人共用 Tailnet 管理账号。普通用户不能访问 SSH、Docker API 或宿主机其他服务。

## 备份与恢复

备份必须使用显式数据库路径。脚本使用 SQLite Online Backup API，因此可在服务运行时创建一致性快照；恢复和导入仍必须先停止应用写入：

~~~bash
python scripts/backup_database.py \
  --database /var/lib/sound-step/phonics.db \
  --output-dir /var/lib/sound-step/backups \
  --retention-days 7
~~~

脚本使用 SQLite Online Backup API 创建一致性副本，执行 PRAGMA integrity_check，输出 SHA-256，并通过 sidecar 文件保存校验值。它先写临时文件，再原子重命名；失败时返回非零状态码。

恢复前必须停止应用写入。恢复脚本会尝试获取应用同一把非阻塞数据库锁；锁获取失败时拒绝覆盖。恢复前先保留当前数据库副本，再校验备份、原子替换数据库，并可重启 Compose：

~~~bash
python scripts/restore_database.py \
  --backup /var/lib/sound-step/backups/phonics-<timestamp>.sqlite3 \
  --database /var/lib/sound-step/phonics.db \
  --compose-file /opt/sound-step/docker-compose.yml \
  --health-url http://127.0.0.1:8501/healthz
~~~

迁移前可使用一次性导入脚本把已校验副本写入新 Volume：

~~~bash
python scripts/import_runtime_database.py \
  --source /transfer/phonics-<timestamp>.sqlite3 \
  --database /var/lib/sound-step/phonics.db
~~~

题目内容版本升级后，应用启动会自动清理未完成的旧版本练习轮次并按新版重建；已完成轮次和作答历史不会被清理。若需要为指定学习者重置自由练习及未完成第 5 天每日轮次，先预览再确认：

~~~bash
python scripts/reset_account_rounds.py \
  --database /var/lib/sound-step/phonics.db \
  --nickname '星中池'
python scripts/reset_account_rounds.py \
  --database /var/lib/sound-step/phonics.db \
  --nickname '星中池' \
  --confirm
~~~

该维护脚本必须在应用停止写入时执行，并且只删除练习轮次和持久化题目；作答、XP、贴纸、掌握度和错题记录保留。

这些命令都要求显式路径，不会自动寻找仓库中的 data/phonics.db。

## 未来云端迁移 runbook

只有在明确云服务器、迁移时间和切换窗口后，才能执行以下流程：

1. 通知学习者并停止旧实例写入，记录停写时间。
2. 使用 backup_database.py 创建一致性 SQLite 备份。
3. 在源端和目标端分别执行 integrity_check，记录 SHA-256。
4. 通过受控 SSH/SCP 或其他加密传输上传备份和校验文件。
5. 在目标机创建 Docker Volume，用 import_runtime_database.py 导入副本。
6. 启动 Compose，让应用的幂等 init_db() 完成已有 schema 迁移。
7. 只读核验学习者数量、XP、错题、反馈和练习轮次，比较迁移前后的关键计数和样本。
8. 通过 Tailscale Serve 验证登录、每日课程、自由训练、错题巩固、家长管理和反馈。
9. 在约定窗口切换访问入口，保留旧实例和切换前备份。
10. 若验收失败，停止新实例，保留失败现场，恢复切换前备份并回滚入口。

正式迁移前必须先用副本做一次恢复演练，并记录耗时、校验值、数据计数和回滚结果。本分支不执行任何云端传输或切换。

## 安全与运维检查

- 生产密钥、管理员密码、学习者 PIN、Cookie secret 和 Tailscale auth key 不进入 Git、日志、提交信息或交接文档。
- 安全组只保留限制到管理员固定 IP 的 TCP 22。
- Tailscale 设备共享或用户邀请都必须使用独立普通账号。
- 每日备份保留最近 7 天，并将备份和 SHA-256 sidecar 复制到受控存储。
- 定期在临时数据库上执行恢复演练；不要直接在当前运行数据库上测试恢复。
- Docker 重启和宿主机重启后，先检查 Volume 持久性，再开放 Tailscale Serve。
