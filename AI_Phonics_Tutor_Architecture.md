# AI Phonics Tutor 架构设计（MVP）

## 1. 架构目标

在一台 Mac 上为最多十名局域网学习者提供响应式 IPA 音素识别练习。系统在 Mac 断网时仍可运行，且手写应用代码总量不超过 1000 行。

## 2. 技术选型

| 范围 | 选择 |
| --- | --- |
| Web 应用 | Python + Flask |
| 浏览器界面 | 原生 HTML、CSS、JavaScript |
| 数据库 | SQLite |
| 词库 | 受版本控制的 JSON 数据文件 |
| 发音 | 预置本地 MP3 或 OGG 静态资产 |
| 部署 | Mac 监听局域网地址的 HTTP 服务 |

不使用 Streamlit、SQLAlchemy、LLM、运行时云端 TTS、语音识别或外部账号服务。Flask 和原生页面可把移动端交互、音频播放和代码体积保持在可控范围。

## 3. 系统边界

```text
电脑 / 手机 / 平板浏览器
             │ HTTP（局域网）
             ▼
Mac：Flask 应用
  ├─ 题目生成、评分、统计、规则建议
  ├─ 静态页面与预置发音文件
  └─ SQLite：账户与作答记录
```

Mac 只在可信局域网运行。HTTP 与四位 PIN 提供的是家庭或小班环境下的操作隔离，不是面向公网的安全方案。

## 4. 数据模型

### 固定词库

`data/words.json` 保存 500 个词条。每个词条至少有：

- `id`
- `word`
- `ipa`
- `phonemes`：该词包含的音素数组
- `category`：vowel、consonant 或 confusable 的出题分类信息
- `audio`：本地单词音频路径

独立的音素数据文件保存每个音素、所属类别、易混组与音素音频路径。词库与音素文件均使用同一套现代标准英式 IPA。

### SQLite

`accounts`

- `id`、`nickname`、`pin_hash`
- `xp`、`level`、`created_at`

`attempts`

- `id`、`account_id`
- `word_id`、`target_phoneme`、`question_type`
- `selected_answer`、`is_correct`、`created_at`

账户 PIN 使用不可逆哈希保存。掌握度、错题、统计和规则建议都可由 `attempts` 聚合得出，因此不单独维护容易失真的进度表。

## 5. 页面与接口边界

前端仅需要四个视图：

1. 账户选择、创建和 PIN 进入。
2. 训练模式选择。
3. 练习题与即时反馈。
4. 统计、错题重练和规则建议。

后端提供小型 JSON 接口处理账户进入、创建练习、提交答案和读取统计；静态路由提供页面、词库允许的音频和样式。服务器端根据词库生成选项并评分，客户端不保存正确答案。

## 6. 题目、评分与推荐

- 每道题只围绕一个目标音素。
- 选项必须来自受控词库或预定义易混音素组，保证唯一正确答案。
- 练习轮次为 5、10 或 20 题，默认 10 题。
- 每次提交写入一条 `attempts` 记录，并同步计算 XP、连续正确数和等级。
- 最近五次针对同一目标音素的作答，正确率达到 80% 时为“已掌握”。
- 规则建议优先推荐高频错误音素或易混音素组，不调用模型服务。

## 7. 音频资产

静态目录分别存放约 500 个单词音频和约 40 个音素音频。采用压缩格式时，预计音频总量约 3–10 MB。每个资产的来源、许可和对应词条或音素记录在数据清单中；运行时不请求任何外网语音服务。

## 8. 目录建议

```text
.
├── app.py
├── requirements.txt
├── data/
│   ├── words.json
│   ├── phonemes.json
│   ├── audio-sources.md
│   └── phonics.db              # 运行时数据，不提交
├── static/
│   ├── app.css
│   ├── app.js
│   └── audio/
│       ├── words/
│       └── phonemes/
├── templates/
│   └── index.html
├── CONTEXT.md
└── docs/adr/
```

## 9. 部署与备份

Mac 启动 Flask 并监听 `0.0.0.0`，然后向局域网用户展示 `http://<Mac 局域网 IP>:<端口>`。首次使用时允许 macOS 防火墙接受局域网连接。

数据备份和恢复通过在服务停止后复制 `data/phonics.db` 完成；MVP 不做应用内导入导出。
