# Windows 回传出现 NW-102264-5

如果详情连续出现主机连接、IPv6 监听就绪、随后断开，始终没有 `[data] connection from`，说明数据连接还没有到达应用。这个现象有多种可能原因。两台设备先接到同一家庭局域网，检查访客 Wi-Fi、无线客户端隔离和网卡 IPv6。

如果 Windows 防火墙拦截了便携版的入站连接，可以在自己信任的家庭网络上，打开管理员 PowerShell，进入当前版本的 `MoonSlot` 解压目录，执行以下命令。规则只对当前便携版的 Python、本地子网、专用网络配置文件和 TCP 1005 生效。

```powershell
$program = (Resolve-Path -LiteralPath '.\app\python\python.exe' -ErrorAction Stop).Path
New-NetFirewallRule -DisplayName 'MoonSlot PS5 transfer TCP 1005' -Direction Inbound -Action Allow -Program $program -Profile Private -Protocol TCP -LocalPort 1005 -RemoteAddress LocalSubnet
```

保持编辑器打开，在 PS5 重新搜索并选择 Save Garage。出现 `[data] connection from` 表示连接已到达数据端口。如果仍失败，反馈系统、连接方式，以及首次出现这行前后的日志。需要撤销规则时运行：

```powershell
Remove-NetFirewallRule -DisplayName 'MoonSlot PS5 transfer TCP 1005'
```

# The PS5 reconnects without starting the upload

If the command connection opens repeatedly but no data connection arrives on TCP port 1005, check that the computer and PS5 are on the same home network and that client isolation is disabled. Guest Wi-Fi may isolate devices. IPv6 must be enabled on the adapter connected to the console.

On a trusted Windows home network using the Private profile, a firewall rule can allow Save Garage to receive the PS5's connections from the local subnet: its control connection on TCP port 1004 and its data on TCP port 1005. If Windows Firewall is blocking this connection, open PowerShell as administrator in the extracted Save Garage folder and run:

~~~powershell
$program = (Resolve-Path -LiteralPath '.\app\python\python.exe' -ErrorAction Stop).Path
New-NetFirewallRule -DisplayName 'Save Garage PS5 TCP 1004-1005' -Direction Inbound -Action Allow -Program $program -Profile Private -Protocol TCP -LocalPort 1004-1005 -RemoteAddress LocalSubnet
~~~

Keep Save Garage open, then search again on the console. A line containing `[data] connection from` in the transfer log indicates that the connection reached the data listener.

To remove the rule:

~~~powershell
Remove-NetFirewallRule -DisplayName 'Save Garage PS5 TCP 1004-1005', 'Save Garage PS5 data TCP 1005' -ErrorAction SilentlyContinue
~~~

The rule in versions before 1.37.2 covered TCP 1005 only; the command above removes that one too.

# The PS5 shows a network error as soon as Save Garage is picked

Some PS5s (so far hardware-3 consoles on system software 14.23, such as the PS5 Pro and Slim) ask to get the save over IPv6. Save Garage then gives them the computer's link-local IPv6 address for the data, which some home networks, often on Wi-Fi, don't carry. Versions before 1.31.0 gave every PS5 the IPv4 answer instead. To try that, turn on **Send over IPv4** on the Send back step (Experimental). Show details lists how far the PS5 got: that it searched for Save Garage, its control connection, which answer it got, and its data connection.
