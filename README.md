# ILA Scope (v0.6.2)

A self-contained web-based **FPGA Vivado ILA Spectrum Analyzer & Multi-Modulation EVM Demodulator** for RF / mixed-signal / digital IC debugging.

一款面向射频、混合信号与 FPGA 调试场景的**通用 Vivado ILA 频谱分析与多制式 EVM 解调工具**。通过本地轻量 Web 服务把 Vivado ILA 导出的 I/Q 原始数据变成实时频谱仪、时域观察窗和星座图/EVM 分析仪；也可完全离线导入 CSV 使用，无需连接硬件板卡。

---

## Key Features / 核心功能

- **Multi-Source & Multi-Channel (up to 16 channels)**：支持多路 I/Q 信号配置；同 ILA 核兼容通道自动复用一次采集，不同配置按组串行抓取并严格保持来源隔离。
- **Spectrum & Time-Domain Analysis**：支持复数 FFT（真 dBFS 标定，不将主峰归一化为 0 dBFS）、多帧线性功率平均（1–400）、窗函数与 RBW 显示、Marker / 杂散 / 噪底读数，以及瞬态 I/Q 时域波形查看。
- **Multi-Modulation Constellation & EVM**：
  - 支持 **BPSK、QPSK、OQPSK、8PSK、π/4-DQPSK、D8PSK、π/8-D8PSK（实验）** 以及 **16 / 32 / 64 / 128 / 256QAM**。
  - 差分制式支持符号星座与差分星座切换（EVM 始终在差分域计算），可选去直流、I/Q 镜像抑制与 LS 均衡（前半帧估参、后半帧评分）。
- **Hardware & JTAG Safety Boundaries**：
  - 不烧写 bitstream、不写芯片寄存器、不修改 FPGA 物理时钟。
  - JTAG 归属三态监管 + 连续失败退避熔断 + 整树进程释放确认 + 逐帧 I/Q 完整性校验与原子发布。
- **Offline & Intranet Friendly**：支持纯离线 CSV 回放、无 `structuredClone` 的旧版内网浏览器兼容，以及 PyInstaller 独立 Windows EXE 打包。

---

## Screenshots / 界面预览

All screenshots below are captured directly from the ILA Scope v0.6.2 Web UI running on the included synthetic demo CSVs (`examples/generate_demo_csv.py`).

### Spectrum & Time-Domain Waveform (复数 FFT 频谱与时域波形)

![ILA Scope Spectrum & Waveform](docs/images/ui_spectrum_waveform.png)

### 256QAM Constellation & EVM (256QAM 星座图与 EVM 测量)

![ILA Scope 256QAM EVM](docs/images/ui_evm_256qam.png)

### π/8-D8PSK Experimental Mode (π/8-D8PSK 实验模式：16 点符号星座 + 差分域 EVM)

![ILA Scope pi/8-D8PSK EVM](docs/images/ui_evm_pi8_d8psk.png)

---

## Quick Start (No FPGA Needed) / 零硬件快速上手

### 1. Install Dependencies

```bash
pip install numpy scipy matplotlib pyyaml
```

### 2. Generate Synthetic Demo CSVs

```bash
python examples/generate_demo_csv.py --out-dir demo_data
```

This generates clean synthetic Vivado ILA CSV files (`tone_spectrum.csv`, `qpsk_demo.csv`, `qam256_demo.csv`, `pi8_d8psk_demo.csv`) with standard Vivado two-row headers (`Radix - ...`).

### 3. Launch Web UI

```bash
python -m ila_scope.app --profile profiles/example_iq.yaml --csv demo_data/tone_spectrum.csv --port 8791
```

Then open `http://127.0.0.1:8791` in your browser, switch to **Offline Mode** (离线模式), and load any generated CSV to inspect the spectrum, transient waveform, constellation, and EVM.

---

## Running Offline Regression Tests / 运行离线回归测试

```bash
python ila_scope/tests/run_offline_tests.py
python test_spectrum_core.py
python -m unittest discover -s tests
```

---

## Version Notes (v0.6.2)

- Based on the v0.6.1 feature set (including experimental **π/8-D8PSK** demodulation with 16-point symbol / 8-point differential constellation toggle and browser compatibility fixes).
- Full open-source sanitization: removed all project-specific profiles, internal paths, hardware serials, and board-specific defaults; added generic `profiles/example_iq.yaml` and synthetic demo CSV generator (`examples/generate_demo_csv.py`).
- **Validation boundary**: π/8-D8PSK mode is experimental and verified on synthetic waveforms only; hardware JTAG capture and board-level refresh throughput depend on your local Vivado version, JTAG cable, and FPGA design.

---

## Documentation

- Step-by-step illustrated User Guide (Chinese, recommended for first-time users): [docs/user-guide.md](docs/user-guide.md) | Word version: [docs/ila_scope_user_guide_V0.6.docx](docs/ila_scope_user_guide_V0.6.docx)
- Detailed technical manual (Chinese): [docs/ila-scope-manual.md](docs/ila-scope-manual.md)
- Windows packaging notes: [packaging/windows/README.md](packaging/windows/README.md)

## License

[MIT](LICENSE)
