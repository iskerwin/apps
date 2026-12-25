# iskerwin apps

[Ledger X](https://github.com/iskerwin/ledger-x) 和 [Lossless](https://github.com/iskerwin/LosslessPlayer) 的 IPA 源。在 SideStore、AltStore 或 Zeus 里添加其中一个地址：

```text
GitHub  https://raw.githubusercontent.com/iskerwin/apps/main/apps.json
镜像    https://gh-proxy.com/https://raw.githubusercontent.com/iskerwin/apps/main/mirror/apps.json
```

国内网络建议用镜像，安装包也会经第三方代理 gh-proxy.com 下载。每个版本都带安装包的 SHA256。

源里包含开发版和预览包。只要 Ledger X 正式版，请用[它自己的源](https://github.com/iskerwin/ledger-x#readme)。

## 更新

`apps.json` 和 `mirror/apps.json` 由 `merge.py` 从两个仓库的源生成，不要手改。GitHub Actions 每小时检查一次；要立即更新：

```sh
gh workflow run merge.yml -R iskerwin/apps
```

本地检查：`uv run merge.py`、`uv run -m unittest discover tests`。
