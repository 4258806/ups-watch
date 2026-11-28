# 停电管理专用虚拟机（Debian 13）— 建机步骤

## 规格

- 系统：Debian 13（与面板机一样，用 1TB 存储里现成的 `debian-13.4.0-amd64-DVD-1_2.iso`）
- 配置：1 核 / 1GB 内存 / 4GB 精简盘（放 1TB 数据存储上）
- 主机名：`ups-watch`
- 静态 IP：`192.168.1.21`（不走 DHCP、不依赖爱快）
- 网络：接爱快 LAN 所在的端口组（与面板机一样）
- 面板机不用再装脚本，保持干净；监测只跑在这台专用虚拟机上。

## 建机

1. ESXi 新建虚拟机：客户机类型选 Debian 12 64-bit（列表里没有 13，选 12 就行，跟面板机一样），
   1 核 / 512MB / 4GB 精简置备，ISO 选 1TB 存储里的 debian-13.4.0。
2. 安装：与面板机一样（英文、Asia/Shanghai、主机名 ups-watch、root 直接登录）。
3. 装完设静态 IP（网卡名先 `ip a` 看，一般是 ens192）：

```
auto ens192
iface ens192 inet static
    address 192.168.1.21
    netmask 255.255.255.0
    gateway 192.168.1.11
    dns-nameservers 223.5.5.5
```

```bash
systemctl restart networking
apt update && apt install -y open-vm-tools
```

## 部署脚本

按主 README 的步骤 3–6：建密钥（免密 SSH 到 ESXi 和 iStoreOS）、把 `ups-watch.sh` + `config`
拷到 `/opt/ups-watch/`（config 里填爱快密码和旁路由 IP）、装 service、启动、测试。
（测试方法同 README：先拔线 2 分钟看计数，不真关机。）

## ESXi 自启顺序

ESXi 主机 → 管理 → 系统 → 自动启动，顺序设成：

1. ups-watch（最先起，无延迟）
2. 爱快
3. Windows
4. iStoreOS
5. debian13 面板

中间各加 30–60 秒延迟。
