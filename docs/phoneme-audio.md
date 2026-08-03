# 音素音频来源

`data/phoneme_audio_sources.json` 是音素音频的唯一清单。当前 44 个文件均为 Daniel 朗读的**示例词**，因此界面必须标注为“示例词发音”，不能称为独立 IPA 音素录音。

要加入独立音素录音，先在清单中将条目改为 `"type": "isolated"`，并填写 `sourceUrl`、`author`、`license`、`attribution` 和 `sha256`。许可证只能是 `CC0`、`CC BY 4.0` 或 `CC BY-SA 4.0`。来源页面及所需署名必须可复核；不满足这些条件的资源不得导入或发布。

移动 Safari 需要本地 M4A。若开放素材仅提供 OGG 或 WebM，先在开发机安装 FFmpeg：

```bash
brew install ffmpeg
```

清单填写完毕后，使用导入脚本进行下载、转换和校验。默认模式不会改动文件：

```bash
PYTHONPYCACHEPREFIX=/tmp/phonics-pycache .venv/bin/python scripts/import_phoneme_audio.py
PYTHONPYCACHEPREFIX=/tmp/phonics-pycache .venv/bin/python scripts/import_phoneme_audio.py --apply
```
