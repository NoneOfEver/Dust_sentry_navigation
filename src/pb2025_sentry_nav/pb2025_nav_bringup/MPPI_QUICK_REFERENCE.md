# MPPI 控制器 - 快速参考卡片

## 🚀 快速启动

```bash
# 当前已配置为 MPPI，直接启动即可
ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True

# 仿真
ros2 launch pb2025_nav_bringup rm_navigation_simulation_launch.py
```

## ⚙️ 关键参数速查表

### 控制性能调参

| 需求 | 调整参数 | 调整方向 |
|-----|--------|--------|
| 反应更快 | `time_steps` | 降低 (32→16) |
| 避障更好 | `obstruction_cost_weight` | 增加 (100→150) |
| 更平滑 | `steering_rate_cost_weight` | 增加 (1→2) |
| 速度更快 | `vx_max` | 增加 (0.9→1.2) |
| 停止精度 | `xy_goal_tolerance` | 降低 (0.15→0.1) |
| CPU 压力 | `batch_size` | 降低 (400→200) |

### 常用参数组合

#### 1️⃣ 保守型（安全第一）
```yaml
obstruction_cost_weight: 150.0
batch_size: 600
iteration_count: 3
temperature: 0.2
vx_max: 0.5
```

#### 2️⃣ 均衡型（推荐） ⭐
```yaml
# 已在配置文件中设置
obstruction_cost_weight: 100.0
batch_size: 400
iteration_count: 2
temperature: 0.3
vx_max: 0.9
```

#### 3️⃣ 激进型（速度优先）
```yaml
obstruction_cost_weight: 80.0
batch_size: 200
iteration_count: 1
temperature: 0.4
vx_max: 2.0
```

## 🔧 常见问题调试

### Q: 运动抖动/不稳定
```yaml
# 方案：增加采样和迭代
batch_size: 600
iteration_count: 3
temperature: 0.2
```

### Q: 避障反应慢
```yaml
# 方案：减少预测步数，增加避障权重
time_steps: 16
obstruction_cost_weight: 150.0
```

### Q: CPU 占用高
```yaml
# 方案：减少计算量
batch_size: 200
iteration_count: 1
noised_trajectories: 512
```

### Q: 精度不够/摇晃停止
```yaml
# 方案：增加目标权重和降低容差
goal_cost_weight: 15.0
xy_goal_tolerance: 0.1
```

### Q: 不会转弯/转向不足
```yaml
# 方案：增加角度权重
goal_angle_cost_weight: 8.0
path_angle_cost_weight: 2.0
```

## 📊 与 PID 控制器的对比

| 场景 | MPPI | PID |
|-----|------|-----|
| 紧凑转向 | ✅ | ⚠️  |
| 避障 | ✅ | ⚠️  |
| 平滑运动 | ✅ | ⚠️  |
| 实时性 | ⚠️  | ✅  |
| 计算成本 | 高 | 低 |

## 📝 配置文件位置

- **实机**: `config/reality/nav2_params.yaml` (第 336-390 行)
- **仿真**: `config/simulation/nav2_params.yaml` (第 348-400 行)

## 🔍 监控运行状态

```bash
# 查看控制器频率
ros2 topic hz /red_standard_robot1/cmd_vel

# 查看目标和当前位置
ros2 topic echo /red_standard_robot1/goal_pose

# 可视化 costmap
ros2 run rqt_image_view rqt_image_view /red_standard_robot1/local_costmap/costmap

# 检查 TF 树
ros2 run tf2_tools view_frames
```

## 💾 备份和恢复

```bash
# 备份当前配置
cp config/reality/nav2_params.yaml config/reality/nav2_params.yaml.backup

# 恢复备份
cp config/reality/nav2_params.yaml.backup config/reality/nav2_params.yaml
```

## 🔄 动态参数调整（运行时）

```bash
# 在线修改参数（需要节点支持）
ros2 param set /red_standard_robot1/controller_server FollowPath.goal_cost_weight 15.0

# 查看当前参数
ros2 param get /red_standard_robot1/controller_server FollowPath.temperature
```

## 📚 完整参数说明

详见: `MPPI_CONTROLLER_GUIDE.md`

## ✅ 必备检查清单

启动前确认：
- [ ] NAV2 Humble 或更新版本
- [ ] 工作空间已编译 (`colcon build`)
- [ ] 已 source 环境 (`source install/setup.bash`)
- [ ] TF 树完整 (`ros2 run tf2_tools view_frames`)
- [ ] costmap 正常更新 (≥5 Hz)

## 🚨 常见错误

| 错误 | 原因 | 解决 |
|-----|-----|-----|
| `Failed to load plugin` | NAV2 版本过低 | 升级到 Humble+ |
| 频率不稳定 | 计算量过大 | 减少 `batch_size` |
| 无法避障 | `costmap` 未更新 | 检查点云话题 |
| 漂移明显 | 参数不匹配 | 调整 `temperature` |

---

**最后更新**: 2026-02-05  
**配置版本**: MPPI v1.0
