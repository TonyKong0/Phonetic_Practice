# Sound Step

Sound Step 是一个面向三至六年级学习者的本地优先英语 IPA 辨音练习应用。它使用 Flask、SQLite 和本地音频，在私有网络中提供每日课程、自由训练、错题巩固和学习进度跟踪。

## 运行角色

应用从同一代码库启动两个隔离角色：

| 角色 | 本机端口 | 用户 | 功能 |
| --- | --- | --- | --- |
| `learner` | `8501` | 学习者、家长/老师 | 学习、家长/老师单学员看板、反馈提交 |
| `admin` | `18501` | 开发者/管理员 | 反馈处理、账户高级操作、只读系统健康 |

生产环境通过两个独立的 Tailscale 设备身份暴露私有 HTTPS 入口：宿主机服务学习/家长端，`tailscale-admin` sidecar 服务管理员端。两个入口使用不同 MagicDNS 主机名和 ACL tag，不开放 Docker Web 端口。详细部署步骤见 [docs/deployment-tailscale.md](docs/deployment-tailscale.md)。

## 本地开发

需要 Python 3.9+。创建虚拟环境并安装依赖：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
```

开发环境可继续使用旧 `ADMIN_PIN` 作为家长/老师密码。若希望验证完整的双密码配置，设置：

```bash
export PHONICS_MANAGER_PASSWORD='a-long-manager-password'
export PHONICS_ADMIN_PASSWORD='a-long-admin-password'
```

启动学习/家长端：

```bash
PHONICS_ROLE=learner .venv/bin/python app.py
```

启动开发者管理员端：

```bash
PHONICS_ROLE=admin .venv/bin/python app.py
```

学习/家长端访问 `http://127.0.0.1:8501`，管理员端访问 `http://127.0.0.1:18501/admin`。

## 生产配置

从 `.env.example` 创建未纳入 Git 的 `.env`。生产环境必须设置：

```env
PHONICS_ENV=production
PHONICS_SECRET=<至少 32 字节的随机值>
PHONICS_MANAGER_PASSWORD=<至少 16 字符>
PHONICS_ADMIN_PASSWORD=<至少 16 字符>
PHONICS_DATABASE=/var/lib/sound-step/phonics.db
PHONICS_BACKUP_DIRECTORY=/var/lib/sound-step/backups
PHONICS_SESSION_COOKIE_SECURE=true
```

启动容器：

```bash
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8501/healthz
curl http://127.0.0.1:18501/healthz
```

两个服务共享 SQLite Volume。应用使用共享锁；恢复和导入脚本请求独占锁，因此不会覆盖运行中的数据库。备份使用 SQLite Online Backup API 创建一致性快照，不需要获取独占锁。

## 数据与时间

- SQLite 将历史时间按 UTC 保存；管理 API 同时返回 UTC 和 `Asia/Shanghai` 时间，界面和 CSV 默认显示北京/上海时间。
- 学习者账户默认 `active`，管理员可以停用、恢复或在二次确认后永久删除。
- 反馈记录来源（学习者或家长/老师）和可选学习者关联，管理员可以筛选、处理和导出。
- 运行时数据库默认为 `data/phonics.db`；生产数据库路径由 `PHONICS_DATABASE` 设置。

## 测试与维护

运行全部测试：

```bash
PYTHONPYCACHEPREFIX=/tmp/phonics-pycache .venv/bin/python -m unittest discover -s tests -p 'test*.py'
node --check static/app.js
```

数据库备份、恢复和导入脚本位于 `scripts/`。所有操作都要求显式数据库路径；完整的备份恢复流程见 [docs/deployment-tailscale.md](docs/deployment-tailscale.md)。

重置指定学习者的自由练习轮次和未完成第 5 天每日轮次前，先完成数据库备份；命令默认只预览，添加 `--confirm` 才会执行删除：

```bash
.venv/bin/python scripts/reset_account_rounds.py \
  --database /var/lib/sound-step/phonics.db \
  --nickname '星中池'
.venv/bin/python scripts/reset_account_rounds.py \
  --database /var/lib/sound-step/phonics.db \
  --nickname '星中池' \
  --confirm
```

该命令只删除练习轮次及其持久化题目，不删除作答历史、XP、贴纸、掌握度或错题记录。

内容来源、题集和音频约束见 [CONTEXT.md](CONTEXT.md)、[AI_Phonics_Tutor_PRD.md](AI_Phonics_Tutor_PRD.md) 与 [docs/phoneme-audio.md](docs/phoneme-audio.md)。
