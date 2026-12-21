# Claude fixed egress after reboot

在 Linux 上，系统 TUN 可能接管两个本地固定代理到各自服务器的 TCP 连接。即使本地端口正在监听，出口探测仍可能在 TLS 握手时断开，Claude Code 也可能显示 529。单凭 529 无法判断故障位置。

## Diagnosis

先运行本机已有的 `claude-account-pin resolve <账号别名>`，CU 使用 `cu:<profile-id>`。检查绑定和配置完整性。身份、配置摘要或绑定异常时停止，不修改绑定。仅在固定代理连接失败、且经物理网卡访问同一代理能验证原出口时使用下面的修复。

## NetworkManager

以下 Bash 示例适用于两个上游均使用 TCP 8443 的有线连接。先用 `nmcli device status` 核对网卡。两个地址取自已经核验的本地固定代理配置中的服务器 IPv4 地址，不能用 API 地址代替。先检查 `ip -4 rule` 和连接已有规则。示例优先级应空闲且排在 TUN 规则之前。已配置时跳过写入。

```bash
read -rp 'Wired interface: ' dev
read -rp 'Company proxy IPv4: ' company
read -rp 'Personal proxy IPv4: ' personal
profile=$(nmcli -g GENERAL.CON-UUID device show "$dev")
nmcli -g ipv4.routing-rules connection show uuid "$profile"
ip -4 rule
rules=("priority 8891 to ${company}/32 ipproto 6 dport 8443 table 254"
       "priority 8892 to ${personal}/32 ipproto 6 dport 8443 table 254")
add=(+ipv4.routing-rules "${rules[0]}" +ipv4.routing-rules "${rules[1]}")
nmcli device modify "$dev" "${add[@]}"
for server in "$company" "$personal"; do
  ip -4 route get "$server" ipproto tcp dport 8443
  ip -4 route get "$server" ipproto tcp dport 443
done
```

确认 8443 走物理网卡，443 保持原路径。分别用两条线路的账号执行固定 IP 校验，全部通过后再持久化。校验失败时撤掉临时规则。不要关闭 TUN、切换账号出口或修改代理配置摘要。

```bash
nmcli connection modify uuid "$profile" "${add[@]}"
nmcli -g ipv4.routing-rules connection show uuid "$profile"
```

重新连接或重启后，重复路由查询和固定 IP 校验，再从正常 Claude CLI 入口验证回复。持久化配置回读只能证明写入成功。

## Rollback

在同一个 Bash 会话中仅移除本次添加的两条规则。若只测试了临时规则，跳过第一条 nmcli 命令。

```bash
remove=(-ipv4.routing-rules "${rules[0]}" -ipv4.routing-rules "${rules[1]}")
nmcli connection modify uuid "$profile" "${remove[@]}"
nmcli device modify "$dev" "${remove[@]}"
```
