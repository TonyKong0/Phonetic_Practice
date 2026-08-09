# Sound Step 架构设计

## 运行边界

开发环境可经局域网 HTTP 访问 Flask；生产环境由 Gunicorn 运行在 Docker 内，宿主机只监听 127.0.0.1:8501，再由 Tailscale Serve 提供私有 HTTPS。Flask 提供真实页面路由（登录、首页、课程训练、自由训练、词库、成长、家长管理）、原生 HTML/CSS/JavaScript、静态本地音频和 SQLite 学习记录。运行时不调用外网或 TTS。

## 数据与迁移

- `accounts` 保存学习者昵称、学习者 PIN 哈希、XP 和兼容等级字段。管理密码只通过生产环境变量提供，不写入 SQLite。启动时按现有 XP 同步等级，不重置旧用户。
- `attempts` 记录每次提交，新增 `training_mode` 区分 `daily`、`free` 与历史记录；固定题的 `question_id` 继续用于课程进度。
- `xp_awards` 以 `(account_id, award_key)` 唯一约束保证 XP 幂等：固定题键为 `daily:<question-id>`，自由训练键为 `free:<word-id>:<YYYY-MM-DD>`。旧固定题正确记录会迁移为零值奖励键，避免旧用户重放刷分。
- `account_stickers` 保存贴纸首次解锁时间；所有贴纸条件由现有学习记录聚合得出。

## HTTP 接口

- 账户：`POST /api/login`、`POST /api/logout`、`GET /api/me`；不提供账户枚举接口。
- 家长会话：`POST`、`DELETE`、`GET /api/admin/session|status`；长密码验证最多有效 20 分钟，`POST /api/admin/accounts` 只接受已验证会话。
- 课程与训练：`GET /api/days`、`POST /api/practice/rounds`、`GET/POST /api/practice/rounds/<round_id>`；每日、自由和错题轮次及答案保存在 SQLite，浏览器 Session 只保存登录态和 CSRF Token。
- 学习资料：`GET /api/library/phonemes`、`GET /api/library/words`（关键词、年级、音素、分页）。
- 成长：`GET /api/rewards`；练习轮次提交接口返回正误、正确答案、训练来源、实际 XP、刚解锁贴纸与最新统计。
- 安全边界：所有写 API 要求 Session CSRF Token；API 使用 Flask-Limiter 内存限流；`GET /healthz` 只返回健康状态。

## 音频管线

`data/phoneme_examples.json` 为 44 个音素指定词库内代表例词。`scripts/generate_audio.py` 以 macOS `say` 生成临时 AIFF，再以 `afconvert` 生成 M4A，完成后对每个文件执行 `afinfo` 检查可解码性与非零时长，并写入本地资产说明。浏览器音频失败时由前端展示恢复提示。

## 前端边界

`templates/index.html` 依据后端路由输出独立页面内容，`static/app.js` 在相应页面加载数据并在训练页每次替换完整题目 DOM。它维护单一当前音频与取消令牌，避免辨音自动播放、手动播放和路由离开彼此重叠。`static/app.css` 使用语义颜色、44px 控件、可见焦点和减少动效模式。
