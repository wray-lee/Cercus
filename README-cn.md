# Cercus

**Cercus** 是一个面向高时间精度生物行为学与神经科学实验的多进程、闭环刺激控制框架。系统基于 Master-Worker 架构，实现了 UI 调度、视觉渲染、硬件遥测与数据持久化的物理级解耦。

---

# 第一部分 — 研究者使用指南

## 1. 架构概览与核心特性

Cercus 强制执行单向数据流与功能隔离，包含以下子系统：

- **主控面板** (`src/ui/app.py`)：基于 NiceGUI 的桌面应用（通过 pywebview 本地窗口），负责参数配置、动态表单生成与实时状态监控。同时提供只读**网页监控** (`/monitor`)，可从局域网内任意浏览器访问。
- **纯逻辑计算核** (`src/models/paradigm.py`)：数学模型层。基于时间差与硬件反馈输出标准化渲染指令流。
- **无状态渲染引擎** (`src/core/render.py`)：执行基础几何绘制指令（支持 `circle`, `rect`, `element_array` 等渲染类型），不维护状态。
- **异步硬件驱动** (`src/core/hardware.py`)：处理高频传感器数据采集与触发信号下发。
- **双轨数据记录** (`src/core/logger.py`)：分离高频运动学遥测数据与低频实验事件流。

### 执行模式

| 模式                        | 行为                                                                                          |
| --------------------------- | --------------------------------------------------------------------------------------------- |
| **Auto（自动）**            | 基于设定的 ITI/ISI 区间全自动连续执行实验流程。                                               |
| **Manual（手动）**          | 在 ITI 结束后渲染进程安全挂起，等待外部按键（`Space`）精准触发单次试次。                      |
| **Kinematic（运动学触发）** | 当运动学触发条件满足时（如移动距离、角度或速度阈值），试次自动启动。阈值在主控面板中配置。 |

## 2. 环境安装与运行

建议在隔离的虚拟环境（如 Conda）中运行本系统，安装核心依赖项：

```bash
pip install -r requirements.txt
```

执行入口文件启动控制台：

```bash
python main.py
```

本地桌面窗口自动打开。只读监控页面可从局域网内任意浏览器访问 `http://<你的IP>:8000/monitor`。

### 每次开采前：阀门检查

固件会静默丢弃延时超过 `MAX_DELAY_MS`（60000 ms）的 `<DIR,DELAY_MS>` 命令：阀门不动作，也不会有任何报错。`src/workers/stimulus_worker.py` 里的 `FIRMWARE_MAX_DELAY_MS` 必须与固件取值一致；session 内只要有更长的延时，开始时就会被拒绝，报 `Preflight failed: ...`。

刷板后、每次开采前，在仓库根目录用 psychopy 环境运行 `python .scratch/w180-valve-check/run_w180.py <串口> tmp/w180-check`。它在真实屏幕和阀门上跑两个纯风试次：W100（delay 5729 ms，对照）和 W180（delay 10312 ms），两个都必须报 `valve ON`。W180 在旧固件（上限 10000 ms）下会被丢弃，所以它同时能验证新固件是否已刷上；若 W100 就不出风，则是串口、photodiode 或阀门链路的问题。

每条风命令都会记为 `wind_cmd_queued` 事件（字段 `cmd`、`dir`、`delay_ms`；`timestamp` 为交给串口线程发送队列的时刻（试次时钟）；队列满时命令会被静默丢弃），用于逐试次核对实际发出的延时。固件的 15 s `ARM_TIMEOUT_MS` 只管 arm 到 photodiode T0 这一段（loom 或 baseline 的第一帧就点亮同步方块，所以约等于试次第一个 `phase_transition` 之后一帧）；T0 之后的 `DELAY_MS` 倒计时没有超时。

## 3. 内置实验范式

以下范式已内置，可通过主控面板下拉菜单动态装载：

| 范式                               | 说明                                                                                                               |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| **Looming（多模态逼近）**          | 视觉 + 风场多模态逼近刺激。包含纯视觉与纯风场基线，以及 8 组从 TTC -541ms 到 +200ms 梯度风场标定的多感觉融合条件。 |
| **ClassicLooming（经典视觉逼近）** | 纯视觉参数化逼近模型。支持动态配置碰撞比（l/v ratio）、起始/终止视角及左右呈现逻辑。                               |
| **OpticFlow（光流场）**            | 矢量化粒子运动模型。支持配置速度、密度、相干性与运动方向。                                                         |
| **MovementTrace（运动轨迹）**      | 利萨茹曲线轨迹跟踪。支持配置 X/Y 轴频率、振幅与拖影长度。                                                          |
| **Grating（光栅）**                | 正弦光栅刺激。支持静态与漂移模式，可配置空间频率、时间频率、方向与对比度。                                         |
| **SingleLooming（单屏逼近）**      | 单屏居中逼近刺激。包含与 Looming 相同的多模态条件，适用于单显示器实验环境。                                        |
| **Blank（空白）**                  | 无刺激 — 仅硬件追踪。用于基线记录。                                                                                |
| **Wind（风场）**                   | 纯风场刺激，不渲染视觉内容。可配置起始延迟，并保留固定的风场后记录窗口。                                             |

## 4. 物理空间校准

校准由外部工具完成，生成 `calibration_cfg.json` 文件（3×3 解耦矩阵）。

主控面板提供 **校准矩阵** 面板（可折叠）：
1. 启动时自动从 `calibration_cfg.json` 加载矩阵。
2. 显示 3×3 矩阵数值。
3. 支持重新加载和应用矩阵，后续实验时注入硬件守护进程。

## 5. 修改默认参数

您可以直接编辑源文件来永久更改默认值，免去每次启动面板后重复填写的繁琐。

### 修改默认加载的范式

打开 `src/models/paradigm.py`，滚动至文件最底部的 `PARADIGM_REGISTRY` 字典，将最常用的范式移到第一行。

### 修改全局默认参数（被试ID、分辨率、ITI/ISI 等）

固定字段的默认值在 `src/ui/components/config_panel.py` 中设置。编辑对应 `ui.input()` 或 `ui.number()` 控件的 `value=` 参数。Session Start 与 Total Sessions 不属于固定字段，由各范式声明（见下文）。

### 修改范式专属参数（对比度、空间频率、运动速度等）

打开 `src/models/paradigm.py`，找到目标范式类，定位其 `get_parameter_schema(cls)` 方法，修改 `"default"` 值。Session Start 与 Total Sessions 由各范式的 `get_session_schema(cls)` 声明（LV Grid 固定为其 4 个 session）。

## 6. 数据产出规范

双轨记录文件于 `data/` 目录自动生成，基于 `global_trial_id` 与时间戳对齐：

1. **`{Subject}_session_{n}_events.csv`** — 低频实验状态事件流。
2. **`{Subject}_session_{n}_kinematics.csv`** — 高频闭环遥测矩阵。

两个文件共享 `global_trial_id` 作为关联键。

## 7. 网页监控

主控面板内置 Web 服务器（NiceGUI + uvicorn），局域网内任意浏览器均可访问。

### 访问方式

- 监控地址在启动时打印，例如 `Monitor available at: http://<host>:8000/monitor`。
- 服务绑定 `0.0.0.0:8000`。
- 主控面板桌面窗口通过 token 保护 —— 浏览器访问 `/dashboard` 会被拒绝。

### 显示内容

- **实时状态**：相位徽章、会话/试次进度、工作进程状态与状态行。
- **刺激孪生视图**：画布重放刺激渲染指令。
- **运动轨迹**：画布绘制近期路径与当前朝向箭头，并显示 θ/ω/D 运动学指标。
- **校准矩阵**：当前 3×3 解耦矩阵。
- **配置**：全部参数，含动态范式参数。
- **判定表格**：试次后行为分类结果。

### 注意事项

- 浏览器与实验机须处于同一网络。
- 监控页面为严格只读 —— 不暴露任何 start/stop 控制。
- 关闭桌面窗口将关闭服务器。

---

# 第二部分 — 开发者指南

## 1. 框架扩展：添加新范式

扩展新实验范式无需修改底层渲染引擎或控制流代码。所有开发均限定在 `src/models/paradigm.py` 中完成。

详见英文版 README.md 的 Part II — Developer Guide。

## 2. UI 架构

```
src/ui/
├── app.py              # NiceGUI 入口：ui.run(native=True)、token、路由
├── controller.py       # ExperimentController — worker 生命周期、配置构建
├── state.py            # AppState — 响应式状态、遥测消费
├── theme.py            # 深色主题 + CSS 变量
├── components/
│   ├── common.py       # 共享辅助函数
│   ├── config_panel.py # 动态参数表单
│   ├── calibration.py  # 矩阵显示 + 加载/应用
│   ├── trajectory.py/js # 轨迹画布
│   ├── twin_preview.py/js # 刺激预览画布
│   ├── verdict_table.py # 试次判定表格
│   └── hw_status.py    # 硬件状态网格
└── pages/
    ├── dashboard.py    # /dashboard（本地窗口，完整控制）
    └── monitor.py      # /monitor（浏览器，只读）
```

- **ExperimentController**：纯 Python，无 UI 依赖。管理 worker 进程、配置构建、校准矩阵 I/O。
- **AppState**：由单一全局定时器更新的响应式状态。所有 UI 页面从此共享对象读取。
- **Pages**：每个页面应用主题并创建客户端级 UI 定时器，从 AppState 读取数据。
- **Components**：dashboard 和 monitor 页面共享的可复用 UI 组件。
