# 本地 VPS 管理台

在自己的电脑上管理 SSH 连接、部署代理节点、分配订阅权限和维护证书。管理端使用 Python、Vue 3、TypeScript 与 Element Plus。VPS 上由 systemd 管理协议内核。本机主动通过已核对指纹的 SSH 连接下发变更和读取计量数据。

## 启动

支持 macOS 和 Linux。安装 Python 3.11+（含 venv 和 pip）、Node.js 22.12+、npm 和 curl 后，在仓库根目录运行：

```sh
npm start
```

打开[管理台](http://127.0.0.1:8765/)。首次使用时设置主密码（至少 12 个字符）；已有资料库沿用原主密码。管理端默认绑定本机 8765，独立订阅服务默认绑定本机 8766。可用 `npm start -- --port 8770 --share-port 8771` 修改端口。

## 首次使用

1. 在「机器管理」添加 VPS，填写 SSH 地址、账号、端口、密码或本机私钥路径。地区和标签可用于动态授权。
2. 在「SSH 认证」获取主机指纹，用服务商控制台的指纹核对后保存，点击「测试 SSH 登录」。
3. 选择协议和闲置端口。可直接部署，也可保存草稿，检查配置后再部署。远端新安装需要 Linux amd64 / arm64、root SSH、SFTP、systemd 247+、Python 3、ss 和 flock。已有 sing-box 实例仍使用原内核。
4. 在实例的「管理」菜单检查状态和日志、通过实际代理测试出口、改端口、改落地、启停、卸载或升级。单机 YAML 和跨机器合集可直接导入 Mihomo。服务商防火墙需允许所选协议的 TCP 或 UDP 端口。
5. 需要分发给其他用户时，在「订阅用户」选择节点或动态筛选条件，然后对相关机器执行「同步授权」。订阅凭据与管理员凭据独立。Snell 和 Sudoku 使用实例级密钥，在实例配置里选择独享订阅用户。
6. 在「任务与订阅设置」开启定时采集、权限同步和续期。外部手机需要一个可访问的 HTTPS 订阅地址，可将其反向代理到本机订阅服务，只向外提供订阅端口。管理台关闭后远端节点继续运行；订阅发布、跨机额度判定及告警需要本机进程运行并解锁。

在管理台左侧打开「生成二维码」，选择已保存节点或粘贴单条分享链接，点击「生成小火箭二维码」即可在网页内扫码或下载 PNG。

## 一台线路机连接多台落地机

在「线路与落地」选一台已核对 SSH 指纹的入口 VPS，再选一台或多台落地 VPS。入口默认使用 VLESS + REALITY，也可选 VLESS + WS + TLS 或 Hysteria2。每条链路使用独立的入口端口。留空时自动分配，也可以指定连续端口的起点。

点击「部署并验证链路」后，面板会在每个落地上创建独立 Shadowsocks 实例，或复用你选定的、已登记且正在运行的 SS 实例。面板从线路机检查落地 TCP 端口，并让入口从首次启动起就经对应 SS 转发。然后在落地机上查询公网 IPv4，再用本机真实客户端经入口请求同一 HTTPS 服务。两次结果一致后记录出口 IP、请求耗时和时间。该验证覆盖 TCP 上的 HTTPS 请求。

每条已验证链路可点「小火箭二维码」让 Shadowrocket 扫描入口，或下载 PNG。多条链路各有自己的码。全部通过后，点击「导出入口合集」即可取得每个出口对应的客户端节点。失败时可以查看具体步骤，修复后点击「复测与重试」。已创建的实例和凭据会保留。移除整组链路会卸载本组创建的实例，复用的 SS 继续运行。云厂商安全组需要放行客户端到入口对应的 TCP 或 UDP 端口，以及线路机到 SS 落地端口的流量。

## 功能及实现

| 模块 | 能做什么 |
|---|---|
| 实例 | 15 类入站，另有 VLESS + WS + TLS 预设。逐实例配置预览、YAML 附加字段、启停、开机启停、改端口、日志、实际出口测试、指定落地、单台及批量内核升级、失败恢复与手动回退。 |
| 出口与网络集成 | 服务端模板可配置 SOCKS、HTTP、WireGuard、MASQUE 和自定义 Mihomo 出站、出站组及分流。可引用另一实例作为落地，设置订阅备用地址或动态地址 API。WARP 支持本机或指定 SSH 机器发起注册，可携带 Zero Trust JWT；Cloudflare Tunnel 使用用户提供的 Token 部署独立服务。 |
| 用户与订阅 | 指定节点或按地区、标签、协议、名称正则动态授权；启用、停用、到期、用量额度、归零、链接轮换、自定义订阅路径、用户订阅页、二维码及客户端模板。配置变化在成功同步后生效。 |
| 流量与通知 | 仪表盘、节点流量趋势、用户 × 节点用量、额度阈值、到期提醒、计划报告和通知投递记录。支持 Apprise 渠道，包括 Telegram、Discord、Bark、SMTP 和 Webhook。 |
| 模板与规则 | 客户端和服务端 YAML 模板、GeoIP / GeoSite 标签、MMDB / ASN 更新、domain / ipcidr 规则编辑、MRS 编译和独立下载地址。客户端模板可用 `proxies: [$NODES]` 引用当前用户获准使用的节点。 |
| 证书 | PEM 导入及私钥匹配校验，ACME HTTP-01 或 Cloudflare / 阿里云 DNS / DNSPod 验证，绑定实例、到期检查、续期后重新同步。HTTP-01 需要域名的验证请求能到达运行签发工具的机器。 |
| 本地维护 | 加密备份、更换主密码、资料库整理、历史清理、REALITY 密钥生成、明暗主题、颜色配置与主题 JSON 导入、中英文界面。 |

新安装统一使用 **Mihomo**，旧记录继续兼容 **sing-box**。本机按需取得官方内核、规则编译工具与 lego，并校验发行包 SHA-256。本机 SSH 资料保存在 `~/.local/share/local-vps-panel/inventory.enc`。ACME 的账户、证书和私钥工作文件在同目录的 `acme/`，由文件系统权限保护。完整备份请同时保存资料目录、主密码和 SSH 私钥文件。

每个新实例的流量采集进程通过私有 Unix socket 读取内核计数，未开放新的公网管理端口。用户级计量采用活动连接采样，极短连接可能未计入用户明细。跨机额度属于采样后执行的限制，可能有采集与同步延迟。迁移前的 sing-box 实例保留原服务，仅新式实例具备这套计量能力。

## 开发与验证

`local-panel/ui/` 是 Vue 界面，`local-panel/app.py` 是本地 HTTP 服务入口。SSH 和节点部署逻辑分别在 `local-panel/remote.py` 和 `local-panel/install.sh`。管理页和订阅页的前端产物生成到 `local-panel/dist/`。

在仓库根目录运行：

```sh
npm ci
npm run build
python3 -m venv local-panel/.venv
local-panel/.venv/bin/python -m pip install -r local-panel/requirements.txt
local-panel/.venv/bin/python -m unittest discover -s local-panel -p 'test_*.py' -v
```

测试使用临时资料库。要运行协议内核的回环测试，请安装 OpenSSL 命令行工具，并将环境变量 `NODE_CONSOLE_KERNELS_DIR` 指向含有可执行的 `mihomo` 和 `sing-box` 的目录。缺少该环境变量时，这项测试会被跳过。
