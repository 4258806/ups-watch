#!/bin/bash
# ups-watch.sh — N100 停电监测：adsl3（WAN2）断开满阈值后，优雅关闭 ESXi 主机
# 运行位置：停电管理专用虚拟机 ups-watch（10.10.10.21），systemd 服务常驻
# 原理（B方案）：没接 UPS 的 adsl3 光猫断电 → 爱快 WAN2 掉线 → 每 30 秒问一次爱快 API → 连续 N 分钟 → SSH 关机
# 检测走爱快网页接口（只读查询，不改爱快配置）；密码只存在本机 config 里（600），由用户自己填
set -u

CONFIG="/opt/ups-watch/config"
LOG="/var/log/ups-watch.log"
MAINT_FLAG="/opt/ups-watch/maintenance"
STATE_DIR="/var/lib/ups-watch"
HELPER="/opt/ups-watch/ups-watch-ikuai.py"

# 默认值（config 文件可覆盖）
IKUAI_URL="http://10.10.10.11"
IKUAI_USER="admin"
IKUAI_PASS=""             # 爱快管理员密码，用户自己在虚拟机上填进 config（600），不经过聊天
IKUAI_WAN="wan2"          # adsl3 主线路对应的 WAN 口
ESXI_HOST="10.10.10.10"
ESXI_KEY="/root/.ssh/esxi_ups_watch"
THRESHOLD_SECONDS=300     # 连续断线 5 分钟触发（UPS 续航约 20 分钟，关机需 2–4 分钟）
POLL_SECONDS=30
ISTOREOS_HOST=""          # 旁路由 LAN IP，填了才会在关 ESXi 前先 SSH 优雅关 iStoreOS；留空跳过
ISTOREOS_KEY="/root/.ssh/esxi_ups_watch"   # 与 ESXi 共用同一把密钥即可

[ -f "$CONFIG" ] && . "$CONFIG"

mkdir -p "$STATE_DIR"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" | tee -a "$LOG"; }

save_state() {
  echo "$seen_up" > "$STATE_DIR/seen_up"
  echo "$down_seconds" > "$STATE_DIR/down_seconds"
}

if [ -z "$IKUAI_PASS" ]; then
  log "错误：IKUAI_PASS 未配置，请先在 $CONFIG 里填爱快管理员密码（本机上自己填），脚本退出"
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  log "错误：未找到 python3，脚本退出"
  exit 1
fi

if [ ! -x "$HELPER" ]; then
  log "错误：未找到检测助手 $HELPER，脚本退出"
  exit 1
fi

ssh_esxi() {
  ssh -i "$ESXI_KEY" -o BatchMode=yes -o ConnectTimeout=5 \
      -o StrictHostKeyChecking=accept-new root@"$ESXI_HOST" "$@"
}

link_status() {
  # 返回 up / down / unknown（问爱快 WAN2 状态；unknown 时不计数）
  local out
  out=$(python3 "$HELPER" check 2>>"$LOG") || { echo unknown; return; }
  case "$out" in
    up|down|unknown) echo "$out" ;;
    *) echo unknown ;;
  esac
}

seen_up=$(cat "$STATE_DIR/seen_up" 2>/dev/null || echo 0)
down_seconds=$(cat "$STATE_DIR/down_seconds" 2>/dev/null || echo 0)
ssh_fail=0

log "ups-watch 启动：监测爱快 $IKUAI_WAN（adsl3），阈值 ${THRESHOLD_SECONDS}s，轮询 ${POLL_SECONDS}s（已恢复状态：seen_up=$seen_up，down_seconds=$down_seconds）"

while true; do
  if [ -f "$MAINT_FLAG" ]; then
    log "维护模式（$MAINT_FLAG 存在），暂停计数"
    down_seconds=0
    save_state
    sleep "$POLL_SECONDS"
    continue
  fi

  st=$(link_status)
  case "$st" in
    up)
      ssh_fail=0
      if [ "$down_seconds" -gt 0 ]; then log "WAN 恢复，计数清零（此前断开 ${down_seconds}s）"; fi
      down_seconds=0
      seen_up=1
      save_state
      ;;
    down)
      ssh_fail=0
      if [ "$seen_up" -eq 0 ]; then
        log "WAN Down，但启动后从未见过 Up（可能 WAN 口配错），不计数"
      else
        down_seconds=$((down_seconds + POLL_SECONDS))
        save_state
        log "WAN Down，已持续 ${down_seconds}s / ${THRESHOLD_SECONDS}s"
        if [ "$down_seconds" -ge "$THRESHOLD_SECONDS" ]; then
          log "触发关机：WAN 连续断开满 ${THRESHOLD_SECONDS}s"
          # 先优雅关闭 iStoreOS 旁路由（OpenWrt，可 SSH 关机）
          if [ -n "$ISTOREOS_HOST" ]; then
            log "正在优雅关闭 iStoreOS（$ISTOREOS_HOST）..."
            if ssh -i "$ISTOREOS_KEY" -o BatchMode=yes -o ConnectTimeout=5 \
                -o StrictHostKeyChecking=accept-new root@"$ISTOREOS_HOST" "poweroff" 2>/dev/null; then
              log "iStoreOS 关机命令已发送"
            else
              log "警告：iStoreOS 关机命令失败，继续关 ESXi"
            fi
            sleep 30
          fi
          # 注意：esxcli system shutdown poweroff 要求主机先进维护模式，否则失败；
          # 直接用 poweroff 不需要维护模式（2026-12-02 真机演练三次失败后改用）
          if ssh_esxi "poweroff"; then
            log "已发送关机命令，本虚拟机随后会被 ESXi 正常关闭"
          else
            log "关机命令发送失败！"
          fi
          # 关机命令已发，等 120 秒看主机是否开始关闭；若仍在运行则退出，由 systemd 重启本脚本
          sleep 120
          log "关机命令发出 120s 后主机仍在运行，退出（systemd 会重启本脚本，状态已保存）"
          exit 1
        fi
      fi
      ;;
    *)
      ssh_fail=$((ssh_fail + 1))
      log "警告：无法查询 WAN 状态（爱快接口/登录失败 ${ssh_fail} 次），本次不计数"
      ;;
  esac
  sleep "$POLL_SECONDS"
done
