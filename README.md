# N100 停电自动关机（ups-watch）— 部署步骤

> 以下 IP 均为示例（192.168.1.x），请换成你自己的内网 IP。

> **脚本装在哪台机器上：停电管理专用虚拟机 ups-watch（192.168.1.21），不是面板机、不是 ESXi 主机本身，也不是爱快/旁路由。**
> 下面所有"ups-watch 虚拟机上"的操作都是指这台；面板机保持干净；只有"ESXi 开 SSH"和"加密钥到 ESXi"这两步是在 ESXi 那边做。

## 方案（B方案：问爱快 WAN2 状态，2026-11-29 定）

- 信号：没接 UPS 的 **adsl3 光猫**。停电它就断电，爱快 WAN2（adsl3）随之掉线。
- 监测：ups-watch 专用虚拟机（192.168.1.21）上跑 `ups-watch.sh`，每 30 秒调一次爱快网页接口（`POST /Action/login` + `POST /Action/call`，只读查询，不改爱快配置），查 WAN2 状态。
  - 登录加密：`passwd`=MD5(明文)小写 hex，`pass`=Base64("salt_11"+明文)；成功 Result=10000 返回 session cookie，调用返回 10014 时自动重新登录。
  - WAN 状态取 `lan` 的 `ether_info`，按 interface（wan2）找对应网口读 `link`（1=通，0=断）。注意：`homepage` 的 `wan_stat` 在爱快 3.7.19 上返回 30006 不可用；`wan show` 的 pppoe_status 也不可信。首次部署先跑 probe 确认。
- 触发：WAN2 **连续断开满 5 分钟**才关机（UPS 续航约 20 分钟，关机需 2–4 分钟，余约 10 分钟）。
  - 5 分钟以内的停电，UPS 直接扛过去，主机不用关。
  - 光猫重启（约 2 分钟）、插拔网线都不会误触发。
- 关机：先 SSH 优雅关闭 iStoreOS，再 `esxcli system shutdown poweroff` 关 ESXi。各虚拟机关机方式不同：

| 虚拟机 | 关机方式 | 说明 |
| --- | --- | --- |
| debian13 面板 | open-vm-tools 优雅关机 | 面板数据库、密钥都在这台，必须安全关 |
| iStoreOS 旁路由 | SSH `poweroff` 优雅关机 | OpenWrt 支持 SSH（config 里填旁路由 LAN IP，不填则跳过） |
| 爱快主路由 | ESXi 直接断电 | 无 VMware Tools、无 SSH；路由器系统按断电设计，正常使用中突然断电一般不会丢配置（记得先备份配置） |
| Windows 服务器 | ESXi 直接断电 | 无 VMware Tools；有重要数据的话请先装 Tools 再纳入保护 |
| ups-watch 本身 | open-vm-tools 优雅关机 | 自启顺序第 1 = 关机顺序最后 |

> 旧的 A方案（空闲口直通、监测网口链路）已放弃，B方案不用认是哪个口、不改接线、不重启路由。

## 前置（必须先做，不然关机后恢复不了）

1. **BIOS 断电自启**：用户已设好（2026-11-29 00:48 确认 N100 来电自动启动）。
2. **ESXi 虚拟机自启**：ESXi 主机 → 管理 → 系统 → 自动启动，打开；顺序：ups-watch → 爱快 → Windows → iStoreOS → debian13，中间各加 30–60 秒延迟。

## 部署步骤

### 1. 爱快密码（用户自己在虚拟机上填，不经过聊天）

爱快管理员密码只存在 ups-watch 虚拟机本地的 `/opt/ups-watch/config`（600 权限），只用来在局域网内只读查询爱快状态。部署时在虚拟机上编辑 config，把 `IKUAI_PASS=""` 填上。账号默认 `admin`，WAN 口默认 `wan2`（adsl3），不对再改。

### 2. ESXi 开 SSH

ESXi 主机 → 管理 → 服务 → TSM-SSH → 启动，启动策略设为"随主机启动而启动"。

### 3. ups-watch 虚拟机上建密钥（免密 SSH 到 ESXi 和 iStoreOS）

```bash
ssh-keygen -f /root/.ssh/esxi_ups_watch -N ""
cat /root/.ssh/esxi_ups_watch.pub
```

把公钥内容追加到 ESXi 的 `/etc/ssh/keys-root/authorized_keys`（权限 600），以及 iStoreOS 的 `/etc/dropbear/authorized_keys`，测试：

```bash
ssh -i /root/.ssh/esxi_ups_watch root@192.168.1.10 "esxcli network nic list"
ssh -i /root/.ssh/esxi_ups_watch root@<旁路由IP> "echo ok"
```

### 4. 检查 open-vm-tools（ups-watch 自身优雅关机靠它；面板机的已确认 active，2026-11-29）

```bash
systemctl status open-vm-tools || apt install -y open-vm-tools
```

### 5. 部署脚本

```bash
mkdir -p /opt/ups-watch
# 把 ups-watch.sh、ups-watch-ikuai.py、config 拷到 /opt/ups-watch/
# config 里填好 IKUAI_PASS（见第 1 步）；ISTOREOS_HOST 填旁路由 LAN IP，不填跳过
chmod +x /opt/ups-watch/ups-watch.sh /opt/ups-watch/ups-watch-ikuai.py
chmod 600 /opt/ups-watch/config /root/.ssh/esxi_ups_watch
cp ups-watch.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ups-watch
tail -f /var/log/ups-watch.log
```

### 6. 先跑 probe，确认 WAN 状态字段（首次部署必做）

```bash
python3 /opt/ups-watch/ups-watch-ikuai.py probe
```

看输出里 `homepage wan_stat` 那段，找到 `wan2`（adsl3）那条记录，确认状态字段能被识别（脚本会把 `up`/`down` 打印出来；若显示 unknown，把 probe 的原始 JSON 贴出来再调解析）。确认无误后再启动服务。

### 7. 测试（先只测检测，不真关机）

拔掉 adsl3 光猫网线 2 分钟，看日志里计数在涨；插回去，看计数清零。确认无误后，可选全流程测试：把 config 的 `THRESHOLD_SECONDS` 临时改成 120，重启服务，拔线等关机（人在旁边，事后手动按开机键恢复，顺便验证 BIOS 自启 + ESXi 自启是否生效），测完改回 300。

### 8. 维护开关

要重启光猫、拔线维护时，先挂上开关，免得误触发：

```bash
touch /opt/ups-watch/maintenance   # 暂停监测
rm /opt/ups-watch/maintenance     # 恢复监测
```

## 已知缺口

- **5–20 分钟的停电**：关机时 UPS 还在供电，来电后主机不会自己开机，得手动按一下。更短的直接扛过去，更长的电池耗尽反而能自启。
- 想彻底消除这个缺口，以后可以加 Mac 自动开机 + WoL 唤醒（Mac 设"断电后自动开机"，来电后发 WoL 包叫醒 N100），现在先不做。
- 脚本的安全保护：启动后从未见过 WAN Up 时不计数（防止 WAN 口配错导致误关机）；爱快接口查不到时返回 unknown、不计数（不停电时爱快挂了不会误关机，但反过来——停电时若爱快网页本身挂了，这次就检不出）；状态保存在 `/var/lib/ups-watch/`，脚本重启后接着计。
