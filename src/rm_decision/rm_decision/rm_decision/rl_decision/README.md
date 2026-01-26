# 哨兵机器人强化学习决策系统

## 📋 概述

这是一个基于深度Q学习 (DQN/Dueling DQN) 的哨兵机器人自主决策系统，支持从规则策略收集数据、离线训练和在线推理。

## 🏗️ 架构

### 核心模块

| 模块 | 说明 |
|------|------|
| `sentry_decision_node.py` | 规则决策节点，收集 RL 训练数据 |
| `sentry_rl_env.py` | RL 环境定义，状态/动作/奖励 |
| `train_dqn.py` | DQN/Dueling DQN 离线训练脚本 |
| `rl_inference_node.py` | RL 推理节点，使用训练好的模型 |
| `gazebo_map_viewer.py` | Pyglet 可视化窗口 |

### 状态空间 (12维)

```python
state = [
    my_x,           # 己方位置 X (归一化 -1 to 1)
    my_y,           # 己方位置 Y (归一化 -1 to 1)
    enemy_x,        # 敌方位置 X (归一化 -1 to 1)
    enemy_y,        # 敌方位置 Y (归一化 -1 to 1)
    my_hp,          # 己方血量占比 (0 to 1)
    enemy_hp,       # 敌方血量占比 (0 to 1)
    my_score,       # 己方得分占比 (0 to 1)
    enemy_score,    # 敌方得分占比 (0 to 1)
    buff_available, # 增益点是否可用 (0 or 1)
    distance,       # 与敌人距离占比 (0 to 1)
    under_attack,   # 是否正在被攻击 (0 or 1)
    in_buff_zone,   # 是否在增益点区域 (0 or 1)
]
```

### 动作空间 (4个离散动作)

| 动作 | 说明 |
|------|------|
| 0 | `go_buff` - 前往增益点 |
| 1 | `retreat` - 撤退回出生点 |
| 2 | `chase_enemy` - 追击敌人 |
| 3 | `defend` - 原地防守 |

### 奖励函数

```python
# 基础奖励
存活奖励: +0.1 每步

# 得分奖励
我方得分: +1.0 每分
敌方得分: -1.0 每分

# 血量奖励
受到伤害: -0.5 每点伤害
造成伤害: +0.3 每点伤害

# 增益点奖励
占领增益点: +5.0
失去增益点: -3.0

# 游戏结束奖励
胜利 (200分): +100.0
失败: -100.0
```

## 🚀 使用方法

### 1. 启动仿真环境

```bash
# 终端1: 启动 Gazebo 仿真
ros2 launch rmu_gazebo_simulator bringup_sim.launch.py

# 终端2: 启动导航栈
ros2 launch pb2025_nav_bringup rm_navigation_simulation_launch.py \
    world:=rmul_2026 slam:=False
```
#### 2.3.2 网页端控制

支持局域网内联机操作,来控制另一台机器人对战以获得训练集，只需要将 localhost 改为主机 ip 即可。

操作手端

<http://localhost:5000/>

```sh
python3 src/rmu_gazebo_simulator/rmu_gazebo_simulator/scripts/player_web/main_no_vision.py
```

裁判系统端

<http://localhost:2350/>

```sh
python3 src/rmu_gazebo_simulator/rmu_gazebo_simulator/scripts/referee_web/main.py
```
### 2. 收集训练数据

```bash
# 运行规则决策节点收集数据
ros2 run rm_decision sentry_decision_node --ros-args \
    -p team:=red \
    -p collect_data:=true \
    -p use_visualization:=true \
    -r __ns:=/red_standard_robot1
```

数据将自动保存到 `/tmp/rl_data/` 目录，每局游戏保存为递增序号文件：
```
/tmp/rl_data/
├── episode_001.pkl
├── episode_002.pkl
├── episode_003.pkl
└── ...
```

### 3. 离线训练 DQN

```bash
cd src/rm_decision/rm_decision/rm_decision/rl_decision

# 从目录加载所有数据集训练
python3 train_dqn.py --data /tmp/rl_data --epochs 100

# 使用行为克隆正则化 (推荐，避免策略崩塌)
python3 train_dqn.py --data /tmp/rl_data --epochs 100 --bc-weight 0.5

# 完整参数
python3 train_dqn.py \
    --data /tmp/rl_data \
    --model dueling \
    --epochs 100 \
    --batch-size 64 \
    --lr 0.001 \
    --gamma 0.99 \
    --bc-weight 0.5 \
    --save /tmp/sentry_dqn.pth
```

**训练参数说明：**
| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--data` | `/tmp/rl_data` | 数据路径 (文件或目录) |
| `--model` | `dueling` | 模型类型 (`dqn` 或 `dueling`) |
| `--epochs` | 100 | 训练轮数 |
| `--batch-size` | 64 | 批量大小 |
| `--lr` | 0.001 | 学习率 |
| `--gamma` | 0.99 | 折扣因子 |
| `--bc-weight` | 0.0 | 行为克隆权重 (0.5 推荐) |
| `--save` | `/tmp/sentry_dqn.pth` | 模型保存路径 |

### 4. 使用训练好的模型

```bash
ros2 run rm_decision rl_inference_node --ros-args \
    -p team:=red \
    -p model_path:=/tmp/sentry_dqn.pth \
    -p use_visualization:=true \
    -r __ns:=/red_standard_robot1
```

**推理节点参数：**
| 参数 | 默认值 | 说明 |
|------|--------|------|
| `team` | `blue` | 队伍 (`red` 或 `blue`) |
| `model_path` | `sentry_dqn.pth` | 模型文件路径 |
| `model_type` | `dueling` | 模型类型 |
| `epsilon` | 0.05 | 探索率 |
| `use_visualization` | `true` | 是否显示可视化窗口 |

## 📊 坐标系统

### NAV2 地图坐标 vs Gazebo 世界坐标

```
偏移量: NAV_X = GZ_X + 5.75, NAV_Y = GZ_Y - 1.0
```

| 位置 | NAV2 坐标 | Gazebo 坐标 |
|------|-----------|-------------|
| 红方出生点 | (0.25, 0.0) | (-5.5, 1.0) |
| 蓝方出生点 | (9.55, -6.5) | (3.8, -5.5) |
| 增益点 | (4.75, -3.0) | (-1.0, -2.0) |

## 🔧 模型架构

### Dueling DQN (推荐)

```
输入 (12维) -> FC(128) -> ReLU -> FC(128) -> ReLU
                                      |
                    +-----------------+-----------------+
                    |                                   |
              价值流 V(s)                          优势流 A(s,a)
              FC(64) -> FC(1)                    FC(64) -> FC(4)
                    |                                   |
                    +-----------------+-----------------+
                                      |
                              Q(s,a) = V(s) + A(s,a) - mean(A)
```

### 行为克隆正则化

为防止策略崩塌 (模型只输出单一动作)，训练时加入 BC 损失：

```python
total_loss = td_loss + bc_weight * bc_loss

# bc_loss = CrossEntropy(predicted_action, expert_action)
```

推荐 `bc_weight=0.5`，可达到 ~98% 的策略一致性。

## 📈 训练输出示例

```
🎮 DQN 离线训练
📊 模型: dueling
📁 数据: /tmp/rl_data (3 个文件)
📦 样本: 3156 条

Epoch [10/100] Loss: 0.2345 (TD: 0.1823, BC: 0.1045)
Epoch [20/100] Loss: 0.1567 (TD: 0.1234, BC: 0.0667)
...

✅ 训练完成！模型已保存到: /tmp/sentry_dqn.pth

📊 评估结果:
   与原始策略一致率: 98.80%
   平均 Q 值: 12.3456

   动作分布:
     go_buff: 25.3%
     retreat: 30.2%
     chase_enemy: 24.1%
     defend: 20.4%
```

## ⚠️ 注意事项

1. **数据收集**
   - 建议收集多局游戏数据 (5+ 局)
   - 确保数据包含各种游戏状态

2. **策略崩塌**
   - 如果模型只输出单一动作，使用 `--bc-weight 0.5`
   - 检查训练数据的动作分布是否均衡

3. **仿真定位漂移**
   - 仿真中 SLAM 容易漂移
   - 可调整 `nav2_params.yaml` 中的参数

4. **GPU 加速**
   - 训练自动使用 CUDA (如果可用)
   - 推理时模型自动移至正确设备

## 📚 参考资源

- [DQN 原论文](https://www.nature.com/articles/nature14236)
- [Dueling DQN](https://arxiv.org/abs/1511.06581)
- [NAV2 Navigation](https://navigation.ros.org/)
- [RoboMaster 规则](https://www.robomaster.com/)

