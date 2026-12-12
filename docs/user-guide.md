# ILA Scope 图文操作指南（User Guide）

> 本指南对应同目录下的 Word 版 [`ila_scope_user_guide_V0.6.docx`](ila_scope_user_guide_V0.6.docx)，按首次运行、Profile 设置、多通道采集、频谱分析、EVM 解调与常见报错的顺序给出逐步图文操作指引。

## 版本历史（Revision History）

| Version | Author | Description of Change | Date |
| --- | --- | --- | --- |
| 0.3 | whilewing | 初始版本 | 2023-10-26 |
| 0.4 | whilewing | 新增硬件扫描功能；新增刷新功能；解决切换 ILA 数据不刷新的 bug；新增 mark noise 功能 | 2026-11-02 |
| 0.5 | whilewing | 新增多信号通道显示功能 | 2026-11-06 |
| 0.6 | whilewing | 新增 EVM 解调功能 | 2026-11-09 |

---

## 一、首次运行

### 1. Profile 设置

> **注意**：连接 FPGA 实时抓数时，本软件必须在有 **Vivado 完整安装** 的环境下运行（离线 CSV 分析不需要 Vivado）。

1. 双击运行 `start_ila_scope`：

![双击 start_ila_scope](images/user-guide/step01.png)

2. 在弹出的 PowerShell / 命令行窗口中输入 `vivado.bat` 的路径：

![输入 vivado.bat 路径](images/user-guide/step02.png)

3. 如果不知道 Vivado 安装路径，可以在开启 Vivado GUI 后，打开 Windows 任务管理器，找到 `vivado` 进程右键查看「属性」：

![通过任务管理器查找 Vivado 路径](images/user-guide/step03.png)

`vivado.bat` 通常位于安装目录的 `bin` 文件夹下（例如 `D:\Xilinx\Vivado\2019.1\bin\vivado.bat`），请务必确认路径正确。

4. 完成路径配置后会自动弹出 Web 页面端，点击进入配置界面。注意：服务会同时在后台打开 `hw_server` 和 `ila_scope` 窗口，使用期间请保持后台窗口运行：

![Profile 公共配置与硬件扫描](images/user-guide/step04.png)

- ① 设置好当前 bitstream 配套的 **LTX 文件** 完整路径；
- ② 点击 **扫描硬件**，软件会自动枚举所有匹配的 ILA 核和探针信号（约半分钟）。

5. 扫描完成后，按需求选择想要分析的信号通道：

![选择信号通道与 I/Q 探针](images/user-guide/step05.png)

选择并填写 I/Q 信号与采集条件探针。注意：**原始采样率 Fs** 要与实际等间隔存点速率保持一致。完成设置后，请务必点击 **「保存当前 Profile」**。

---

### 2. 多通道采集

![启用多通道采集](images/user-guide/step06.png)

在「频谱 / 分析配置」中：
- ① 设置启用观测的信号通道数；
- ② 点击 **应用通道**。

应用后，在 Profile、频谱配置和频谱显示区域都会对应出现所设通道数量的独立配置卡片：

![多通道独立配置](images/user-guide/step07.png)

参考上一节「Profile 设置」为每个通道配置需要观测的信号，然后点击 **保存当前 Profile** 即可。

> **注意**：启用多通道采集会增加数据采集量，相应降低频谱刷新速率。

---

### 3. 实现频谱分析

![频谱分析配置](images/user-guide/step08.png)

在「频谱 / 分析配置」中配置好抽取倍数 `D`，然后点击 **应用本通道**：
- `Fs` 为 Profile 设置中的原始采样率；
- **杂散个数** 会自动在频谱中标记峰值杂散；
- **频谱平均** 会对多次采集的频谱做功率平均，提高频谱平滑度。

点击 **「恢复采集与刷新」**，等待约 30 秒，如果看到如下界面则表示运行成功：

![频谱与时域波形运行成功界面](images/user-guide/step09.png)

如果中途需要执行 FPGA 烧写操作或修改 Profile，需要先释放 JTAG——点击 **「释放 JTAG 并冻结」** 即可：

![释放 JTAG 并冻结](images/user-guide/step10.png)

> **重要**：修改 Profile 时，必须先点击 **「释放 JTAG 并冻结」** → 修改并保存 Profile → 再点击 **「恢复采集与刷新」**。

---

### 4. EVM 分析

![EVM 分析模式设置](images/user-guide/step11.png)

按界面顺序配置：
1. 选择 **EVM 模式**；
2. 选择要分析的 **信号通道**；
3. 填写 **符号率** 和 **RRC 滚降系数**；
4. 可按需自定义均衡和是否去 DC；
5. 当界面出现图中的运行提示时，表示正在进行解调分析；
6. 可通过下拉菜单选择调制方式，支持：`BPSK`、`QPSK`、`OQPSK`、`8PSK`、`16QAM`、`32QAM`（十字形）、`32QAM-RECT`（8×4 矩形）、`64QAM`、`128QAM`（十字形）、`128QAM-RECT`（16×8 矩形）、`256QAM`（以及 v0.6.1+ 差分调制与实验性 `π/8-D8PSK`）。

解调完成后的星座图与关键指标如下：

![EVM 解调结果与星座图](images/user-guide/step12.png)

> **提示**：点数越多、调制阶数越高，解调耗时越长；耗时也会受本机内存与 CPU 性能影响。

---

### 5. 首次配置完成后如何修改配置参数

- `vivado.bat` 路径配置位于：`~\ILA_Scope\config`
- Profile 配置文件位于：`~\ILA_Scope\profiles`

---

## 二、常见报错排查

### 1. 抽取率 / 采样率不对应

![抽取率不对应现象](images/user-guide/step13.png)

**原因**：在 ILA 采集方式中设置成了「一直采集（连续 / ALWAYS）」，即按快时钟连续存点：

![错误设置为一直采集](images/user-guide/step14.png)

**解决方法**：将采集方式改为 **「条件采集（按条件存点）」**，并确认 **采集条件探针**（如数据有效/时钟使能信号）设置正确。

### 2. 采集核错误

![采集核错误提示](images/user-guide/step15.png)

**原因**：通常是选错的 ILA 核（例如 `hw_ila_1` 与 `hw_ila_2` 混淆），当前 ILA 核里找不到所填名称对应的探针管脚：

![核对 ILA 核名与探针归属](images/user-guide/step16.png)

**解决方法**：对照硬件扫描结果，将 **ILA 核名** 改为实际包含目标 I/Q 探针的核，保存 Profile 后重新采集。
