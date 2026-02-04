# MPPI 局部路径规划器配置指南

## 概述

项目已配置 NAV2 **Model Predictive Path Integral (MPPI)** 控制器，用于更高效和流畅的局部路径规划。MPPI 是一种采样型的随机最优控制算法，相比传统的 PID 追踪控制器，具有更好的动态性能和避障能力。

## 快速启动

### 1. 使用 MPPI 控制器启动导航栈

当前配置文件已默认使用 MPPI 控制器。启动命令保持不变：

```bash
# 实机运行
ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True

# 仿真运行
ros2 launch pb2025_nav_bringup rm_navigation_simulation_launch.py
```

### 2. 切换回原始 PID 控制器

如需临时使用原始的 `OmniPidPursuitController`，编辑配置文件中的 `controller_server` 部分：

#### 编辑 `config/reality/nav2_params.yaml` 或 `config/simulation/nav2_params.yaml`：

```yaml
controller_server:
  ros__parameters:
    # ... (其他参数)
    controller_plugins: ["FollowPath"]
    
    # 改为使用 OmniPidPursuitController
    FollowPath:
      plugin: "pb_omni_pid_pursuit_controller::OmniPidPursuitController"
      translation_kp: 3.0
      translation_ki: 0.1
      translation_kd: 0.3
      # ... (其他 PID 参数)
```

## MPPI 控制器参数说明

### 核心参数

| 参数 | 默认值 | 说明 | 调整建议 |
|------|-------|------|--------|
| `time_steps` | 32 | 预测时间步数 | 增加→更远的预测，计算成本↑；减少→反应更快 |
| `model_dt` | 0.1 | 单步时间间隔（秒） | 通常无需调整，保持与控制频率一致 |
| `batch_size` | 400 | MPPI 采样轨迹数 | 增加→质量更好但计算成本↑；减少→实时性提升 |
| `iteration_count` | 2 | 优化迭代次数 | 增加→更好的轨迹但延迟↑ |
| `noised_trajectories` | 1024 | 噪声扰动样本数 | 增加→更好的探索；减少→实时性提升 |
| `temperature` | 0.3 | 温度参数（控制随机性） | 0.1-0.5：值小→确定性强，值大→探索性强 |
| `gamma` | 0.035 | 成本缩放系数 | 控制对成本的敏感度 |

### 成本权重 (`cost_weights`)

| 权重 | 默认值 | 说明 |
|-----|-------|------|
| `obstruction_cost_weight` | 100.0 | 避障代价权重（最高优先级） |
| `goal_cost_weight` | 10.0 | 到达目标的代价权重 |
| `goal_angle_cost_weight` | 5.0 | 目标方向对齐的代价权重 |
| `path_follow_cost_weight` | 5.0 | 追踪全局路径的代价权重 |
| `path_angle_cost_weight` | 1.0 | 路径方向对齐的代价权重 |
| `steering_rate_cost_weight` | 1.0 | 转向平滑性代价权重 |

### 速度约束

| 参数 | 实机默认 | 仿真默认 | 说明 |
|-----|--------|--------|------|
| `vx_max` | 0.9 | 2.5 | 最大线性速度（m/s） |
| `vx_min` | -0.9 | -2.5 | 最小线性速度（m/s） |
| `vy_max` | 0.9 | 2.5 | 最大侧向速度（m/s） |
| `wz_max` | 2.0 | 3.0 | 最大角速度（rad/s） |
| `vx_std` | 0.2 | 0.2 | 线性速度噪声标准差 |
| `vy_std` | 0.2 | 0.2 | 侧向速度噪声标准差 |
| `wz_std` | 0.4 | 0.4 | 角速度噪声标准差 |

### 运动模型

当前配置使用 **DiffDrive**（差分驱动）：

```yaml
motion_model_plugin_id: "DiffDrive"
```

可选模型：
- `DiffDrive`: 标准差分驱动（Sentry 机器人适用）
- `AckmannDrive`: 阿克曼转向（汽车类）
- `Omni3D`: 全向运动

## 参数调试指南

### 场景 1：机器人运动过于粗糙/不稳定

**症状**：路径抖动，速度波动大

**调整方案**：
```yaml
FollowPath:
  batch_size: 600          # 增加采样数
  iteration_count: 3       # 增加迭代次数
  temperature: 0.2         # 降低温度增强确定性
  steering_rate_cost_weight: 2.0  # 增加平滑性权重
```

### 场景 2：避障反应太慢

**症状**：无法及时绕过障碍物

**调整方案**：
```yaml
FollowPath:
  time_steps: 16           # 减少预测步数（更短的预测水平）
  iteration_count: 1       # 减少迭代以加快决策
  obstruction_cost_weight: 150.0  # 增加避障权重
```

### 场景 3：到达目标精度不够

**症状**：在目标附近摇晃，无法停止

**调整方案**：
```yaml
controller_server:
  general_goal_checker:
    xy_goal_tolerance: 0.1      # 降低位置容差
    yaw_goal_tolerance: 0.3     # 降低角度容差
    
FollowPath:
  goal_cost_weight: 15.0  # 增加目标权重
  temperature: 0.25       # 降低温度以增强精度
```

### 场景 4：计算资源不足（CPU 高负荷）

**症状**：控制频率下降，控制延迟明显

**调整方案**：
```yaml
FollowPath:
  batch_size: 200         # 减少采样数
  iteration_count: 1      # 仅进行 1 次迭代
  noised_trajectories: 512  # 减少噪声样本
  time_steps: 24          # 减少预测步数
```

### 场景 5：机器人倾向于直线运动，转向不足

**症状**：无法紧贴转角

**调整方案**：
```yaml
FollowPath:
  goal_angle_cost_weight: 8.0    # 增加角度权重
  path_angle_cost_weight: 2.0    # 增加路径角度权重
  path_follow_cost_weight: 8.0   # 增加路径追踪权重
```

## 故障排查

### 1. 控制器加载失败

**错误信息**：`Failed to load plugin 'nav2_mppi_controller::MPPIController'`

**原因**：NAV2 版本过低或 MPPI 插件未正确注册

**解决**：
```bash
# 确保 NAV2 版本支持 MPPI (Humble 及以上)
ros2 pkg list | grep navigation2

# 重新编译工作空间
cd ~/ros_ws
colcon build --symlink-install --cmake-args -DCMAKE_BUILD_TYPE=Release

# 重新 source
source install/setup.bash
```

### 2. 控制器频率不稳定

**症状**：`controller_frequency` 无法达到配置值

**原因**：计算资源不足或参数设置过重

**解决**：
- 减少 `batch_size` 和 `iteration_count`
- 使用 `rqt_graph` 检查其他节点是否占用资源
- 在 `colcon build` 时使用 Release 模式

### 3. 机器人无法避障

**症状**：识别到障碍物但不绕过

**原因**：`obstruction_cost_weight` 过小或 costmap 更新不及时

**解决**：
```bash
# 检查 costmap 是否正确更新
ros2 topic echo /red_standard_robot1/local_costmap/costmap_raw

# 增加避障权重
# 编辑 nav2_params.yaml: obstruction_cost_weight: 150.0
```

### 4. 与全局规划器冲突

**症状**：局部路径与全局路径严重偏离

**原因**：`path_follow_cost_weight` 过小

**解决**：
```yaml
FollowPath:
  path_follow_cost_weight: 8.0   # 增加全局路径追踪权重
```

## 与其他组件的集成

### 与 `velocity_smoother` 的配合

MPPI 输出的速度命令会通过 `velocity_smoother` 平滑处理，确保满足加速度约束：

```yaml
velocity_smoother:
  max_accel: [3.0, 3.0, 3.0]      # 设置合理的加速度限制
  max_decel: [-3.0, -3.0, -3.0]
```

### 与全局规划器的配合

MPPI 通过订阅全局路径话题执行局部跟踪：
- 输入：全局规划器的参考路径 (nav_msgs/Path)
- 输出：速度命令 (geometry_msgs/Twist)

### 与成本地图的配合

MPPI 的避障能力依赖于 costmap 的质量：
```yaml
local_costmap:
  update_frequency: 10.0    # 保证足够的更新频率
  inflation_radius: 0.3     # 合理的膨胀范围
```

## 性能对比

| 特性 | OmniPidPursuitController | MPPIController |
|-----|----------------------|----------------|
| 反应速度 | 快 | 中等 |
| 避障能力 | 弱 | 强 |
| 路径平滑性 | 一般 | 优秀 |
| 计算成本 | 低 | 高 |
| 动态环境适应 | 中等 | 优秀 |
| 精确停止 | 中等 | 良好 |
| 转向精度 | 中等 | 优秀 |

## 常用配置预设

### 保守型（安全优先）
```yaml
FollowPath:
  batch_size: 600
  iteration_count: 3
  obstruction_cost_weight: 150.0
  temperature: 0.2
  vx_max: 0.5
  wz_max: 1.5
```

### 均衡型（推荐）
```yaml
# 已在 nav2_params.yaml 中配置
FollowPath:
  batch_size: 400
  iteration_count: 2
  temperature: 0.3
```

### 激进型（速度优先）
```yaml
FollowPath:
  batch_size: 200
  iteration_count: 1
  temperature: 0.4
  vx_max: 2.0
  wz_max: 3.0
```

## 进阶优化

### 1. 动态成本权重调整

可以通过 ROS 2 服务动态修改参数（需要支持动态参数的节点）：
```bash
ros2 param set /red_standard_robot1/controller_server FollowPath.goal_cost_weight 15.0
```

### 2. 自定义成本函数

NAV2 MPPI 支持插件扩展。如需自定义成本函数，请参考 NAV2 官方文档。

### 3. 与学习算法结合

MPPI 天然支持与 RL/IL 算法结合，可作为基础控制器。

## 参考资源

- [NAV2 MPPI 控制器文档](https://navigation.ros.org/configuration/packages/configuring-mppi-controller.html)
- [MPPI 算法论文](https://ieeexplore.ieee.org/document/7989202)
- [NAV2 Humble 用户指南](https://docs.nav2.org/)

## 反馈与问题

如遇到配置问题或有优化建议，请检查：
1. NAV2 版本是否为 Humble 或更新
2. 所有必要的 msg/srv 定义是否已正确编译
3. TF 树是否完整正确
4. 硬件资源是否充足

---

配置日期：2026-02-05
