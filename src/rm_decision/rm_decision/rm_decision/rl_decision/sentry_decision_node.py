"""
哨兵决策节点 - 与 Gazebo 仿真和 NAV2 导航集成
只负责发布目标点，路径规划交给 NAV2
可视化与 RViz 同步
"""

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped, Twist
from nav_msgs.msg import Odometry
from nav2_msgs.action import NavigateToPose
from std_msgs.msg import Float32
from action_msgs.msg import GoalStatus
from rmoss_interfaces.msg import RobotStatus

import math
import threading
import time
import os
import glob

# 可选: pyglet 可视化
try:
    import pyglet
    from .gazebo_map_viewer import GazeboMapViewer
    PYGLET_AVAILABLE = True
except ImportError:
    PYGLET_AVAILABLE = False
    print("⚠️ pyglet 不可用，禁用可视化")

# 可选: RL 环境
try:
    from .sentry_rl_env import SentryRLEnv, ExperienceBuffer
    RL_AVAILABLE = True
except ImportError:
    RL_AVAILABLE = False
    print("⚠️ RL 环境不可用")


class SentryDecisionNode(Node):
    """
    哨兵决策节点
    - 订阅机器人位置 (odom)
    - 根据策略决定目标点
    - 发布导航目标到 NAV2
    - 可视化显示（可选）
    """
    
    # 关键点位置 (RMUL 2026)
    # NAV2 地图坐标和 Gazebo 世界坐标有偏移
    # 偏移量: NAV_X = GZ_X + 5.75, NAV_Y = GZ_Y - 1.0 (根据增益点实测)
    NAV_TO_GZ_OFFSET = (-5.75, 1.0)  # NAV -> GZ 需要减去 (加负的)
    
    # Gazebo 世界坐标 (用于检测是否到达)
    BLUE_SPAWN_GZ = (3.8, -5.5)
    RED_SPAWN_GZ = (-5.5, 1)
    BUFF_POINT_GZ = (-1.0, -2.0)
    
    # NAV2 地图坐标 (用于导航目标) = GZ + 偏移
    BLUE_SPAWN_NAV = (3.8 + 5.75, -5.5 - 1.0)   # (9.55, -6.5)
    RED_SPAWN_NAV = (-5.5 + 5.75, 1.0 - 1.0)   # (0.25, -2.7)
    BUFF_POINT_NAV = (4.75, -3.0)  # 实测
    
    def __init__(self, namespace: str = ''):
        super().__init__('sentry_decision_node', namespace=namespace)
        
        # 声明参数
        self.declare_parameter('team', 'blue')  # 'blue' or 'red'
        self.declare_parameter('use_visualization', True)
        self.declare_parameter('decision_rate', 1.0)  # 决策频率 Hz
        self.declare_parameter('use_rl', False)  # 是否使用 RL 决策
        self.declare_parameter('collect_data', True)  # 是否收集数据
        self.declare_parameter('data_save_dir', '/tmp/rl_data')  # 数据保存目录
        
        self.team = self.get_parameter('team').value
        self.use_viz = self.get_parameter('use_visualization').value
        self.decision_rate = self.get_parameter('decision_rate').value
        self.use_rl = self.get_parameter('use_rl').value
        self.collect_data = self.get_parameter('collect_data').value
        self.data_save_dir = self.get_parameter('data_save_dir').value
        
        # 生成递增序号的数据保存路径
        self.data_save_path = self._get_next_data_path()
        
        # 根据队伍设置出生点 (NAV2 坐标用于导航，GZ 坐标用于检测)
        if self.team == 'blue':
            self.spawn_nav = self.BLUE_SPAWN_NAV
            self.spawn_gz = self.BLUE_SPAWN_GZ
            self.enemy_spawn_gz = self.RED_SPAWN_GZ
        else:
            self.spawn_nav = self.RED_SPAWN_NAV
            self.spawn_gz = self.RED_SPAWN_GZ
            self.enemy_spawn_gz = self.BLUE_SPAWN_GZ
        
        # 机器人状态
        self.x = self.spawn_gz[0]
        self.y = self.spawn_gz[1]
        self.heading = 0.0
        self.hp = 400
        self.max_hp = 400
        self.score = 0
        self.ammo = 100  # 弹药量
        self.used_ammo = 0  # 已使用弹药
        
        # 受伤统计
        self.last_hp = 400
        self.damage_stats = {
            'small_bullet': 0,   # 小弹丸 (20伤害)
            'large_bullet': 0,   # 大弹丸 (200伤害)
            'collision': 0,      # 撞击 (2伤害)
            'unknown': 0,        # 未知伤害
        }
        self.total_damage_taken = 0
        self.last_damage_time = 0.0
        self.last_damage_type = None
        
        # 敌方状态
        self.enemy_x = self.enemy_spawn_gz[0]
        self.enemy_y = self.enemy_spawn_gz[1]
        self.enemy_hp = 400
        self.enemy_heading = 0.0
        
        # 增益点占领状态
        # None: 无人占领, 'blue': 蓝方占领, 'red': 红方占领
        self.buff_owner = None
        self.my_score = 0      # 己方得分
        self.enemy_score = 0   # 敌方得分
        
        # 决策状态
        self.state = 'idle'  # idle, go_buff, retreat
        self.target = None
        self.nav_active = False
        
        # 胜负判定
        self.WIN_SCORE = 200   # 获胜所需得分
        self.game_over = False
        self.game_result = None  # 'victory' 或 'defeat'
        
        # 撤退冷却控制
        self.retreat_start_time = 0.0  # 开始撤退的时间
        self.retreat_cooldown = 5.0   # 撤退后冷却时间（秒）
        self.hp_threshold_retreat = 160  # 低于此血量必须撤退
        self.hp_threshold_safe = 200    # 高于此血量才能进攻
        
        # QoS 设置
        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
            depth=10
        )
        
        # 订阅 odometry 获取位置 (使用 Gazebo 真实位置，避免导航系统的漂移)
        self.odom_sub = self.create_subscription(
            Odometry,
            'chassis_odometry_gt',
            self.odom_callback,
            qos
        )
        
        self.get_logger().info(f'📡 订阅话题: {self.get_namespace()}/chassis_odometry_gt')
        
        # 订阅裁判系统机器人状态 (血量、弹药等)
        # 话题格式: /referee_system/{robot_name}/robot_status
        # 从 namespace 获取机器人名称 (例如 /red_standard_robot1 -> red_standard_robot1)
        my_robot_name = self.get_namespace().strip('/')
        if not my_robot_name:
            my_robot_name = 'red_standard_robot1'  # 默认值
        
        referee_status_topic = f'/referee_system/{my_robot_name}/robot_status'
        self.referee_status_sub = self.create_subscription(
            RobotStatus,
            referee_status_topic,
            self.referee_status_callback,
            10
        )
        self.get_logger().info(f'📡 订阅裁判系统: {referee_status_topic}')
        
        # 订阅敌方机器人位置
        # 根据己方机器人名称确定敌方
        if 'red' in my_robot_name:
            enemy_robot_name = 'blue_standard_robot1'
        else:
            enemy_robot_name = 'red_standard_robot1'
        
        # 敌方 odometry (使用 chassis_odometry_gt，这是 Gazebo 直接发布的真实位置)
        # 这样即使敌方没有运行导航节点也能获取位置
        enemy_odom_topic = f'/{enemy_robot_name}/chassis_odometry_gt'
        self.enemy_odom_sub = self.create_subscription(
            Odometry,
            enemy_odom_topic,
            self.enemy_odom_callback,
            qos
        )
        self.get_logger().info(f'📡 订阅敌方位置: {enemy_odom_topic}')
        
        # 敌方裁判系统状态
        enemy_referee_topic = f'/referee_system/{enemy_robot_name}/robot_status'
        self.enemy_referee_sub = self.create_subscription(
            RobotStatus,
            enemy_referee_topic,
            self.enemy_referee_callback,
            10
        )
        self.get_logger().info(f'📡 订阅敌方状态: {enemy_referee_topic}')
        
        # NAV2 Action 客户端
        self.nav_client = ActionClient(
            self,
            NavigateToPose,
            'navigate_to_pose'
        )
        
        # 目标发布器（用于 RViz 显示）
        self.goal_pub = self.create_publisher(
            PoseStamped,
            'decision/goal_pose',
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
        self.pending_robot_update = None  # (name, x, y, heading, hp)
        self.pending_enemy_update = None  # (name, x, y, heading, hp) 敌方机器人
        self.pending_state_update = None  # (episode, step, game_time, info)
        self.pending_target_update = None  # (robot_name, x, y) 目标点更新
        
        if self.use_viz and PYGLET_AVAILABLE:
            self.start_visualization()
        
        # RL 环境和数据收集
        self.rl_env = None
        self.experience_buffer = None
        self.last_state = None
        self.last_action = None
        
        if RL_AVAILABLE and (self.use_rl or self.collect_data):
            self.rl_env = SentryRLEnv(team=self.team, ros_node=self)
            if self.collect_data:
                self.experience_buffer = ExperienceBuffer(capacity=50000)
                self.get_logger().info(f'📊 RL 数据收集已启用，保存路径: {self.data_save_path}')
            if self.use_rl:
                self.get_logger().info('🧠 RL 决策模式已启用')
        
        self.get_logger().info(f'🤖 哨兵决策节点启动 - 队伍: {self.team}')
        self.get_logger().info(f'   出生点(NAV): {self.spawn_nav}, (GZ): {self.spawn_gz}')
        self.get_logger().info(f'   增益点(NAV): {self.BUFF_POINT_NAV}, (GZ): {self.BUFF_POINT_GZ}')
    
    def odom_callback(self, msg: Odometry):
        """位置更新回调"""
        self.x = msg.pose.pose.position.x
        self.y = msg.pose.pose.position.y
        
        # 从四元数提取航向角
        q = msg.pose.pose.orientation
        siny_cosp = 2 * (q.w * q.z + q.x * q.y)
        cosy_cosp = 1 - 2 * (q.y * q.y + q.z * q.z)
        self.heading = math.atan2(siny_cosp, cosy_cosp)
        
        # 更新可视化（线程安全）
        with self.viz_update_lock:
            self.pending_robot_update = (
                f'{self.team}_sentry',
                self.x, self.y, self.heading, self.hp
            )
    
    def referee_status_callback(self, msg: RobotStatus):
        """裁判系统状态回调 - 获取真实血量和弹药"""
        new_hp = msg.remain_hp
        self.max_hp = msg.max_hp
        self.ammo = msg.total_projectiles - msg.used_projectiles
        self.used_ammo = msg.used_projectiles
        
        # 处理血量变化
        self.process_hp_change(new_hp)
        self.hp = new_hp
        
        # 调试日志 (每次血量变化时输出)
        if new_hp != self.last_hp:
            self.get_logger().info(
                f'💔 裁判系统状态: HP={new_hp}/{self.max_hp}, '
                f'弹药={self.ammo}, 已用={self.used_ammo}'
            )
    
    def process_hp_change(self, new_hp: int):
        """
        处理血量变化，判断伤害类型
        - 小弹丸: 20 伤害
        - 大弹丸: 200 伤害
        - 撞击: 2 伤害
        """
        if new_hp >= self.last_hp:
            # 回血或无变化
            self.last_hp = new_hp
            return
        
        damage = self.last_hp - new_hp
        self.total_damage_taken += damage
        self.last_damage_time = time.time()
        
        # 根据伤害值判断伤害类型
        damage_type = self.classify_damage(damage)
        self.last_damage_type = damage_type
        
        # 统计
        if damage_type in self.damage_stats:
            self.damage_stats[damage_type] += 1
        
        self.get_logger().info(
            f'💥 受伤! 类型: {damage_type}, 伤害: {damage}, '
            f'剩余HP: {new_hp}/{self.max_hp}'
        )
        
        self.last_hp = new_hp
    
    def classify_damage(self, damage: int) -> str:
        """
        根据伤害值分类伤害类型
        允许一定误差范围
        """
        # 大弹丸: 200 伤害 (允许 ±10 误差)
        if 190 <= damage <= 210:
            return 'large_bullet'
        
        # 小弹丸: 20 伤害 (允许 ±5 误差)
        # 也可能是多发小弹丸
        if damage % 20 <= 5 or damage % 20 >= 15:
            if damage >= 15:
                return 'small_bullet'
        
        # 撞击: 2 伤害 (允许 ±1 误差)
        if 1 <= damage <= 3:
            return 'collision'
        
        # 可能是多发小弹丸
        if 15 <= damage <= 25:
            return 'small_bullet'
        if 35 <= damage <= 45:
            return 'small_bullet'  # 2发
        if 55 <= damage <= 65:
            return 'small_bullet'  # 3发
        
        return 'unknown'
    
    def get_damage_summary(self) -> str:
        """获取伤害统计摘要"""
        return (
            f"小弹丸: {self.damage_stats['small_bullet']}次, "
            f"大弹丸: {self.damage_stats['large_bullet']}次, "
            f"撞击: {self.damage_stats['collision']}次, "
            f"总伤害: {self.total_damage_taken}"
        )
    
    def enemy_odom_callback(self, msg: Odometry):
        """敌方位置更新回调"""
        self.enemy_x = msg.pose.pose.position.x
        self.enemy_y = msg.pose.pose.position.y
        
        # 从四元数提取航向角
        q = msg.pose.pose.orientation
        siny_cosp = 2 * (q.w * q.z + q.x * q.y)
        cosy_cosp = 1 - 2 * (q.y * q.y + q.z * q.z)
        self.enemy_heading = math.atan2(siny_cosp, cosy_cosp)
        
        # 更新可视化中的敌方位置
        enemy_team = 'red' if self.team == 'blue' else 'blue'
        with self.viz_update_lock:
            self.pending_enemy_update = (
                f'{enemy_team}_sentry',
                self.enemy_x, self.enemy_y, self.enemy_heading, self.enemy_hp
            )
    
    def enemy_referee_callback(self, msg: RobotStatus):
        """敌方裁判系统状态回调"""
        self.enemy_hp = msg.remain_hp
    
    def _get_next_data_path(self) -> str:
        """生成递增序号的数据保存路径
        
        例如: /tmp/rl_data/episode_001.pkl, episode_002.pkl, ...
        """
        # 创建目录
        os.makedirs(self.data_save_dir, exist_ok=True)
        
        # 查找已存在的文件
        existing_files = glob.glob(os.path.join(self.data_save_dir, 'episode_*.pkl'))
        
        if not existing_files:
            next_num = 1
        else:
            # 提取最大序号
            numbers = []
            for f in existing_files:
                try:
                    basename = os.path.basename(f)
                    num_str = basename.replace('episode_', '').replace('.pkl', '')
                    numbers.append(int(num_str))
                except ValueError:
                    pass
            next_num = max(numbers) + 1 if numbers else 1
        
        path = os.path.join(self.data_save_dir, f'episode_{next_num:03d}.pkl')
        return path
    
    def is_under_attack(self, threshold_sec: float = 2.0) -> bool:
        """检查是否正在被攻击（最近 threshold_sec 秒内受到伤害）"""
        return (time.time() - self.last_damage_time) < threshold_sec
    
    def is_in_buff_zone(self) -> bool:
        """检查是否在增益点区域 (使用 Gazebo 坐标)"""
        dx = self.x - self.BUFF_POINT_GZ[0]
        dy = self.y - self.BUFF_POINT_GZ[1]
        in_zone = abs(dx) < 1.0 and abs(dy) < 1.0
        
        # 调试日志：始终打印距离
        dist = math.sqrt(dx**2 + dy**2)
        self.get_logger().info(
            f'🎯 增益点检测: 我({self.x:.2f}, {self.y:.2f}) -> '
            f'增益点GZ{self.BUFF_POINT_GZ}, 距离={dist:.2f}m, '
            f'在区域内={in_zone}'
        )
        return in_zone
    
    def is_in_restore_zone(self) -> bool:
        """检查是否在回血区 (使用 Gazebo 坐标)"""
        dx = self.x - self.spawn_gz[0]
        dy = self.y - self.spawn_gz[1]
        return abs(dx) < 1.0 and abs(dy) < 1.0
    
    def is_enemy_in_buff_zone(self) -> bool:
        """检查敌方是否在增益点区域 (使用 Gazebo 坐标)"""
        dx = self.enemy_x - self.BUFF_POINT_GZ[0]
        dy = self.enemy_y - self.BUFF_POINT_GZ[1]
        return abs(dx) < 1.0 and abs(dy) < 1.0
    
    def distance_to_enemy(self) -> float:
        """计算与敌方的距离"""
        return math.sqrt((self.x - self.enemy_x)**2 + (self.y - self.enemy_y)**2)
    
    def distance_to(self, point: tuple) -> float:
        """计算到某点的距离"""
        return math.sqrt((self.x - point[0])**2 + (self.y - point[1])**2)
    
    def is_retreating(self) -> bool:
        """检查是否处于撤退冷却期"""
        return (time.time() - self.retreat_start_time) < self.retreat_cooldown
    
    def start_retreat(self):
        """开始撤退，记录时间"""
        self.retreat_start_time = time.time()
    
    def update_buff_ownership(self):
        """
        更新增益点占领状态和得分
        规则：
        - 只有先占领增益点的一方能得分
        - 另一方必须等占领方离开后才能占领并得分
        """
        my_in_buff = self.is_in_buff_zone()
        enemy_in_buff = self.is_enemy_in_buff_zone()
        
        # 确定双方队伍标识
        my_team = self.team  # 'blue' or 'red'
        enemy_team = 'red' if my_team == 'blue' else 'blue'
        
        # === 占领逻辑 ===
        
        # 情况1: 增益点无人占领
        if self.buff_owner is None:
            if my_in_buff and not enemy_in_buff:
                # 我方先到，占领增益点
                self.buff_owner = my_team
                self.get_logger().info(f'🏴 {my_team}方占领增益点!')
            elif enemy_in_buff and not my_in_buff:
                # 敌方先到，占领增益点
                self.buff_owner = enemy_team
                self.get_logger().info(f'🏴 {enemy_team}方占领增益点!')
            elif my_in_buff and enemy_in_buff:
                # 双方同时到达，无人占领（僵持）
                pass
        
        # 情况2: 我方已占领增益点
        elif self.buff_owner == my_team:
            if my_in_buff:
                # 我方在增益点内，得分
                self.my_score += 1
            else:
                # 我方离开增益点，失去占领权
                self.buff_owner = None
                self.get_logger().info(f'⚪ {my_team}方离开增益点，占领权解除')
        
        # 情况3: 敌方已占领增益点
        elif self.buff_owner == enemy_team:
            if enemy_in_buff:
                # 敌方在增益点内，敌方得分
                self.enemy_score += 1
            else:
                # 敌方离开增益点，失去占领权
                self.buff_owner = None
                self.get_logger().info(f'⚪ {enemy_team}方离开增益点，占领权解除')
    
    def make_decision(self) -> tuple:
        """
        决策逻辑 - 决定目标点 (返回 NAV2 地图坐标)
        返回: (目标点坐标, 状态名称)
        """
        # 更新增益点占领状态和得分
        self.update_buff_ownership()
        
        # === 撤退条件 ===
        
        # 1. 被大弹丸击中 - 立即撤退
        if self.last_damage_type == 'large_bullet' and self.is_under_attack(3.0):
            self.start_retreat()
            return self.spawn_nav, 'retreat_heavy'
        
        # 2. 低血量 - 必须撤退回家补血
        if self.hp < self.hp_threshold_retreat:
            self.start_retreat()
            return self.spawn_nav, 'retreat_low_hp'
        
        # 3. 正在被攻击且血量不高 - 撤退
        if self.is_under_attack(2.0) and self.hp < self.hp_threshold_safe:
            self.start_retreat()
            return self.spawn_nav, 'retreat_under_fire'
        
        # === 撤退冷却期间 ===
        
        # 4. 如果在撤退冷却期，必须待在基地直到血量恢复
        if self.is_retreating():
            # 还没到基地，继续撤退
            if not self.is_in_restore_zone():
                return self.spawn_nav, 'retreating'
            # 已经在基地，等待血量恢复到安全值
            if self.hp < self.hp_threshold_safe:
                return self.spawn_nav, 'healing'
            # 血量恢复完成，冷却结束后可以出击
        
        # === 进攻条件 ===
        
        # 5. 血量充足且不在冷却期 - 去抢增益点
        if self.hp >= self.hp_threshold_safe:
            return self.BUFF_POINT_NAV, 'go_buff'
        
        # 6. 中等血量 - 在基地等待
        if self.hp < self.hp_threshold_safe:
            return self.spawn_nav, 'waiting'
        
        return self.BUFF_POINT_NAV, 'go_buff'
    
    def decision_callback(self):
        """决策定时器回调"""
        # === 胜负判定 ===
        if not self.game_over:
            if self.my_score >= self.WIN_SCORE:
                self.game_over = True
                self.game_result = 'victory'
                self.get_logger().info('🎉🎉🎉 胜利！己方达到 200 分！🎉🎉🎉')
                self.get_logger().info(f'最终比分: 己方 {self.my_score} vs 敌方 {self.enemy_score}')
                # 保存 RL 数据
                if self.experience_buffer and len(self.experience_buffer) > 0:
                    self.experience_buffer.save(self.data_save_path)
                    self.get_logger().info(f'💾 已保存 {len(self.experience_buffer)} 条 RL 经验数据')
            elif self.enemy_score >= self.WIN_SCORE:
                self.game_over = True
                self.game_result = 'defeat'
                self.get_logger().info('😢😢😢 失败！敌方达到 200 分！😢😢😢')
                self.get_logger().info(f'最终比分: 己方 {self.my_score} vs 敌方 {self.enemy_score}')
                # 保存 RL 数据
                if self.experience_buffer and len(self.experience_buffer) > 0:
                    self.experience_buffer.save(self.data_save_path)
                    self.get_logger().info(f'💾 已保存 {len(self.experience_buffer)} 条 RL 经验数据')
        
        # 游戏结束后停止决策
        if self.game_over:
            # 更新可视化显示胜负结果
            result_str = "🎉 胜利!" if self.game_result == 'victory' else "😢 失败!"
            with self.viz_update_lock:
                self.pending_state_update = (
                    1,
                    int(time.time()) % 10000,
                    0,
                    f"=== 游戏结束 ===\n"
                    f"{result_str}\n"
                    f"最终比分:\n"
                    f"  己方: {self.my_score}\n"
                    f"  敌方: {self.enemy_score}\n"
                    f"================\n"
                    f"队伍: {self.team}\n"
                    f"HP: {self.hp}/{self.max_hp}"
                )
            return  # 游戏结束，不再做决策
        
        # 更新 RL 环境状态
        if self.rl_env is not None:
            self.rl_env.update_my_state(self.x, self.y, self.hp)
            self.rl_env.update_enemy_state(self.enemy_x, self.enemy_y, self.enemy_hp)
            self.rl_env.buff_owner = self.buff_owner
            self.rl_env.my_score = self.my_score
            self.rl_env.enemy_score = self.enemy_score
        
        # 做出决策
        target, state = self.make_decision()
        
        # 将状态映射到 RL 动作 (用于数据收集)
        action = self._state_to_action(state)
        
        # RL 数据收集
        if self.rl_env is not None and self.collect_data:
            current_state = self.rl_env._get_observation()
            
            # 如果有上一个状态，存储经验
            if self.last_state is not None and self.experience_buffer is not None:
                # 计算奖励
                reward = self.rl_env._calculate_reward(self.last_action)
                done = self.rl_env._check_terminated()
                
                self.experience_buffer.push(
                    self.last_state,
                    self.last_action,
                    reward,
                    current_state,
                    done
                )
            
            # 保存当前状态和动作
            self.last_state = current_state
            self.last_action = action
        
        # 状态变化时发送新目标
        if target != self.target or state != self.state:
            self.target = target
            self.state = state
            
            # 构建状态信息
            buff_status = f"占领方: {self.buff_owner or '无'}"
            score_status = f"己方得分: {self.my_score}, 敌方得分: {self.enemy_score}"
            
            self.get_logger().info(
                f'📍 新目标: {state} -> ({target[0]:.2f}, {target[1]:.2f}) | {buff_status} | {score_status}'
            )
            
            # 发送导航目标
            self.send_nav_goal(target)
        
        # 更新可视化状态（线程安全）
        target_str = f"({self.target[0]:.1f}, {self.target[1]:.1f})" if self.target else "None"
        under_attack_str = "⚠️ 被攻击中!" if self.is_under_attack(2.0) else ""
        data_count = len(self.experience_buffer) if self.experience_buffer else 0
        
        with self.viz_update_lock:
            self.pending_state_update = (
                1,  # episode
                int(time.time()) % 10000,  # step
                180,  # game_time
                f"队伍: {self.team} {under_attack_str}\n"
                f"位置: ({self.x:.2f}, {self.y:.2f})\n"
                f"HP: {self.hp}/{self.max_hp}\n"
                f"分数: 己方{self.my_score} vs 敌方{self.enemy_score}\n"
                f"状态: {self.state}\n"
                f"目标: {target_str}\n"
                f"---RL 数据收集---\n"
                f"经验数: {data_count}\n"
                f"---伤害统计---\n"
                f"小弹丸: {self.damage_stats['small_bullet']}次\n"
                f"大弹丸: {self.damage_stats['large_bullet']}次\n"
                f"撞击: {self.damage_stats['collision']}次\n"
                f"总伤害: {self.total_damage_taken}"
            )
    
    def _state_to_action(self, state: str) -> int:
        """将决策状态映射到 RL 动作"""
        if state in ['go_buff']:
            return 0  # go_buff
        elif state in ['retreat', 'retreat_low_hp', 'retreat_heavy', 
                       'retreat_under_fire', 'retreating', 'healing', 'waiting']:
            return 1  # retreat
        elif state in ['chase']:
            return 2  # chase_enemy
        else:
            return 3  # defend
    
    def reset_game(self):
        """重置游戏状态，开始新一局"""
        self.get_logger().info('🔄 重置游戏...')
        
        # 重置分数
        self.my_score = 0
        self.enemy_score = 0
        
        # 重置增益点
        self.buff_owner = None
        
        # 重置游戏状态
        self.game_over = False
        self.game_result = None
        
        # 重置决策状态
        self.state = 'idle'
        self.target = None
        
        # 重置撤退状态
        self.retreat_start_time = 0.0
        
        # 重置伤害统计
        self.last_damage_time = 0.0
        self.last_damage_type = None
        self.damage_stats = {
            'small_bullet': 0,
            'large_bullet': 0,
            'collision': 0
        }
        self.total_damage_taken = 0
        
        # 重置 RL 环境
        if self.rl_env is not None:
            self.rl_env.reset()
        
        # 生成新的数据保存路径（递增序号）
        self.data_save_path = self._get_next_data_path()
        self.get_logger().info(f'📁 新数据将保存到: {self.data_save_path}')
        
        self.get_logger().info('✅ 游戏已重置，新一局开始！')

    def send_nav_goal(self, target: tuple):
        """发送导航目标到 NAV2"""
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
        
        # 发布目标供 RViz 显示
        self.goal_pub.publish(goal_msg.pose)
        
        # 更新可视化中的目标点（NAV坐标转GZ坐标）
        if self.use_viz and PYGLET_AVAILABLE:
            target_gz_x = target[0] + self.NAV_TO_GZ_OFFSET[0]
            target_gz_y = target[1] + self.NAV_TO_GZ_OFFSET[1]
            robot_name = f'{self.team}_sentry'
            with self.viz_update_lock:
                self.pending_target_update = (robot_name, target_gz_x, target_gz_y)
            self.get_logger().debug(f'🎯 目标点: NAV({target[0]:.2f}, {target[1]:.2f}) -> GZ({target_gz_x:.2f}, {target_gz_y:.2f})')
        
        # 发送到 NAV2
        self.nav_active = True
        future = self.nav_client.send_goal_async(
            goal_msg,
            feedback_callback=self.nav_feedback_callback
        )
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
    
    def nav_feedback_callback(self, feedback_msg):
        """导航反馈回调"""
        # 可以在这里处理导航进度
        pass
    
    def nav_result_callback(self, future):
        """导航结果回调"""
        result = future.result()
        status = result.status
        
        if status == GoalStatus.STATUS_SUCCEEDED:
            self.get_logger().info('🎯 到达目标点')
        elif status == GoalStatus.STATUS_ABORTED:
            self.get_logger().warn('⚠️ 导航中止')
        elif status == GoalStatus.STATUS_CANCELED:
            self.get_logger().info('🚫 导航取消')
        
        self.nav_active = False
    
    def start_visualization(self):
        """启动可视化线程"""
        def viz_loop():
            try:
                self.viewer = GazeboMapViewer()
                
                # 添加己方机器人 (使用 Gazebo 坐标)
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
                    # 从主线程获取更新（线程安全）
                    with self.viz_update_lock:
                        robot_update = self.pending_robot_update
                        enemy_update = self.pending_enemy_update
                        state_update = self.pending_state_update
                        target_update = self.pending_target_update
                        self.pending_robot_update = None
                        self.pending_enemy_update = None
                        self.pending_state_update = None
                        self.pending_target_update = None
                    
                    # 应用己方更新
                    if robot_update:
                        name, x, y, heading, hp = robot_update
                        self.viewer.update_robot(name, x, y, heading, hp)
                    
                    # 应用敌方更新
                    if enemy_update:
                        name, x, y, heading, hp = enemy_update
                        self.viewer.update_robot(name, x, y, heading, hp)
                    
                    if state_update:
                        episode, step, game_time, info = state_update
                        self.viewer.update_game_state(episode, step, game_time, info)
                    
                    # 应用目标点更新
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
    
    def save_rl_data(self):
        """保存 RL 数据到文件"""
        if self.experience_buffer is not None and len(self.experience_buffer) > 0:
            self.experience_buffer.save(self.data_save_path)
            self.get_logger().info(f'💾 已保存 {len(self.experience_buffer)} 条 RL 经验数据')
    
    def destroy_node(self):
        """销毁节点时保存数据"""
        self.save_rl_data()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    
    node = SentryDecisionNode()
    
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        # Ctrl+C 时保存数据
        node.save_rl_data()
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
