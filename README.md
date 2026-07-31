# BiliFetch

面向 Windows 11 的轻量 B 站视频下载工具。粘贴 B 站视频链接后，程序会读取当前账号可用的最高画质，分别下载画面和声音，再无损合并为 MP4。文件名沿用视频网页标题。

## 已实现

- 支持 `bilibili.com/video/BV...`、`av...` 和 `b23.tv` 短链接
- 支持链接中的 `?p=` 分P参数
- 自动选择账号当前可用的最高分辨率，并保证输出含声音
- 未登录时使用 B 站实际下发的最高有声流（目前通常为 720P）
- 若网页高清档位需要登录，程序会停止下载并引导扫码，登录成功后自动重新解析
- 官方二维码扫码登录；凭据仅保存在本机 `%LOCALAPPDATA%\BiliFetch`
- 下载进度、取消下载、失败恢复提示和完成后打开目录
- Windows 非法文件名字符会替换为 `_`；不会静默覆盖同名文件

## 直接运行源码

需要 Python 3.11+ 和已加入 `PATH` 的 FFmpeg：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python -m bilifetch
```

## 构建 Windows 程序

在 PowerShell 中运行：

```powershell
.\build.ps1
```

构建脚本会先运行测试，再把 PySide6 与本机 FFmpeg 一起打包。产物位于 `dist\BiliFetch.exe`，目标电脑不需要另装 Python 或 FFmpeg。

## 画质说明

未登录时，B 站 DASH 接口通常只下发 480P，音画合一接口通常最高下发 720P；网页即使显示 1080P 档位，也不会向未登录请求返回对应媒体地址。程序会使用未登录状态下实际可取的最高有声流，但在网页存在更高清档位时不会把它冒充为“最高画质”，而是要求扫码登录并自动重新解析。4K、HDR、杜比视界或大会员专属画质仍取决于视频源和账号权限。

请仅下载你有权保存的内容，并遵守 B 站服务条款及适用法律。
