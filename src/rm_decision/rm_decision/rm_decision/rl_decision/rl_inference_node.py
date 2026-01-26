#!/usr/bin/env python3
"""
RL 推理节点 - 使用训练好的 DQN 模型进行决策

使用方法:
    ros2 run rm_decision rl_inference_node --ros-args \
        -p team:=red \
        -p model_path:=/path/to/sentry_dqn.pth \
        -r __ns:=/red_standard_robot1
"""

import rclpy
from rclpy.node import Node
from nav_msgs.msg import Odometry
from nav2_msgs.action import NavigateToPose
from geometry_msgs.msg import PoseStamped
from rclpy.action import ActionClient
from action_msgs.msg import GoalStatus
import numpy as np
import torch
import os
import time
import math
import threading

# 可选: pyglet 可视化
try:
    import pyglet
    from .gazebo_map_viewer import GazeboMapViewer
    PYGLET_AVAILABLE = True
except ImportError:
    PYGLET_AVAILABLE = False
    print("⚠️ pyglet 不可用，禁用可视化")

# 导入 DQN 模型
try:
    from .train_dqn import DuelingDQN, DQN
    MODEL_AVAILABLE = True
except ImportError:
    MODEL_AVAILABLE = False
    print("⚠️ 无法导入 DQN 模型，请确保 train_dqn.py 存在")


class RLInferenceNode(Node):
    """使用 RL 模型的推理节点"""
    
    # 地图参数 (与训练环境一致)
    MAP_X_MIN = -2.0
    MAP_X_MAX = 12.0
    MAP_Y_MIN = -8.0
    MAP_Y_MAX = 2.0
    
    # 坐标系统 (NAV2 坐标) - NAV_X = GZ_X + 5.75, NAV_Y = GZ_Y - 1.0
    BLUE_SPAWN_NAV = (9.55, -6.5)   # 蓝方出生点 (GZ: 3.8, -5.5)
    RED_SPAWN_NAV = (0.25, 0.0)     # 红方出生点 (GZ: -5.5, 1.0)
    BUFF_POINT_NAV = (4.75, -3.0)
    
    # 坐标系统 (Gazebo 坐标, 用于检测和可视化)
    BLUE_SPAWN_GZ = (3.8, -5.5)
    RED_SPAWN_GZ = (-5.5, 1.0)
    BUFF_POINT_GZ = (-1.0, -2.0)
    
    MAX_HP = 500
    WIN_SCORE = 200
    
    # 动作映射
    ACTION_NAMES = {
        0: 'go_buff',
        1: 'retreat',
        2: 'chase_enemy',
        3: 'defend'
    }
    
    def __init__(self):
        super().__init__('rl_inference_node')
        
        # 参数
        self.declare_parameter('team', 'blue')
        self.declare_parameter('model_path', 'sentry_dqn.pth')
        self.declare_parameter('model_type', 'dueling')  # 'dqn' or 'dueling'
        self.declare_parameter('decision_rate', 1.0)
        self.declare_parameter('epsilon', 0.05)  # 探索率（推理时可以设置小一点）
        self.declare_parameter('use_visualization', True)  # 是否启用可视化
        
        self.team = self.get_parameter('team').value
        self.model_path = self.get_parameter('model_path').value
        self.model_type = self.get_parameter('model_type').value
        self.decision_rate = self.get_parameter('decision_rate').value
        self.epsilon = self.get_parameter('epsilon').value
        self.use_viz = self.get_parameter('use_visualization').value
        
        self.get_logger().info(f'🤖 RL 推理节点启动')
        self.get_logger().info(f'   队伍: {self.team}')
        self.get_logger().info(f'   模型: {self.model_path}')
        
        # 设置队伍相关参数
        if self.team == 'blue':
            self.spawn_nav = self.BLUE_SPAWN_NAV
            self.spawn_gz = self.BLUE_SPAWN_GZ
            self.enemy_spawn_gz = self.RED_SPAWN_GZ
        else:
            self.spawn_nav = self.RED_SPAWN_NAV
            self.spawn_gz = self.RED_SPAWN_GZ
            self.enemy_spawn_gz = self.BLUE_SPAWN_GZ
        
        # 状态变量
        self.x = self.spawn_gz[0]
        self.y = self.spawn_gz[1]
        self.hp = self.MAX_HP
        self.enemy_x = self.enemy_spawn_gz[0]
        self.enemy_y = self.enemy_spawn_gz[1]
        self.enemy_hp = self.MAX_HP
        self.my_score = 0
        self.enemy_score = 0
        self.buff_owner = None
        self.last_damage_time = 0.0
        
        # 导航状态
        self.nav_active = False
        self.current_target = None
        self.current_action = None
        
        # 加载模型
        self.model = None
        self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        self._load_model()
        
        # 订阅
        self.odom_sub = self.create_subscription(
            Odometry,
            'chassis_odometry_gt',
            self.odom_callback,
            10
        )
        
        # 订阅敌方位置 (需要根据实际情况调整)
        enemy_ns = 'blue_standard_robot1' if self.team == 'red' else 'red_standard_robot1'
        self.enemy_odom_sub = self.create_subscription(
            Odometry,
            f'/{enemy_ns}/chassis_odometry_gt',
            self.enemy_odom_callback,
            10
        )
        
        # NAV2 动作客户端
        self.nav_client = ActionClient(
            self,
            NavigateToPose,
            'navigate_to_pose'
        )
        
        # 目标发布
        self.goal_pub = self.create_publisher(
            PoseStamped,
            'goal_pose',
            10
        )
        
        # 决策定时器
        self.decision_timer = self.create_timer(
            1.0 / self.decision_rate,
            self.decision_callback
        )
        
        # 可视化相关
        self.viewer = None
        self.viz_thread = None
        self.viz_update_lock = threading.Lock()
        self.pending_robot_update = None
        self.pending_enemy_update = None
        self.pending_state_update = None
        self.pending_target_update = None
        self.decision_step = 0
        
        # 启动可视化
        if self.use_viz and PYGLET_AVAILABLE:
            self.start_visualization()
        
        self.get_logger().info('✅ RL 推理节点初始化完成')
    
    def _load_model(self):
        """加载 DQN 模型"""
        if not MODEL_AVAILABLE:
            self.get_logger().error('❌ DQN 模型类未导入')
            return
        
        if not os.path.exists(self.model_path):
            self.get_logger().error(f'❌ 模型文件不存在: {self.model_path}')
            return
        
        try:
            # 创建模型
            if self.model_type == 'dueling':
                self.model = DuelingDQN(state_dim=12, action_dim=4)
            else:
                self.model = DQN(state_dim=12, action_dim=4)
            
            # 加载权重
            checkpoint = torch.load(self.model_path, map_location=self.device)
            self.model.load_state_dict(checkpoint['policy_net'])
            self.model.to(self.device)
            self.model.eval()
            
            self.get_logger().info(f'✅ 模型加载成功: {self.model_path}')
        except Exception as e:
            self.get_logger().error(f'❌ 模型加载失败: {e}')
            self.model = None
    
    def odom_callback(self, msg: Odometry):
        """己方里程计回调"""
        self.x = msg.pose.pose.position.x
        self.y = msg.pose.pose.position.y
        
        # 更新可视化
        if self.use_viz and PYGLET_AVAILABLE:
            robot_name = f'{self.team}_sentry'
            with self.viz_update_lock:
                self.pending_robot_update = (robot_name, self.x, self.y, 0.0, self.hp)
    
    def enemy_odom_callback(self, msg: Odometry):
        """敌方里程计回调"""
        self.enemy_x = msg.pose.pose.position.x
        self.enemy_y = msg.pose.pose.position.y
        
        # 更新可视化
        if self.use_viz and PYGLET_AVAILABLE:
            enemy_team = 'red' if self.team == 'blue' else 'blue'
            enemy_name = f'{enemy_team}_sentry'
            with self.viz_update_lock:
                self.pending_enemy_update = (enemy_name, self.enemy_x, self.enemy_y, 0.0, self.enemy_hp)
    
    def _get_observation(self) -> np.ndarray:
        """获取归一化状态向量 (与训练时一致)"""
        def normalize_x(x):
            return 2 * (x - self.MAP_X_MIN) / (self.MAP_X_MAX - self.MAP_X_MIN) - 1
        
        def normalize_y(y):
            return 2 * (y - self.MAP_Y_MIN) / (self.MAP_Y_MAX - self.MAP_Y_MIN) - 1
        
        # 使用 NAV 坐标计算 (与训练一致)
        dist_to_buff = math.sqrt(
            (self.x - self.BUFF_POINT_GZ[0])**2 + 
            (self.y - self.BUFF_POINT_GZ[1])**2
        )
        enemy_dist_to_buff = math.sqrt(
            (self.enemy_x - self.BUFF_POINT_GZ[0])**2 + 
            (self.enemy_y - self.BUFF_POINT_GZ[1])**2
        )
        max_dist = 15.0
        
        # 增益点状态
        if self.buff_owner is None:
            buff_state = 0.0
        elif self.buff_owner == self.team:
            buff_state = 1.0
        else:
            buff_state = -1.0
        
        # 是否被攻击
        under_attack = 1.0 if (time.time() - self.last_damage_time) < 2.0 else 0.0
        
        obs = np.array([
            normalize_x(self.x),
            normalize_y(self.y),
            self.hp / self.MAX_HP,
            normalize_x(self.enemy_x),
            normalize_y(self.enemy_y),
            self.enemy_hp / self.MAX_HP,
            min(dist_to_buff / max_dist, 1.0),
            min(enemy_dist_to_buff / max_dist, 1.0),
            buff_state,
            under_attack,
            self.my_score / self.WIN_SCORE,
            self.enemy_score / self.WIN_SCORE,
        ], dtype=np.float32)
        
        return obs
    
    def _action_to_target_nav(self, action: int) -> tuple:
        """将 RL 动作转换为 NAV2 目标点"""
        if action == 0:  # go_buff
            return self.BUFF_POINT_NAV
        elif action == 1:  # retreat
            return self.spawn_nav
        elif action == 2:  # chase_enemy
            # 转换敌方 GZ 坐标到 NAV 坐标
            # NAV_X = GZ_X + 5.75, NAV_Y = GZ_Y - 1.0
            nav_x = self.enemy_x + 5.75
            nav_y = self.enemy_y - 1.0
            return (nav_x, nav_y)
        else:  # defend
            # 当前位置转换为 NAV 坐标
            nav_x = self.x + 5.75
            nav_y = self.y - 1.0
            return (nav_x, nav_y)
    
    def decision_callback(self):
        """决策定时器回调"""
        if self.model is None:
            self.get_logger().warn('⚠️ 模型未加载，使用默认策略')
            return
        
        # 获取状态
        state = self._get_observation()
        
        # 使用模型选择动作
        action = self.model.select_action(state, epsilon=self.epsilon)
        action_name = self.ACTION_NAMES[action]
        
        # 转换为目标点
        target = self._action_to_target_nav(action)
        
        # 只在动作变化时发送新目标
        if action != self.current_action:
            self.current_action = action
            self.current_target = target
            
            self.get_logger().info(
                f'🧠 RL 决策: {action_name} -> ({target[0]:.2f}, {target[1]:.2f})'
            )
            
            self.send_nav_goal(target)
        
        # 更新可视化游戏状态
        self.decision_step += 1
        if self.use_viz and PYGLET_AVAILABLE:
            info = f'动作: {action_name}'
            with self.viz_update_lock:
                self.pending_state_update = (0, self.decision_step, 0.0, info)
    
    def send_nav_goal(self, target: tuple):
        """发送导航目标"""
        if not self.nav_client.wait_for_server(timeout_sec=1.0):
            self.get_logger().warn('⚠️ NAV2 服务未就绪')
            return
        
        goal_msg = NavigateToPose.Goal()
        goal_msg.pose.header.frame_id = 'map'
        goal_msg.pose.header.stamp = self.get_clock().now().to_msg()
        goal_msg.pose.pose.position.x = float(target[0])
        goal_msg.pose.pose.position.y = float(target[1])
        goal_msg.pose.pose.position.z = 0.0
        goal_msg.pose.pose.orientation.w = 1.0
        
        # 发布目标
        self.goal_pub.publish(goal_msg.pose)
        
        # 更新可视化目标点
        if self.use_viz and PYGLET_AVAILABLE:
            # NAV 坐标转 GZ 坐标
            target_gz_x = target[0] - 5.75
            target_gz_y = target[1] + 1.0
            robot_name = f'{self.team}_sentry'
            with self.viz_update_lock:
                self.pending_target_update = (robot_name, target_gz_x, target_gz_y)
        
        # 发送到 NAV2
        self.nav_active = True
        future = self.nav_client.send_goal_async(goal_msg)
        future.add_done_callback(self.nav_goal_response_callback)
    
    def nav_goal_response_callback(self, future):
        """导航目标响应回调"""
        goal_handle = future.result()
        if not goal_handle.accepted:
            self.get_logger().warn('❌ 导航目标被拒绝')
            self.nav_active = False
            return
        
        self.get_logger().info('✅ 导航目标已接受')
        result_future = goal_handle.get_result_async()
        result_future.add_done_callback(self.nav_result_callback)
    
    def nav_result_callback(self, future):
        """导航结果回调"""
        result = future.result()
        status = result.status
        
        if status == GoalStatus.STATUS_SUCCEEDED:
            self.get_logger().info('🎯 到达目标点')
        elif status == GoalStatus.STATUS_ABORTED:
            self.get_logger().warn('⚠️ 导航中止')
        
        self.nav_active = False
    
    def start_visualization(self):
        """启动可视化线程"""
        def viz_loop():
            try:
                self.viewer = GazeboMapViewer()
                
                # 添加己方机器人
                self.viewer.add_robot(
                    f'{self.team}_sentry',
                    self.team,
                    self.spawn_gz[0],
                    self.spawn_gz[1]
                )
                
                # 添加敌方机器人
                enemy_team = 'red' if self.team == 'blue' else 'blue'
                self.viewer.add_robot(
                    f'{enemy_team}_sentry',
                    enemy_team,
                    self.enemy_spawn_gz[0],
                    self.enemy_spawn_gz[1]
                )
                
                while rclpy.ok():
                    # 获取待更新数据
                    with self.viz_update_lock:
                        robot_update = self.pending_robot_update
                        enemy_update = self.pending_enemy_update
                        state_update = self.pending_state_update
                        target_update = self.pending_target_update
                        self.pending_robot_update = None
                        self.pending_enemy_update = None
                        self.pending_state_update = None
                        self.pending_target_update = None
                    
                    # 应用更新
                    if robot_update:
                        name, x, y, heading, hp = robot_update
                        self.viewer.update_robot(name, x, y, heading, hp)
                    
                    if enemy_update:
                        name, x, y, heading, hp = enemy_update
                        self.viewer.update_robot(name, x, y, heading, hp)
                    
                    if state_update:
                        episode, step, game_time, info = state_update
                        self.viewer.update_game_state(episode, step, game_time, info)
                    
                    if target_update:
                        robot_name, tx, ty = target_update
                        self.viewer.set_target(robot_name, tx, ty)
                    
                    self.viewer.render()
                    time.sleep(0.02)
            except Exception as e:
                self.get_logger().warn(f'可视化停止: {e}')
        
        self.viz_thread = threading.Thread(target=viz_loop, daemon=True)
        self.viz_thread.start()
        self.get_logger().info('🖼️ 可视化已启动')


def main(args=None):
    rclpy.init(args=args)
    node = RLInferenceNode()
    
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
