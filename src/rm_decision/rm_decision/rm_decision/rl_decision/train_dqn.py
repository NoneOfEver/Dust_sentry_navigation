#!/usr/bin/env python3
"""
DQN 训练脚本 - 使用收集的经验数据训练哨兵决策网络

使用方法:
    1. 离线训练 (使用收集的数据):
        python3 train_dqn.py --data /tmp/rl_data.pkl --epochs 100

    2. 继续训练已有模型:
        python3 train_dqn.py --data /tmp/rl_data.pkl --load model.pth --epochs 50

    3. 评估模型:
        python3 train_dqn.py --eval --load model.pth
"""

import argparse
import os
import pickle
import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
import torch.nn.functional as F
from typing import List, Tuple
from collections import deque
import random

# matplotlib 可选 (用于绘图)
try:
    import matplotlib.pyplot as plt
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    print("⚠️ matplotlib 不可用，将跳过绘图功能")


# ============ 神经网络定义 ============

class DQN(nn.Module):
    """
    Deep Q-Network for Sentry Decision Making
    
    输入: 12维状态向量
    输出: 4个动作的Q值
    """
    
    def __init__(self, state_dim: int = 12, action_dim: int = 4, hidden_dim: int = 128):
        super(DQN, self).__init__()
        
        self.network = nn.Sequential(
            nn.Linear(state_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, action_dim)
        )
    
    def forward(self, x):
        return self.network(x)
    
    def select_action(self, state: np.ndarray, epsilon: float = 0.0) -> int:
        """选择动作 (带 epsilon-greedy 探索)"""
        if random.random() < epsilon:
            return random.randint(0, 3)
        
        with torch.no_grad():
            state_tensor = torch.FloatTensor(state).unsqueeze(0)
            # 确保张量在与模型相同的设备上
            device = next(self.parameters()).device
            state_tensor = state_tensor.to(device)
            q_values = self.forward(state_tensor)
            return q_values.argmax(dim=1).item()


class DuelingDQN(nn.Module):
    """
    Dueling DQN - 分离状态价值和优势函数
    通常比普通DQN效果更好
    """
    
    def __init__(self, state_dim: int = 12, action_dim: int = 4, hidden_dim: int = 128):
        super(DuelingDQN, self).__init__()
        
        # 共享特征层
        self.feature = nn.Sequential(
            nn.Linear(state_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.ReLU()
        )
        
        # 状态价值流
        self.value_stream = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, 1)
        )
        
        # 优势函数流
        self.advantage_stream = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, action_dim)
        )
    
    def forward(self, x):
        features = self.feature(x)
        value = self.value_stream(features)
        advantage = self.advantage_stream(features)
        
        # Q(s,a) = V(s) + A(s,a) - mean(A(s,a))
        q_values = value + advantage - advantage.mean(dim=1, keepdim=True)
        return q_values
    
    def select_action(self, state: np.ndarray, epsilon: float = 0.0) -> int:
        """选择动作"""
        if random.random() < epsilon:
            return random.randint(0, 3)
        
        with torch.no_grad():
            state_tensor = torch.FloatTensor(state).unsqueeze(0)
            # 确保张量在与模型相同的设备上
            device = next(self.parameters()).device
            state_tensor = state_tensor.to(device)
            q_values = self.forward(state_tensor)
            return q_values.argmax(dim=1).item()


# ============ 经验回放缓冲区 ============

class ReplayBuffer:
    """优先经验回放缓冲区"""
    
    def __init__(self, capacity: int = 100000):
        self.buffer = deque(maxlen=capacity)
    
    def push(self, state, action, reward, next_state, done):
        self.buffer.append((state, action, reward, next_state, done))
    
    def sample(self, batch_size: int):
        batch = random.sample(self.buffer, min(batch_size, len(self.buffer)))
        
        states = np.array([t[0] for t in batch], dtype=np.float32)
        actions = np.array([t[1] for t in batch], dtype=np.int64)
        rewards = np.array([t[2] for t in batch], dtype=np.float32)
        next_states = np.array([t[3] for t in batch], dtype=np.float32)
        dones = np.array([t[4] for t in batch], dtype=np.float32)
        
        return states, actions, rewards, next_states, dones
    
    def __len__(self):
        return len(self.buffer)
    
    def load_from_file(self, filepath: str):
        """从收集的数据文件加载"""
        with open(filepath, 'rb') as f:
            data = pickle.load(f)
        
        count = 0
        for item in data:
            if item is not None:
                state, action, reward, next_state, done = item
                self.push(state, action, reward, next_state, done)
                count += 1
        
        print(f"✅ 从 {filepath} 加载 {count} 条经验")
        return count
    
    def load_from_directory(self, dirpath: str):
        """从目录加载所有 .pkl 文件"""
        import glob
        files = sorted(glob.glob(os.path.join(dirpath, '*.pkl')))
        
        if not files:
            print(f"⚠️ 目录 {dirpath} 中没有找到 .pkl 文件")
            return 0
        
        total_count = 0
        for filepath in files:
            count = self.load_from_file(filepath)
            total_count += count
        
        print(f"📊 共加载 {len(files)} 个文件，{total_count} 条经验")
        return total_count


# ============ DQN 训练器 ============

class DQNTrainer:
    """DQN 训练器"""
    
    def __init__(self, 
                 model_type: str = 'dueling',
                 state_dim: int = 12,
                 action_dim: int = 4,
                 lr: float = 1e-3,
                 gamma: float = 0.99,
                 tau: float = 0.005,
                 device: str = 'auto'):
        """
        初始化训练器
        
        Args:
            model_type: 'dqn' 或 'dueling'
            state_dim: 状态维度
            action_dim: 动作维度
            lr: 学习率
            gamma: 折扣因子
            tau: 软更新系数
            device: 'cpu', 'cuda', 或 'auto'
        """
        # 设备
        if device == 'auto':
            self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        else:
            self.device = torch.device(device)
        print(f"🖥️ 使用设备: {self.device}")
        
        # 创建网络
        if model_type == 'dueling':
            self.policy_net = DuelingDQN(state_dim, action_dim).to(self.device)
            self.target_net = DuelingDQN(state_dim, action_dim).to(self.device)
        else:
            self.policy_net = DQN(state_dim, action_dim).to(self.device)
            self.target_net = DQN(state_dim, action_dim).to(self.device)
        
        # 同步目标网络
        self.target_net.load_state_dict(self.policy_net.state_dict())
        
        # 优化器
        self.optimizer = optim.Adam(self.policy_net.parameters(), lr=lr)
        
        # 超参数
        self.gamma = gamma
        self.tau = tau
        
        # 记录训练历史
        self.loss_history = []
        self.q_value_history = []
    
    def train_step(self, states, actions, rewards, next_states, dones, bc_weight=0.0):
        """执行一步训练
        
        Args:
            bc_weight: 行为克隆权重 (0-1)，用于防止策略偏离数据分布
        """
        # 转换为张量
        states = torch.FloatTensor(states).to(self.device)
        actions = torch.LongTensor(actions).to(self.device)
        rewards = torch.FloatTensor(rewards).to(self.device)
        next_states = torch.FloatTensor(next_states).to(self.device)
        dones = torch.FloatTensor(dones).to(self.device)
        
        # 当前 Q 值
        q_values = self.policy_net(states)
        current_q = q_values.gather(1, actions.unsqueeze(1))
        
        # 目标 Q 值 (Double DQN)
        with torch.no_grad():
            # 使用策略网络选择动作
            next_actions = self.policy_net(next_states).argmax(dim=1, keepdim=True)
            # 使用目标网络评估 Q 值
            next_q = self.target_net(next_states).gather(1, next_actions)
            target_q = rewards.unsqueeze(1) + self.gamma * next_q * (1 - dones.unsqueeze(1))
        
        # DQN 损失 (Huber Loss)
        dqn_loss = F.smooth_l1_loss(current_q, target_q)
        
        # 行为克隆损失 (交叉熵) - 让策略更接近原始数据分布
        if bc_weight > 0:
            bc_loss = F.cross_entropy(q_values, actions)
            loss = (1 - bc_weight) * dqn_loss + bc_weight * bc_loss
        else:
            loss = dqn_loss
        
        # 反向传播
        self.optimizer.zero_grad()
        loss.backward()
        # 梯度裁剪
        torch.nn.utils.clip_grad_norm_(self.policy_net.parameters(), 1.0)
        self.optimizer.step()
        
        # 软更新目标网络
        self._soft_update()
        
        # 记录
        self.loss_history.append(loss.item())
        self.q_value_history.append(current_q.mean().item())
        
        return loss.item()
    
    def _soft_update(self):
        """软更新目标网络"""
        for target_param, policy_param in zip(self.target_net.parameters(), 
                                               self.policy_net.parameters()):
            target_param.data.copy_(
                self.tau * policy_param.data + (1 - self.tau) * target_param.data
            )
    
    def train_offline(self, replay_buffer: ReplayBuffer, 
                      epochs: int = 100, 
                      batch_size: int = 64,
                      log_interval: int = 10,
                      bc_weight: float = 0.0):
        """
        离线训练 (使用收集的数据)
        
        Args:
            replay_buffer: 经验回放缓冲区
            epochs: 训练轮数
            batch_size: 批量大小
            log_interval: 日志打印间隔
            bc_weight: 行为克隆权重 (0-1)，防止策略崩塌
        """
        print(f"\n🚀 开始离线训练")
        print(f"   数据量: {len(replay_buffer)}")
        print(f"   训练轮数: {epochs}")
        print(f"   批量大小: {batch_size}")
        print(f"   BC 权重: {bc_weight}")
        print(f"   设备: {self.device}")
        print("-" * 50)
        
        steps_per_epoch = max(1, len(replay_buffer) // batch_size)
        
        for epoch in range(epochs):
            epoch_losses = []
            
            for step in range(steps_per_epoch):
                # 采样批量数据
                states, actions, rewards, next_states, dones = replay_buffer.sample(batch_size)
                
                # 训练一步 (带行为克隆正则化)
                loss = self.train_step(states, actions, rewards, next_states, dones, bc_weight)
                epoch_losses.append(loss)
            
            # 打印日志
            if (epoch + 1) % log_interval == 0:
                avg_loss = np.mean(epoch_losses)
                avg_q = np.mean(self.q_value_history[-steps_per_epoch:])
                print(f"Epoch {epoch+1:4d}/{epochs} | Loss: {avg_loss:.4f} | Avg Q: {avg_q:.4f}")
        
        print("-" * 50)
        print("✅ 训练完成")
    
    def save(self, filepath: str):
        """保存模型"""
        torch.save({
            'policy_net': self.policy_net.state_dict(),
            'target_net': self.target_net.state_dict(),
            'optimizer': self.optimizer.state_dict(),
            'loss_history': self.loss_history,
            'q_value_history': self.q_value_history,
        }, filepath)
        print(f"💾 模型已保存到 {filepath}")
    
    def load(self, filepath: str):
        """加载模型"""
        checkpoint = torch.load(filepath, map_location=self.device)
        self.policy_net.load_state_dict(checkpoint['policy_net'])
        self.target_net.load_state_dict(checkpoint['target_net'])
        self.optimizer.load_state_dict(checkpoint['optimizer'])
        self.loss_history = checkpoint.get('loss_history', [])
        self.q_value_history = checkpoint.get('q_value_history', [])
        print(f"📂 模型已从 {filepath} 加载")
    
    def plot_training_history(self, save_path: str = None):
        """绘制训练历史"""
        if not MATPLOTLIB_AVAILABLE:
            print("⚠️ matplotlib 不可用，跳过绘图")
            return
        
        fig, axes = plt.subplots(1, 2, figsize=(12, 4))
        
        # Loss 曲线
        axes[0].plot(self.loss_history)
        axes[0].set_xlabel('Training Steps')
        axes[0].set_ylabel('Loss')
        axes[0].set_title('Training Loss')
        axes[0].grid(True)
        
        # Q 值曲线
        axes[1].plot(self.q_value_history)
        axes[1].set_xlabel('Training Steps')
        axes[1].set_ylabel('Average Q Value')
        axes[1].set_title('Average Q Value')
        axes[1].grid(True)
        
        plt.tight_layout()
        
        if save_path:
            plt.savefig(save_path)
            print(f"📊 训练曲线已保存到 {save_path}")
        else:
            plt.show()
    
    def get_policy_net(self):
        """获取策略网络（用于推理）"""
        return self.policy_net


# ============ 评估函数 ============

def evaluate_policy(model, replay_buffer: ReplayBuffer, num_samples: int = 1000, device=None):
    """
    评估策略
    
    Args:
        model: 训练好的模型
        replay_buffer: 包含测试数据的缓冲区
        num_samples: 评估样本数
        device: 设备
    """
    model.eval()
    
    if device is None:
        device = next(model.parameters()).device
    
    correct_actions = 0
    total_q_value = 0
    action_counts = [0, 0, 0, 0]
    action_names = ['go_buff', 'retreat', 'chase', 'defend']
    
    num_samples = min(num_samples, len(replay_buffer))
    states, actions, rewards, _, _ = replay_buffer.sample(num_samples)
    
    with torch.no_grad():
        states_tensor = torch.FloatTensor(states).to(device)
        q_values = model(states_tensor).cpu()
        predicted_actions = q_values.argmax(dim=1).numpy()
        
        # 统计
        for pred, actual, q in zip(predicted_actions, actions, q_values):
            if pred == actual:
                correct_actions += 1
            total_q_value += q[pred].item()
            action_counts[pred] += 1
    
    print("\n📊 策略评估结果:")
    print(f"   与原始策略一致率: {correct_actions/num_samples*100:.2f}%")
    print(f"   平均 Q 值: {total_q_value/num_samples:.4f}")
    print("\n   动作分布:")
    for i, name in enumerate(action_names):
        print(f"     {name}: {action_counts[i]/num_samples*100:.1f}%")


# ============ 主函数 ============

def main():
    parser = argparse.ArgumentParser(description='DQN 训练脚本')
    parser.add_argument('--data', type=str, default='/tmp/rl_data',
                        help='训练数据路径 (文件或目录)')
    parser.add_argument('--model', type=str, default='dueling',
                        choices=['dqn', 'dueling'], help='模型类型')
    parser.add_argument('--epochs', type=int, default=100,
                        help='训练轮数')
    parser.add_argument('--batch-size', type=int, default=64,
                        help='批量大小')
    parser.add_argument('--lr', type=float, default=1e-3,
                        help='学习率')
    parser.add_argument('--gamma', type=float, default=0.99,
                        help='折扣因子')
    parser.add_argument('--bc-weight', type=float, default=0.0,
                        help='行为克隆权重 (0-1)，防止策略崩塌。建议离线训练使用 0.3-0.5')
    parser.add_argument('--load', type=str, default=None,
                        help='加载已有模型')
    parser.add_argument('--save', type=str, default='sentry_dqn.pth',
                        help='保存模型路径')
    parser.add_argument('--eval', action='store_true',
                        help='评估模式')
    parser.add_argument('--plot', action='store_true',
                        help='绘制训练曲线')
    
    args = parser.parse_args()
    
    # 检查数据文件/目录
    if not os.path.exists(args.data):
        print(f"❌ 数据路径不存在: {args.data}")
        print("\n请先运行决策节点收集数据:")
        print("  ros2 run rm_decision sentry_decision_node \\")
        print("      --ros-args -p team:=red -p collect_data:=true \\")
        print("      -r __ns:=/red_standard_robot1")
        return
    
    # 加载数据
    replay_buffer = ReplayBuffer()
    
    if os.path.isdir(args.data):
        # 从目录加载所有 .pkl 文件
        replay_buffer.load_from_directory(args.data)
    else:
        # 从单个文件加载
        replay_buffer.load_from_file(args.data)
    
    if len(replay_buffer) < args.batch_size:
        print(f"❌ 数据量不足 (需要至少 {args.batch_size} 条，当前 {len(replay_buffer)} 条)")
        return
    
    # 创建训练器
    trainer = DQNTrainer(
        model_type=args.model,
        lr=args.lr,
        gamma=args.gamma
    )
    
    # 加载已有模型
    if args.load and os.path.exists(args.load):
        trainer.load(args.load)
    
    # 评估模式
    if args.eval:
        evaluate_policy(trainer.policy_net, replay_buffer)
        return
    
    # 训练
    trainer.train_offline(
        replay_buffer,
        epochs=args.epochs,
        batch_size=args.batch_size,
        bc_weight=args.bc_weight
    )
    
    # 保存模型
    trainer.save(args.save)
    
    # 评估
    evaluate_policy(trainer.policy_net, replay_buffer)
    
    # 绘制训练曲线
    if args.plot:
        trainer.plot_training_history(save_path='training_history.png')


if __name__ == '__main__':
    main()
