"""
哨兵强化学习环境 - 基于 Gymnasium 接口
用于与 Gazebo 仿真交互，收集数据训练 RL 模型
"""

import numpy as np
import gymnasium as gym
from gymnasium import spaces
from typing import Dict, Tuple, Optional, Any
import time


class SentryRLEnv(gym.Env):
    """
    RMUL 2026 哨兵强化学习环境
    
    状态空间 (State):
    - 己方位置 (x, y): 归一化到 [-1, 1]
    - 己方血量比例: [0, 1]
    - 敌方位置 (x, y): 归一化到 [-1, 1]
    - 敌方血量比例: [0, 1]
    - 到增益点距离: 归一化
    - 敌方到增益点距离: 归一化
    - 增益点占领状态: -1(敌方), 0(无), 1(己方)
    - 是否在被攻击: 0/1
    - 己方得分比例: [0, 1]
    - 敌方得分比例: [0, 1]
    
    动作空间 (Action):
    - 0: 去增益点
    - 1: 撤退回家
    - 2: 追击敌人
    - 3: 原地防守/等待
    """
    
    metadata = {"render_modes": ["human", "rgb_array"], "render_fps": 10}
    
    # 地图参数 (RMUL 2026)
    MAP_X_MIN = -2.0
    MAP_X_MAX = 12.0
    MAP_Y_MIN = -8.0
    MAP_Y_MAX = 2.0
    
    BLUE_SPAWN = (0.0, 0.0)
    RED_SPAWN = (9.5, -6.0)
    BUFF_POINT = (4.75, -3.0)
    
    MAX_HP = 500
    WIN_SCORE = 200  # 获胜所需得分
    MAX_TIME = 180   # 比赛时长（秒）
    
    def __init__(self, 
                 team: str = 'blue',
                 render_mode: str = None,
                 ros_node = None):
        """
        初始化环境
        
        Args:
            team: 队伍 ('blue' or 'red')
            render_mode: 渲染模式
            ros_node: ROS2 节点引用（用于与 Gazebo 交互）
        """
        super().__init__()
        
        self.team = team
        self.render_mode = render_mode
        self.ros_node = ros_node
        
        # 设置出生点
        if team == 'blue':
            self.spawn = self.BLUE_SPAWN
            self.enemy_spawn = self.RED_SPAWN
        else:
            self.spawn = self.RED_SPAWN
            self.enemy_spawn = self.BLUE_SPAWN
        
        # === 状态空间 (12维) ===
        self.observation_space = spaces.Box(
            low=-1.0,
            high=1.0,
            shape=(12,),
            dtype=np.float32
        )
        
        # === 动作空间 (4个离散动作) ===
        self.action_space = spaces.Discrete(4)
        
        # 动作映射
        self.action_names = {
            0: 'go_buff',       # 去增益点
            1: 'retreat',       # 撤退回家
            2: 'chase_enemy',   # 追击敌人
            3: 'defend',        # 原地防守
        }
        
        # 初始化状态
        self.reset()
    
    def reset(self, seed=None, options=None) -> Tuple[np.ndarray, Dict]:
        """重置环境"""
        super().reset(seed=seed)
        
        # 己方状态
        self.x = self.spawn[0]
        self.y = self.spawn[1]
        self.hp = self.MAX_HP
        self.my_score = 0
        
        # 敌方状态
        self.enemy_x = self.enemy_spawn[0]
        self.enemy_y = self.enemy_spawn[1]
        self.enemy_hp = self.MAX_HP
        self.enemy_score = 0
        
        # 增益点状态
        self.buff_owner = None  # None, 'blue', 'red'
        
        # 时间
        self.game_time = 0.0
        self.last_damage_time = 0.0
        
        # 累计奖励统计
        self.episode_reward = 0.0
        self.step_count = 0
        
        return self._get_observation(), self._get_info()
    
    def step(self, action: int) -> Tuple[np.ndarray, float, bool, bool, Dict]:
        """
        执行动作
        
        Args:
            action: 动作索引
            
        Returns:
            observation: 新状态
            reward: 奖励
            terminated: 是否结束（获胜/失败）
            truncated: 是否截断（超时）
            info: 额外信息
        """
        self.step_count += 1
        self.game_time += 1.0  # 假设每步1秒
        
        # 执行动作 (获取目标点)
        target = self._action_to_target(action)
        
        # 如果有 ROS 节点，发送导航目标
        if self.ros_node is not None:
            self._send_nav_goal(target)
        
        # 模拟移动 (简化版，实际由 Gazebo 处理)
        # 这里只是预估，实际位置由 odom 回调更新
        
        # 计算奖励
        reward = self._calculate_reward(action)
        self.episode_reward += reward
        
        # 检查终止条件
        terminated = self._check_terminated()
        truncated = self.game_time >= self.MAX_TIME
        
        return self._get_observation(), reward, terminated, truncated, self._get_info()
    
    def _action_to_target(self, action: int) -> Tuple[float, float]:
        """动作转换为目标点"""
        if action == 0:  # go_buff
            return self.BUFF_POINT
        elif action == 1:  # retreat
            return self.spawn
        elif action == 2:  # chase_enemy
            return (self.enemy_x, self.enemy_y)
        else:  # defend
            return (self.x, self.y)  # 原地不动
    
    def _get_observation(self) -> np.ndarray:
        """获取归一化的状态观测"""
        # 位置归一化到 [-1, 1]
        def normalize_x(x):
            return 2 * (x - self.MAP_X_MIN) / (self.MAP_X_MAX - self.MAP_X_MIN) - 1
        
        def normalize_y(y):
            return 2 * (y - self.MAP_Y_MIN) / (self.MAP_Y_MAX - self.MAP_Y_MIN) - 1
        
        # 距离计算
        dist_to_buff = np.sqrt((self.x - self.BUFF_POINT[0])**2 + 
                               (self.y - self.BUFF_POINT[1])**2)
        enemy_dist_to_buff = np.sqrt((self.enemy_x - self.BUFF_POINT[0])**2 + 
                                     (self.enemy_y - self.BUFF_POINT[1])**2)
        max_dist = 15.0  # 归一化用的最大距离
        
        # 增益点占领状态
        if self.buff_owner is None:
            buff_state = 0.0
        elif self.buff_owner == self.team:
            buff_state = 1.0
        else:
            buff_state = -1.0
        
        # 是否被攻击
        under_attack = 1.0 if (time.time() - self.last_damage_time) < 2.0 else 0.0
        
        obs = np.array([
            normalize_x(self.x),                    # 0: 己方 x
            normalize_y(self.y),                    # 1: 己方 y
            self.hp / self.MAX_HP,                  # 2: 己方血量比例
            normalize_x(self.enemy_x),              # 3: 敌方 x
            normalize_y(self.enemy_y),              # 4: 敌方 y
            self.enemy_hp / self.MAX_HP,            # 5: 敌方血量比例
            min(dist_to_buff / max_dist, 1.0),      # 6: 到增益点距离
            min(enemy_dist_to_buff / max_dist, 1.0),# 7: 敌方到增益点距离
            buff_state,                             # 8: 增益点占领状态
            under_attack,                           # 9: 是否被攻击
            self.my_score / self.WIN_SCORE,         # 10: 己方得分比例
            self.enemy_score / self.WIN_SCORE,      # 11: 敌方得分比例
        ], dtype=np.float32)
        
        return obs
    
    def _calculate_reward(self, action: int) -> float:
        """
        计算奖励函数
        
        奖励设计：
        - 占领增益点得分: +1/step
        - 被攻击时撤退: +0.1 (鼓励保命)
        - 低血量时撤退: +0.2
        - 死亡: -50
        - 杀死敌人: +30
        - 获胜: +100
        - 失败: -100
        - 时间惩罚: -0.01/step (鼓励快速获胜)
        """
        reward = 0.0
        
        # === 增益点相关奖励 ===
        in_buff = self._is_in_buff_zone(self.x, self.y)
        enemy_in_buff = self._is_in_buff_zone(self.enemy_x, self.enemy_y)
        
        # 更新占领状态
        if self.buff_owner is None:
            if in_buff and not enemy_in_buff:
                self.buff_owner = self.team
                reward += 5.0  # 首次占领奖励
            elif enemy_in_buff and not in_buff:
                self.buff_owner = 'red' if self.team == 'blue' else 'blue'
                reward -= 3.0  # 敌方占领惩罚
        elif self.buff_owner == self.team:
            if in_buff:
                self.my_score += 1
                reward += 1.0  # 持续占领奖励
            else:
                self.buff_owner = None
                reward -= 2.0  # 丢失占领惩罚
        else:  # 敌方占领
            if enemy_in_buff:
                self.enemy_score += 1
                reward -= 0.5  # 敌方得分惩罚
            else:
                self.buff_owner = None
                reward += 1.0  # 敌方丢失占领奖励
        
        # === 生存相关奖励 ===
        hp_ratio = self.hp / self.MAX_HP
        
        # 低血量撤退奖励
        if hp_ratio < 0.4 and action == 1:  # retreat
            reward += 0.5
        
        # 被攻击时撤退奖励
        if (time.time() - self.last_damage_time) < 2.0 and action == 1:
            reward += 0.3
        
        # 死亡惩罚
        if self.hp <= 0:
            reward -= 50.0
        
        # 敌人死亡奖励
        if self.enemy_hp <= 0:
            reward += 30.0
        
        # === 胜负奖励 ===
        if self.my_score >= self.WIN_SCORE:
            reward += 100.0
        elif self.enemy_score >= self.WIN_SCORE:
            reward -= 100.0
        
        # === 时间惩罚 (鼓励快速获胜) ===
        reward -= 0.01
        
        return reward
    
    def _is_in_buff_zone(self, x: float, y: float) -> bool:
        """检查是否在增益点区域"""
        return abs(x - self.BUFF_POINT[0]) < 1.0 and abs(y - self.BUFF_POINT[1]) < 1.0
    
    def _check_terminated(self) -> bool:
        """检查是否终止"""
        # 己方死亡
        if self.hp <= 0:
            return True
        # 敌方死亡
        if self.enemy_hp <= 0:
            return True
        # 己方获胜
        if self.my_score >= self.WIN_SCORE:
            return True
        # 敌方获胜
        if self.enemy_score >= self.WIN_SCORE:
            return True
        return False
    
    def _get_info(self) -> Dict[str, Any]:
        """获取额外信息"""
        return {
            'my_hp': self.hp,
            'enemy_hp': self.enemy_hp,
            'my_score': self.my_score,
            'enemy_score': self.enemy_score,
            'buff_owner': self.buff_owner,
            'game_time': self.game_time,
            'step_count': self.step_count,
            'episode_reward': self.episode_reward,
        }
    
    def _send_nav_goal(self, target: Tuple[float, float]):
        """发送导航目标到 ROS"""
        if self.ros_node is not None and hasattr(self.ros_node, 'send_nav_goal'):
            self.ros_node.send_nav_goal(target)
    
    # === 外部更新接口 (由 ROS 回调调用) ===
    
    def update_my_state(self, x: float, y: float, hp: int):
        """更新己方状态"""
        self.x = x
        self.y = y
        self.hp = hp
    
    def update_enemy_state(self, x: float, y: float, hp: int):
        """更新敌方状态"""
        self.enemy_x = x
        self.enemy_y = y
        self.enemy_hp = hp
    
    def record_damage(self):
        """记录受伤时间"""
        self.last_damage_time = time.time()
    
    def render(self):
        """渲染（由 GazeboMapViewer 处理）"""
        pass
    
    def close(self):
        """关闭环境"""
        pass


# === 数据收集工具 ===

class ExperienceBuffer:
    """经验回放缓冲区"""
    
    def __init__(self, capacity: int = 10000):
        self.capacity = capacity
        self.buffer = []
        self.position = 0
    
    def push(self, state, action, reward, next_state, done):
        """添加经验"""
        if len(self.buffer) < self.capacity:
            self.buffer.append(None)
        self.buffer[self.position] = (state, action, reward, next_state, done)
        self.position = (self.position + 1) % self.capacity
    
    def sample(self, batch_size: int):
        """随机采样"""
        indices = np.random.choice(len(self.buffer), batch_size, replace=False)
        batch = [self.buffer[i] for i in indices]
        
        states = np.array([t[0] for t in batch])
        actions = np.array([t[1] for t in batch])
        rewards = np.array([t[2] for t in batch])
        next_states = np.array([t[3] for t in batch])
        dones = np.array([t[4] for t in batch])
        
        return states, actions, rewards, next_states, dones
    
    def __len__(self):
        return len(self.buffer)
    
    def save(self, filepath: str):
        """保存缓冲区到文件"""
        import pickle
        with open(filepath, 'wb') as f:
            pickle.dump(self.buffer, f)
        print(f"✅ 保存 {len(self.buffer)} 条经验到 {filepath}")
    
    def load(self, filepath: str):
        """从文件加载缓冲区"""
        import pickle
        with open(filepath, 'rb') as f:
            self.buffer = pickle.load(f)
        self.position = len(self.buffer) % self.capacity
        print(f"✅ 加载 {len(self.buffer)} 条经验从 {filepath}")
