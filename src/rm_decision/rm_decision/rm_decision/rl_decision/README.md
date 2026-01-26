# 哨兵机器人强化学习决策系统

## 📋 概述

这是一个基于深度Q学习 (DQN) 的哨兵机器人自主决策系统，能够学习在比赛中如何做出最优决策。

## 🏗️ 架构

### 核心模块

| 模块 | 说明 |
|------|------|
| `rl_env.py` | 强化学习环境，定义状态、动作、奖励 |
| `rl_agent.py` | DQN代理，包含神经网络和学习算法 |
| `rl_navigator.py` | ROS2节点，集成导航和决策 |

### 状态空间 (12维)

```python
state = [
    机器人位置_x,           # 归一化 (-1 to 1)
    机器人位置_y,           # 归一化 (-1 to 1)
    血量占比,               # (0 to 1)
    敌人数量占比,           # (0 to 1)
    敌人距离占比,           # (0 to 1)
    敌人方向_cos,           # (-1 to 1)
    敌人方向_sin,           # (-1 to 1)
    血量充足标志,           # (0 or 1)
    血量低标志,             # (0 or 1)
    有敌人标志,             # (0 or 1)
    时间进度,               # (0 to 1)
    受伤标志,               # (0 or 1)
]
```

### 动作空间 (5个离散动作)

| 动作 | 说明 |
|------|------|
| 0 | 进攻路线1 |
| 1 | 进攻路线2 |
| 2 | 去回血点 |
| 3 | 回防 |
| 4 | 待机 |

### 奖励函数

```python
基础奖励:
  - 活着: +0.1 每步

血量相关:
  - 恢复血量: +(恢复值 × 0.5)
  - 受到伤害: -(伤害值 × 0.3)

动作相关:
  - 血量低时回血: +5.0
  - 血量充足且有敌人时进攻: +10.0
  - 回防: +2.0

结束奖励:
  - 死亡: -100.0
  - 存活: +50.0
```

## 🚀 使用方法

### 1. 基础训练

```bash
# 在ROS2环境中
ros2 run rm_decision rl_navigator_node

# 然后选择选项 1 进行训练
```

### 2. 运行模式

```bash
# 使用已训练好的模型
ros2 run rm_decision rl_navigator_node

# 然后选择选项 2 进行运行
```

### 3. 在仿真环境中训练

```bash
# 启动Gazebo仿真
ros2 launch rmu_gazebo_simulator bringup_sim.launch.py

# 启动导航栈
ros2 launch pb2025_nav_bringup bringup.launch.py use_sim_time:=true

# 启动RL导航
ros2 run rm_decision rl_navigator_node
```

## 📊 模型管理

### 模型保存位置
```
~/.rm_decision_models/dqn_model.pth
```

### 保存和加载

```python
# 保存
agent.save('path/to/model.pth')

# 加载
agent.load('path/to/model.pth')
```

## 🔧 参数调整

### 神经网络结构

在 `rl_agent.py` 中修改 `_build_model()` 方法：

```python
def _build_model(self) -> nn.Module:
    model = nn.Sequential(
        nn.Linear(self.state_size, 128),  # 输入层
        nn.ReLU(),
        nn.Linear(128, 128),  # 隐层1
        nn.ReLU(),
        nn.Linear(128, 64),   # 隐层2
        nn.ReLU(),
        nn.Linear(64, self.action_size)  # 输出层
    )
    return model
```

### 训练超参数

在 `DQNAgent.__init__()` 中修改：

```python
learning_rate = 1e-3      # 学习率
gamma = 0.99              # 折扣因子
epsilon = 1.0             # 初始探索率
epsilon_decay = 0.995     # 探索率衰减
epsilon_min = 0.01        # 最小探索率
```

### 环境参数

在 `rl_env.py` 中修改：

```python
max_steps = 600           # 每局最大步数
memory_size = 2000        # 经验回放缓冲大小
batch_size = 32           # 训练批大小
```

## 📈 性能监控

### 训练过程中的输出

```
Episode 10/100 | Reward: 23.45 | Avg Reward (10ep): 18.23 | Loss: 0.1234 | Epsilon: 0.934
Episode 20/100 | Reward: 31.23 | Avg Reward (10ep): 25.67 | Loss: 0.0987 | Epsilon: 0.873
...
```

**指标说明：**
- **Reward**: 当前episode的总奖励
- **Avg Reward (10ep)**: 最近10个episode的平均奖励
- **Loss**: Q网络的平均损失
- **Epsilon**: 当前探索率

## 🎯 下一步改进

1. **更复杂的状态表示**
   - 添加视觉特征（通过CNN处理摄像头图像）
   - 添加LiDAR点云特征

2. **更复杂的奖励函数**
   - 基于队伍胜负的总奖励
   - 多目标优化（血量、击杀、胜率的权衡）

3. **其他算法**
   - PPO（更稳定的收敛）
   - A3C（多线程训练）
   - SAC（连续动作控制）

4. **从真实比赛数据学习**
   - 使用行为克隆学习
   - 逆强化学习

## ⚠️ 注意事项

1. **仿真 vs 实际机器人**
   - 仿真环境中的最优策略可能不适用于实际机器人
   - 需要进行 sim-to-real transfer

2. **训练时间**
   - 初期收敛较慢
   - 建议至少训练100+ episodes

3. **模型过拟合**
   - 监控验证集性能
   - 使用适当的正则化技术

## 📚 参考资源

- [DQN原论文](https://www.nature.com/articles/nature14236)
- [PyTorch教程](https://pytorch.org/tutorials/)
- [强化学习入门](https://spinningup.openai.com/)

