# 哨兵机器人强化学习集成指南

## ✅ 已完成的工作

### 创建的文件结构
```
rm_decision/
├── rm_decision/
│   ├── rl_decision/
│   │   ├── __init__.py
│   │   ├── rl_env.py           # 环境定义
│   │   ├── rl_agent.py         # DQN代理
│   │   ├── rl_navigator.py     # ROS2节点
│   │   └── README.md           # 详细文档
│   ├── auto_fsm.py             # ✅ 已修复：添加命名空间
│   └── robot_navigator.py      # ✅ 已修复：处理命名空间
```

## 🔧 必要的依赖

### Python包
```bash
pip install torch numpy
```

### 已有的依赖
- rclpy
- geometry_msgs
- rm_decision_interfaces

## 🚀 快速开始

### 步骤1：安装依赖
```bash
cd ~/DUST_Sentry_Navigation
pip install torch numpy -i https://pypi.tsinghua.edu.cn/simple
```

### 步骤2：编译项目
```bash
colcon build --packages-select rm_decision
source install/setup.bash
```

### 步骤3：在仿真环境中测试

#### 终端1：启动Gazebo仿真
```bash
ros2 launch rmu_gazebo_simulator bringup_sim.launch.py
```

#### 终端2：启动导航栈
```bash
ros2 launch pb2025_nav_bringup bringup.launch.py use_sim_time:=true
```

#### 终端3：启动RL导航
```bash
ros2 run rm_decision rl_navigator_node
```

然后在菜单中选择：
- **选项1**：训练 (建议先用50-100 episodes测试)
- **选项2**：运行 (使用已训练模型)

## 🎓 三种使用方式

### 方式A：FSM + RL混合（推荐）

继续使用现有的FSM系统，将RL作为决策增强：

```python
# 在 auto_fsm.py 中
from rm_decision.rl_decision import RLDecisionMaker

class AutoFSM(Node):
    def __init__(self):
        # ... 现有代码 ...
        
        # 初始化RL决策器
        self.rl_env = SentryRLEnv(self)
        self.rl_agent = DQNAgent()
        self.rl_decision = RLDecisionMaker(self.rl_env, self.rl_agent)
        
        # 加载训练好的模型
        if Path(MODEL_PATH).exists():
            self.rl_agent.load(MODEL_PATH)
    
    def mission_attack(self):
        # 使用RL增强决策
        state = self.rl_env.get_state()
        action = self.rl_agent.act(state, training=False)
        # ... 根据action执行相应的导航 ...
```

### 方式B：纯RL决策

完全使用RL做决策：

```bash
ros2 run rm_decision rl_navigator_node
# 选择选项2运行模式
```

### 方式C：离线训练，在线使用

```bash
# 第一阶段：离线训练（仿真环境）
ros2 run rm_decision rl_navigator_node
# 选择选项1训练

# 第二阶段：在实际机器人上使用
ros2 run rm_decision rl_navigator_node
# 选择选项2运行（加载保存的模型）
```

## 📊 监控和调试

### 查看RL决策过程

在代码中添加日志：

```python
self.get_logger().info(f'State: {state}')
self.get_logger().info(f'Action: {action} ({self.goal_positions[action]["name"]})')
self.get_logger().info(f'Reward: {reward:.2f}')
```

### 检查模型保存
```bash
ls -la ~/.rm_decision_models/
```

### 监控训练进度
```python
# 在 rl_navigator.py 中查看选项3
print("📊 模型信息:")
print(f"  - 当前Epsilon: {agent.epsilon:.3f}")
print(f"  - 经验池大小: {len(agent.memory)}")
```

## ⚙️ 关键参数说明

### 环境参数

| 参数 | 位置 | 说明 |
|------|------|------|
| `max_steps` | `rl_env.py` | 每局最大步数（600 ≈ 5分钟） |
| `attack_route_1/2` | `rl_env.py` | 进攻位置（需根据实际地图调整） |
| `restore_point` | `rl_env.py` | 回血点位置 |
| `defend_point` | `rl_env.py` | 回防点位置 |

### 代理参数

| 参数 | 位置 | 说明 |
|------|------|------|
| `learning_rate` | `rl_agent.py` | 学习率 (默认1e-3) |
| `gamma` | `rl_agent.py` | 折扣因子 (默认0.99) |
| `epsilon_decay` | `rl_agent.py` | 探索率衰减 (默认0.995) |

### 网络架构

在 `rl_agent.py` 中修改：

```python
def _build_model(self):
    return nn.Sequential(
        nn.Linear(12, 128),    # 输入：12维状态
        nn.ReLU(),
        nn.Linear(128, 128),   # 隐层
        nn.ReLU(),
        nn.Linear(128, 64),    # 隐层
        nn.ReLU(),
        nn.Linear(64, 5)       # 输出：5个动作
    )
```

## 🐛 常见问题

### Q1: 训练太慢怎么办？
**A:** 
- 减少episode数进行快速测试
- 使用GPU加速（在rl_agent.py中改为`device = 'cuda'`）
- 增加batch_size加快学习

### Q2: 模型性能不好？
**A:**
- 增加训练episodes（至少100-200）
- 调整奖励函数以反映实际目标
- 调整网络结构（增加/减少神经元）

### Q3: ROS2导航一直找不到服务？
**A:**
- ✅ 已在robot_navigator.py中修复（自动处理命名空间）
- 确保所有节点都在同一命名空间中

### Q4: 如何在实际机器人上运行？
**A:**
1. 先在仿真中充分训练
2. 保存模型：`~/.rm_decision_models/dqn_model.pth`
3. 在实际机器人上运行选项2（运行模式）
4. 注意：仿真中的最优策略可能需要微调

## 📈 性能期望

### 初期（0-50 episodes）
- 累积奖励：-50 到 0
- 随机探索占主导
- 学习速度快

### 中期（50-200 episodes）
- 累积奖励：0 到 50
- 开始学习有意义的策略
- 收敛速度变慢

### 成熟期（200+ episodes）
- 累积奖励：50+
- 策略趋于稳定
- 可部署到实际应用

## 🔄 更新和维护

### 更新奖励函数
编辑 `rl_env.py` 中的 `compute_reward()` 方法

### 添加新的动作
1. 更新 `rl_env.py` 中的目标位置定义
2. 更新 `rl_navigator.py` 中的 `action_to_goal()` 方法
3. 修改DQNAgent初始化中的 `action_size` 参数

### 添加新的状态特征
1. 在 `rl_env.py` 中修改 `get_state()` 方法
2. 更新DQNAgent中的 `state_size` 参数

## 💡 最佳实践

✅ **DO:**
- 定期保存模型检查点
- 监控训练曲线，检查过拟合
- 使用仿真环境充分训练
- 记录每次训练的配置和结果

❌ **DON'T:**
- 不要在生产环境中使用完全训练不足的模型
- 不要频繁改变奖励函数（会破坏已有学习）
- 不要在实际比赛中测试新模型

## 📞 获取帮助

查看详细文档：
```bash
cat rm_decision/rm_decision/rl_decision/README.md
```

查看代码注释：
```bash
cat rm_decision/rm_decision/rl_decision/rl_*.py | grep -A 5 "def\|class"
```

