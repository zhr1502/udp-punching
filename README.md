# UDP Hole Punching Minimal Experiment

这是一个最小可运行的 UDP Hole Punching / NAT Traversal 实验。它包含：

- `rendezvous_server.py`：登记客户端看到的公网 `IP:Port`，并把双方地址交换给彼此。
- `client.py`：使用同一个 UDP socket 完成注册、打洞和后续心跳通信。

服务端只做 rendezvous，不转发客户端之间的后续数据。

## 运行方式

先在有公网可达 UDP 端口的机器上启动服务端：

```bash
.venv/bin/python rendezvous_server.py --host 0.0.0.0 --port 9999
```

在 Client A 上运行：

```bash
.venv/bin/python client.py --id A --target B --server-ip <server_public_ip> --server-port 9999
```

在 Client B 上运行：

```bash
.venv/bin/python client.py --id B --target A --server-ip <server_public_ip> --server-port 9999
```

如果本机有多张网卡，可以指定客户端绑定地址：

```bash
.venv/bin/python client.py --id A --target B --server-ip <server_public_ip> --server-port 9999 --bind-ip 192.168.1.10
```

客户端匹配成功后仍会用同一个 UDP socket 定期向 rendezvous server 重新注册，默认间隔是 5 秒：

```bash
.venv/bin/python client.py --id A --target B --server-ip <server_public_ip> --server-port 9999 --register-interval 5
```

不需要安装第三方包，只依赖 Python 3 标准库。

## 实验步骤

1. 确认服务端 UDP `9999` 端口已放行。
2. 启动 `rendezvous_server.py`。
3. 在两台客户端机器上分别启动 `client.py`，两端的 `--id` 和 `--target` 要互相对应。
4. 观察服务端日志，确认出现两端注册和匹配：

```text
REGISTER A from 1.2.3.4:50000
REGISTER B from 5.6.7.8:60000
MATCH A <-> B
{"peer_id": "A", "public_ip": "1.2.3.4", "public_port": 50000}
{"peer_id": "B", "public_ip": "5.6.7.8", "public_port": 60000}
```

5. 观察客户端日志，确认收到 peer 地址并开始发送 punch 包：

```text
LOCAL SOCKET 192.168.1.10:54321
REGISTERED
PEER B:
5.6.7.8:60000
SEND PUNCH
```

## 如何判断 Hole Punching 成功

成功时客户端会打印：

```text
RECV PUNCH
PUNCH SUCCESS
```

成功后客户端每秒向 peer 发送 heartbeat，并打印收到的数据：

```text
RECV 5.6.7.8:60000 {"type":"heartbeat","from":"B"}
```

如果两端都持续看到来自对方公网 `IP:Port` 的 heartbeat，说明后续通信没有经过 rendezvous server 转发，而是客户端之间的 UDP 通信已经打通。

如果一直只有 `SEND PUNCH`，没有 `PUNCH SUCCESS`，说明这组网络环境下可能没有打通。常见原因包括防火墙拦截、运营商 NAT 策略、对称 NAT、企业网出口策略或服务器/客户端 UDP 包被过滤。

## tcpdump / Wireshark 验证

服务端上验证它只接收注册包，不参与后续转发：

```bash
sudo tcpdump -ni any udp port 9999
```

客户端上按本地 UDP 端口抓包。端口从客户端启动时的 `LOCAL SOCKET` 日志获取：

```bash
sudo tcpdump -ni any udp port <local_port>
```

也可以按对端公网地址抓包：

```bash
sudo tcpdump -ni any udp and host <peer_public_ip>
```

Wireshark 过滤表达式示例：

```text
udp.port == <local_port>
```

或：

```text
ip.addr == <peer_public_ip> && udp
```

验证重点：

- 注册阶段：客户端向 rendezvous server 的 UDP `9999` 端口发包。
- 打洞阶段：客户端向对端公网 `IP:Port` 直接发送 `punch`。
- 成功后：客户端之间直接交换 `heartbeat`，服务端不应该看到这些 heartbeat。

## 如何观察 NAT 映射变化

服务端每次收到注册都会打印它看到的公网地址：

```text
REGISTER A from 1.2.3.4:50000
```

匹配时还会打印结构化记录：

```json
{"peer_id": "A", "public_ip": "1.2.3.4", "public_port": 50000}
```

观察方法：

1. 反复重启同一个客户端，比较服务端看到的 `public_port` 是否变化。
2. 切换网络，例如 WiFi、5G、有线网络，比较 `public_ip` 和 `public_port`。
3. 客户端保持运行时，观察同一个本地 socket 的公网映射是否稳定。
4. 对比服务端日志里的公网地址和对端客户端 `RECV <ip:port> ...` 里看到的来源地址。

如果服务端看到的 `IP:Port` 和 peer 实际收到数据时看到的来源 `IP:Port` 不一致，通常说明 NAT 映射可能与目标地址相关，这类环境下 UDP hole punching 更容易失败。

## public_port 变化时的现象

如果杀掉并重启某个客户端，服务端看到的 `public_port` 很可能变化：

```text
REGISTER B from 5.6.7.8:60000
REGISTER B from 5.6.7.8:60123
```

旧版本客户端拿到第一次 `PEER B: 5.6.7.8:60000` 后不会更新目标地址，因此可能出现：

- 未重启的一端能收到重启端的新 `punch`。
- 重启的一端收不到未重启端的数据，因为对方还在往旧端口发。

现在客户端会处理后续收到的 `peer` 消息。如果 peer 地址变化，会重新打印：

```text
PEER B:
5.6.7.8:60123
```

并重新发送一轮 `SEND PUNCH`。客户端也会继续用同一个 UDP socket 定期注册，保持 server 方向的 NAT 映射活跃，方便 server 把新的 peer 地址通知回来。

如果实际收到的对端来源地址和 server 给出的 peer 地址不同，客户端会打印：

```text
OBSERVED PEER B:
5.6.7.8:60124
```

这通常说明 NAT 映射可能与目标地址相关，需要结合 tcpdump/Wireshark 判断是否是 symmetric NAT 或 endpoint-dependent mapping。

## 注意事项

- 客户端只创建一个 UDP socket，并用它完成注册、打洞和 heartbeat。
- 服务端不会转发 `punch` 或 `heartbeat`。
- 本实验用于验证具体网络组合是否支持 UDP hole punching；失败不代表代码一定有问题。
- macOS 上抓包接口可以从 `ifconfig` 查看，常见 WiFi 接口是 `en0`。
