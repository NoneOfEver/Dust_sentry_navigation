import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import QoSProfile
from rclpy.action import ActionClient
import os
import inspect
import threading
import random
import time
import math
from sp_msgs.msg import Refree
from auto_aim_interfaces.msg import GimbalCmd
from geometry_msgs.msg import PoseStamped, Point, Quaternion
from std_msgs.msg import Float64
from sensor_msgs.msg import JointState
from visualization_msgs.msg import Marker, MarkerArray
from nav_msgs.msg import Path
from tf2_ros import Buffer, TransformListener
from tf2_ros import LookupException, ConnectivityException, ExtrapolationException

from rm_decision.callback_msg import CallBackMsg
from rm_decision.nav_to_pose import nav_to_pose
from std_msgs.msg import UInt8
from example_interfaces.msg import Float32
from ament_index_python.packages import get_package_share_directory
from nav2_msgs.action import NavigateToPose


class AutoFSM(Node):
    def __init__(self):
        super().__init__('auto_fsm_node')

        # 记录节点信息
        self.get_logger().info(f'FSM 节点启动，命名空间: {self.get_namespace()}')

        # 固定参数
        self.set_unhealth_robot_hp = 100

        # set Config: use installed share directory for robust path resolution
        share_dir = get_package_share_directory('rm_decision')
        self.yaml_path = os.path.join(share_dir, 'config', 'goal.yaml')
        self.goal_dict = dict()
        self.goal_path = []
        self.goal_path_2 = []  # 第二条路径
        self.current_path = 'path'  # 当前使用的路径配置
        self.nav_goal_name = []
        self.nav_timeout = 10.0
        self.msg_callback = CallBackMsg()
        self.FSM_state = 0
        self.flag = True
        self.chase_enabled = True
        self.chase_distance = 6.0
        self.enemy_x = None
        self.enemy_y = None
        self.enemy_last_time = None
        self.last_chase_time = None  # 追击冷却时间戳
        self.chase_cooldown = 30.0  # 30秒冷却
        self.center_spin_distance = 0.8  # 到达中心增益点后开启小陀螺的距离阈值
        self.center_goal_key = None
        self.spin_mode_on = False

        # 隧道穿越配置 (坐标在 goal.yaml 中配置, 默认为占位)
        self.tunnel_entrance = [0.0, 0.0]     # 隧道入口触发点
        self.tunnel_trigger_range = 1.0       # 距入口多远触发 (米)
        self.tunnel_goal_key = 5              # 出口点对应的键
        self.tunnel_speed_limit = 0.5         # 穿越时降速 (m/s)
        self.tunnel_gimbal_pitch_diff = -0.6  # 穿越时收云台 pitch_diff (可调)
        self.tunnel_exit_tolerance = 0.3      # 到达出口判定距离 (米)
        self.normal_speed_limit = 2.5         # 非穿越时的正常速度上限
        self._tunnel_check_tick = 0           # TF 采样节流计数

        # 敌方可视化参数
        self.declare_parameter('marker_frame', 'map')
        self.declare_parameter('gimbal_height', 0.2)
        self.declare_parameter('marker_scale', 0.3)
        self.declare_parameter('marker_lifetime', 0.5)
        self.declare_parameter('marker_timeout', 0.5)
        self.declare_parameter('encircle_radius', 2.0)
        self.declare_parameter('encircle_points', 16)

        self.marker_frame = self.get_parameter('marker_frame').value
        self.gimbal_height = self.get_parameter('gimbal_height').value
        self.marker_scale = self.get_parameter('marker_scale').value
        self.marker_lifetime = self.get_parameter('marker_lifetime').value
        self.marker_timeout = self.get_parameter('marker_timeout').value
        self.encircle_radius = self.get_parameter('encircle_radius').value
        self.encircle_points = self.get_parameter('encircle_points').value

        # 敌方测量状态
        self.armor_distance = 0.0
        self.gimbal_yaw = 0.0
        self.gimbal_pitch = 0.0
        self.last_armor_time = None
        self.marker_visible = False

        # TF 监听器用于获取机器人位置
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.robot_x = 0.0
        self.robot_y = 0.0

        #Init
        self.yaml_read_custom()
        self.init_wait_for_messages()

        # Set rate
        self.rate = self.create_rate(0.5)
        self.rate_nav = self.create_rate(100)

        # receive path
        self.goal_path_attack = self.goal_path.copy()  # 保存进攻路径
        self.goal_path_heal = self.goal_path_2.copy()  # 保存回血路径

        #接收话题
        self.refree_sub = self.create_subscription(Refree, "/receive_data", self.msg_callback.callback_refree, QoSProfile(depth=1))
        self.armor_distance_sub = self.create_subscription(
            Float64,
            'armor_distance',
            self.armor_distance_callback,
            QoSProfile(depth=10)
        )
        self.gimbal_joint_sub = self.create_subscription(
            JointState,
            'serial/gimbal_joint_state',
            self.gimbal_joint_callback,
            QoSProfile(depth=10)
        )

        # Connect to Navigation (ActionClient)
        self.nav_client = ActionClient(self, NavigateToPose, 'navigate_to_pose')
        self.get_logger().info('等待 navigator 服务器连接...')
        max_attempts = 30  # 最多等待 30 秒
        attempts = 0
        while not self.nav_client.wait_for_server(timeout_sec=1.0):
            attempts += 1
            if attempts >= max_attempts:
                self.get_logger().error(f'导航服务连接失败! 已尝试 {max_attempts} 次')
                break
            self.get_logger().info(f'导航服务不可用，继续等待... ({attempts}/{max_attempts})')
        self.get_logger().info('成功连接导航服务')

        # 发布 cmd_spin 话题（控制小陀螺模式）
        self.cmd_spin_pub = self.create_publisher(Float32, '/cmd_spin', 10)

        # 发布隧道穿越相关话题：隧道标志 + 速度限制 + 云台命令
        self.tunnel_cmd_pub = self.create_publisher(Float32, '/cmd_tunnel', 10)
        self.speed_limit_pub = self.create_publisher(Float32, '/cmd_speed_limit', 10)
        self.gimbal_cmd_pub = self.create_publisher(GimbalCmd, '/solver/cmd_gimbal', 10)

        self.get_logger().info('等待 3 秒，让所有消息都被正常接收...')
        time.sleep(3) # 停滞三秒，让所有 msg 都被正常接收
        self.get_logger().info('初始化完成，启动 FSM 线程...')

        #启动多个线程
        self.thread_FSM_state_ = threading.Thread(target=self.thread_FSM_state)
        self.thread_FSM_state_.start()
        self.thread_FSM_ = threading.Thread(target=self.thread_FSM)
        self.thread_FSM_.start()

        # 发布敌方可视化
        self.marker_pub = self.create_publisher(MarkerArray, 'enemy_marker', 10)
        self.enemy_pos_pub = self.create_publisher(PoseStamped, 'enemy_position', 10)
        self.encircle_path_pub = self.create_publisher(Path, 'encircle_path', 10)
        self.marker_timer = self.create_timer(0.05, self.publish_marker)

    def yaml_read_custom(self):
        """读取YAML配置，支持多条路径"""
        import yaml
        with open(self.yaml_path, 'r', encoding='utf-8') as f:
            cfg = f.read()
            data = yaml.safe_load(cfg)
            # 分离路径配置和其他配置
            self.goal_dict = {k: v for k, v in data.items() if isinstance(k, int)}
            self.nav_goal_name = list(self.goal_dict.keys())
            self.goal_path = data.get('path', [])  # 默认路径
            self.goal_path_2 = data.get('path2', [])  # 第二条路径
            if len(self.goal_path) >= 3:
                self.center_goal_key = self.goal_path[2]

            # 隧道穿越配置
            self.tunnel_entrance = data.get('tunnel_entrance', [0.0, 0.0])
            self.tunnel_trigger_range = float(data.get('tunnel_trigger_range', 1.0))
            self.tunnel_goal_key = int(data.get('tunnel_goal_key', 5))
            self.get_logger().info(
                f'隧道配置: 入口{self.tunnel_entrance} 触发范围{self.tunnel_trigger_range}m '
                f'出口键{self.tunnel_goal_key}')

    def set_spin_mode(self, enable: bool):
        """统一控制小陀螺，避免重复发布相同状态"""
        if self.spin_mode_on == enable:
            return
        spin_msg = Float32()
        spin_msg.data = 1.0 if enable else 0.0
        self.cmd_spin_pub.publish(spin_msg)
        self.spin_mode_on = enable
        if enable:
            self.get_logger().info("小陀螺模式已开启 (spin_mode = 1)")
        else:
            self.get_logger().info("小陀螺模式已关闭 (spin_mode = 0)")
    
    def switch_path(self, path_name='path'):
        """动态切换使用的路径"""
        if path_name == 'path':
            self.goal_path = self.goal_path_attack.copy()
            self.current_path = 'path'
            self.get_logger().info('已切换到路径1')
            self.get_logger().info(f'✅ 已切换到路径1 | 路径点数: {len(self.goal_path)}')
        elif path_name == 'path2':
            self.goal_path = self.goal_path_heal.copy()
            self.current_path = 'path2'
            self.get_logger().info('已切换到路径2')
            self.get_logger().info(f'✅ 已切换到路径2 | 路径点数: {len(self.goal_path)}')
        else:
            self.get_logger().warn(f'未知路径: {path_name}')

    def diagnose_nav_status(self):
        """诊断导航系统状态"""
        try:
            # 获取节点命名空间
            namespace = self.get_namespace()
            
            # 构建预期的 Action 服务名称
            if namespace == '/' or namespace == '':
                expected_action_name = '/navigate_to_pose'
            else:
                if namespace.endswith('/'):
                    expected_action_name = f'{namespace}navigate_to_pose'
                else:
                    expected_action_name = f'{namespace}/navigate_to_pose'
            
            # 检查导航 Action 连接
            nav_ready = self.nav_client.wait_for_server(timeout_sec=0.1)
            
            status_msg = f'[导航诊断] 命名空间: {namespace} | 预期 Action: {expected_action_name} | 就绪: {nav_ready}'
            
            if nav_ready:
                self.get_logger().info(status_msg)
            else:
                self.get_logger().warn(status_msg)
                
        except Exception as e:
            self.get_logger().error(f'[导航诊断] 诊断失败: {str(e)}')

    def init_wait_for_messages(self):
        message_topics = [
            (Refree, "/receive_data"),
        ]
        for message_type, topic in message_topics:
            self.get_logger().info(f'等待 {topic} 消息')
            nav_to_pose.wait_for_message(self, message_type, topic)

    def _check_chase_cooldown(self) -> bool:
        """检查追击冷却是否已结束"""
        if self.last_chase_time is None:
            return True  # 首次追击，无冷却限制
        elapsed = time.time() - self.last_chase_time
        if elapsed >= self.chase_cooldown:
            return True  # 冷却已结束，可以再次追击
        return False  # 仍在冷却期内

    def thread_FSM_state(self):
        log_counter = 0  # 用于定期输出诊断日志
        while rclpy.ok():
            self.state_update()
            
            # 每 100 次迭代（约 1 秒）输出一次诊断信息
            log_counter += 1
            if log_counter >= 100:
                self.diagnose_nav_status()
                log_counter = 0
            
            self.rate_nav.sleep()

    def state_update(self):
        stage = int(self.msg_callback.stage_enum or 0)
        remain_time = int(self.msg_callback.stage_remain_time or 0)
        hp = int(self.msg_callback.current_robot_hp or 400)
        buff = int(self.msg_callback.middle_buff_status or 0)

        # 比赛未开始 / 准备 / 自检 -> 待命
        if stage in [0, 1, 2, 3]:
            self.FSM_state = 0
            return

        # 比赛结束(结算) -> 待命
        if stage == 5:
            self.FSM_state = 0
            return
        # 最后 30 秒：激进进攻，降低回血阈值
        # if 0 < remain_time <= 30:
        #     if hp > 50:
        #         self.FSM_state = 1  # 激进进攻
        #         return

         # 中央增益区被对方占领 -> 优先争夺（进攻）
        if buff != 1:
            if hp > self.set_unhealth_robot_hp:
                self.FSM_state = 1  # 血量充足：正常进攻争夺
                return

        # 血量管理（在增益区被占领检查之后）
        hp_threshold = 150
        if hp <= hp_threshold and 0 < hp <= 400:
            self.FSM_state = 2  # 回血
            self.flag = False
            return  # ✅ 回血优先，不再检查追击

        # 隧道穿越：机器人到达隧道入口附近且血量充裕时，穿过隧道（回血优先，故放在回血之后）
        if hp > self.set_unhealth_robot_hp and self._check_tunnel_trigger():
            self.FSM_state = 5
            return

        # 敌方追击：当检测到敌方位置,占领区域已经被我方占领且自身血量充裕时，优先追击敌方
        # 加入30秒冷却，防止频繁触发追击决策
        should_chase = self.should_chase_enemy()
        cooldown_ok = self._check_chase_cooldown()
        can_chase = should_chase and buff == 1 and hp > self.set_unhealth_robot_hp
        
        if can_chase and cooldown_ok:
            self.FSM_state = 4
            self.last_chase_time = time.time()
            self.get_logger().info(f'[追击触发] 敌方位置: ({self.enemy_x:.2f}, {self.enemy_y:.2f}) | 血量: {hp}HP | 冷却就绪')
            return
        # # 诊断信息：显示追击条件检查结果
        # if self.enemy_x is not None or self.enemy_y is not None:
        #     distance = None
        #     if self.enemy_x is not None and self.enemy_y is not None:
        #         distance = ((self.enemy_x - self.robot_x) ** 2 + (self.enemy_y - self.robot_y) ** 2) ** 0.5
        #     distance_str = f'{distance:.2f}m' if distance is not None else '未知'
        #     chase_status = (f'[追击诊断] 敌方检测: {should_chase or "未知"} | 区域占领(buff={buff or "未知"}): {buff==1} | '
        #                   f'血量({hp}HP>100): {hp>100} | 冷却: {cooldown_ok} | '
        #                   f'距离: {distance_str} | 最终决策: {can_chase}')
        #     if can_chase:
        #         self.get_logger().info(chase_status)
        #     elif should_chase or buff == 2 or hp > 100:  # 只要有任何条件部分满足就输出警告
        #         self.get_logger().warn(chase_status)
        
        if can_chase and self._check_chase_cooldown():
            self.FSM_state = 4
            self.last_chase_time = time.time()  # 记录追击时间
            return
        
        # 默认进攻
        if self.flag and 0 < hp <= 400:
            self.FSM_state = 1
        else:
            self.FSM_state = 1  # 默认进攻

    def thread_FSM(self):
        self.get_logger().info('准备完成, 等待比赛开始')
        while rclpy.ok():
            if self.FSM_state == 0:
                self.mission_standby()# 待命状态: 比赛未开始或已结束, 原地等待
            elif self.FSM_state == 1:
                self.mission_attack()# 进攻状态: 血量充足时, 前往敌方增益区或对方占领的中央增益区
            elif self.FSM_state == 2:
                self.mission_restore()# 回血状态: 血量较低时, 前往己方增益区或未被占领的中央增益区回血
            elif self.FSM_state == 3:
                self.mission_resist()# 回防就位: 比赛开始前的 5s 倒计时, 前往回防位置准备
            elif self.FSM_state == 4:
                self.mission_chase()# 追击敌方: 当检测到敌方位置且血量允许时, 前往敌方位置进行追击
            elif self.FSM_state == 5:
                self.mission_tunnel()# 通过隧道: 机器人在隧道入口附近时, 穿过隧道到出口

    def mission_standby(self):
        """待命状态: 比赛未开始或已结束, 原地等待"""
        self.get_logger().info('待命中, 等待比赛开始...')
        self.set_spin_mode(False)
        while self.FSM_state == 0 and rclpy.ok():
            self.rate.sleep()
        self.get_logger().info('退出待命')

    def mission_attack(self):
        self.get_logger().info("开始进攻")
        self.switch_path('path')  # 血量高时使用路径1（进攻路线）
        self.set_spin_mode(False)
        while self.FSM_state == 1 and rclpy.ok():
            self.get_logger().info("正在进攻状态中...")
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            goal_pose.pose.position.x = self.goal_dict[self.goal_path[2]][0]
            goal_pose.pose.position.y = self.goal_dict[self.goal_path[2]][1]
            goal_pose.pose.orientation.w = 0.0
            self.get_logger().info(f'📍 当前路径: {self.current_path} | 路径点数: {len(self.goal_path)} | 路径列表: {self.goal_path}')
            self.send_nav_goal(goal_pose)
            self.rate.sleep()
        self.set_spin_mode(False)
        self.get_logger().info("退出进攻")

    
    def mission_restore(self):
        self.get_logger().info("开始回血")
        self.switch_path('path2')  # 血量低时使用路径2（回血路线）
        self.flag = False
        self.set_spin_mode(False)
        while self.FSM_state == 2 and rclpy.ok():
            self.get_logger().info("正在回血状态中...")
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            goal_pose.pose.position.x = self.goal_dict[self.goal_path[2]][0]
            goal_pose.pose.position.y = self.goal_dict[self.goal_path[2]][1]
            goal_pose.pose.orientation.w = 0.0
            self.get_logger().info(f'📍 当前路径: {self.current_path} | 路径点数: {len(self.goal_path)} | 路径列表: {self.goal_path}')
            self.send_nav_goal(goal_pose)
            if(self.msg_callback.current_robot_hp>=self.set_unhealth_robot_hp+100):
                self.flag = True
            self.rate.sleep()
        self.set_spin_mode(False)
        self.get_logger().info("退出回血")
            

    def mission_resist(self):
        self.get_logger().info("开始回防")
        self.set_spin_mode(False)
        while self.FSM_state == 3 and rclpy.ok():
            self.get_logger().info("正在回防状态中...")
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            goal_pose.pose.position.x = self.goal_dict[self.goal_path[0]][0]
            goal_pose.pose.position.y = self.goal_dict[self.goal_path[0]][1]
            goal_pose.pose.orientation.w = 0.0

            self.send_nav_goal(goal_pose)
            self.rate.sleep()
        self.get_logger().info("退出回防")

    def armor_distance_callback(self, msg: Float64):
        self.armor_distance = msg.data
        self.last_armor_time = self.get_clock().now()

    def gimbal_joint_callback(self, msg: JointState):
        for i, name in enumerate(msg.name):
            if 'yaw' in name.lower():
                self.gimbal_yaw = msg.position[i]
            elif 'pitch' in name.lower():
                self.gimbal_pitch = msg.position[i]

    def publish_marker(self):
        if self.last_armor_time is None:
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        time_since_last = (self.get_clock().now() - self.last_armor_time).nanoseconds / 1e9
        if time_since_last > self.marker_timeout:
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        if self.armor_distance <= 0.1:
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        horizontal_dist = self.armor_distance * math.cos(self.gimbal_pitch)
        vertical_dist = self.armor_distance * math.sin(self.gimbal_pitch)

        enemy_x = horizontal_dist
        enemy_y = 0.0
        enemy_z = self.gimbal_height + vertical_dist

        self.enemy_x = enemy_x
        self.enemy_y = enemy_y
        self.enemy_last_time = time.time()

        self.publish_all_markers(enemy_x, enemy_y, enemy_z)
        self.publish_enemy_position(enemy_x, enemy_y, enemy_z)
        self.publish_encircle_path(enemy_x, enemy_y, enemy_z)
        self.marker_visible = True

    def publish_all_markers(self, enemy_x: float, enemy_y: float, enemy_z: float):
        marker_array = MarkerArray()

        enemy_sphere = Marker()
        enemy_sphere.header.frame_id = self.marker_frame
        enemy_sphere.header.stamp = self.get_clock().now().to_msg()
        enemy_sphere.ns = 'enemy'
        enemy_sphere.id = 0
        enemy_sphere.type = Marker.SPHERE
        enemy_sphere.action = Marker.ADD
        enemy_sphere.pose.position.x = enemy_x
        enemy_sphere.pose.position.y = enemy_y
        enemy_sphere.pose.position.z = enemy_z
        enemy_sphere.pose.orientation.w = 1.0
        enemy_sphere.scale.x = self.marker_scale
        enemy_sphere.scale.y = self.marker_scale
        enemy_sphere.scale.z = self.marker_scale
        enemy_sphere.color.r = 1.0
        enemy_sphere.color.g = 0.0
        enemy_sphere.color.b = 0.0
        enemy_sphere.color.a = 0.8
        enemy_sphere.lifetime.sec = 0
        enemy_sphere.lifetime.nanosec = int(self.marker_lifetime * 1e9)
        marker_array.markers.append(enemy_sphere)

        line_marker = Marker()
        line_marker.header.frame_id = self.marker_frame
        line_marker.header.stamp = self.get_clock().now().to_msg()
        line_marker.ns = 'enemy_line'
        line_marker.id = 1
        line_marker.type = Marker.LINE_STRIP
        line_marker.action = Marker.ADD
        p1 = Point()
        p1.x, p1.y, p1.z = 0.0, 0.0, self.gimbal_height
        p2 = Point()
        p2.x, p2.y, p2.z = enemy_x, enemy_y, enemy_z
        line_marker.points = [p1, p2]
        line_marker.scale.x = 0.02
        line_marker.color.r = 1.0
        line_marker.color.g = 1.0
        line_marker.color.b = 0.0
        line_marker.color.a = 0.6
        line_marker.lifetime.sec = 0
        line_marker.lifetime.nanosec = int(self.marker_lifetime * 1e9)
        marker_array.markers.append(line_marker)

        waypoints = self.generate_circle_waypoints(enemy_x, enemy_y, enemy_z)

        waypoint_spheres = Marker()
        waypoint_spheres.header.frame_id = self.marker_frame
        waypoint_spheres.header.stamp = self.get_clock().now().to_msg()
        waypoint_spheres.ns = 'encircle_waypoints'
        waypoint_spheres.id = 2
        waypoint_spheres.type = Marker.SPHERE_LIST
        waypoint_spheres.action = Marker.ADD
        for pose in waypoints:
            waypoint_spheres.points.append(pose.pose.position)
        waypoint_spheres.scale.x = 0.15
        waypoint_spheres.scale.y = 0.15
        waypoint_spheres.scale.z = 0.15
        waypoint_spheres.color.r = 0.0
        waypoint_spheres.color.g = 1.0
        waypoint_spheres.color.b = 0.0
        waypoint_spheres.color.a = 0.7
        waypoint_spheres.lifetime.sec = 0
        waypoint_spheres.lifetime.nanosec = int(self.marker_lifetime * 1e9)
        marker_array.markers.append(waypoint_spheres)

        circle_outline = Marker()
        circle_outline.header.frame_id = self.marker_frame
        circle_outline.header.stamp = self.get_clock().now().to_msg()
        circle_outline.ns = 'encircle_outline'
        circle_outline.id = 3
        circle_outline.type = Marker.LINE_STRIP
        circle_outline.action = Marker.ADD
        for pose in waypoints:
            circle_outline.points.append(pose.pose.position)
        if len(circle_outline.points) > 0:
            circle_outline.points.append(circle_outline.points[0])
        circle_outline.scale.x = 0.05
        circle_outline.color.r = 0.0
        circle_outline.color.g = 1.0
        circle_outline.color.b = 1.0
        circle_outline.color.a = 0.5
        circle_outline.lifetime.sec = 0
        circle_outline.lifetime.nanosec = int(self.marker_lifetime * 1e9)
        marker_array.markers.append(circle_outline)

        self.marker_pub.publish(marker_array)

    def generate_circle_waypoints(self, center_x: float, center_y: float, center_z: float):
        waypoints = []
        angle_step = 2 * math.pi / self.encircle_points
        for i in range(self.encircle_points):
            angle = i * angle_step
            x = center_x + self.encircle_radius * math.cos(angle)
            y = center_y + self.encircle_radius * math.sin(angle)
            z = center_z
            pose = PoseStamped()
            pose.header.frame_id = self.marker_frame
            pose.header.stamp = self.get_clock().now().to_msg()
            pose.pose.position.x = x
            pose.pose.position.y = y
            pose.pose.position.z = z
            yaw = math.atan2(center_y - y, center_x - x)
            pose.pose.orientation = self.euler_to_quaternion(0, 0, yaw)
            waypoints.append(pose)
        return waypoints

    def publish_delete_marker(self):
        marker_array = MarkerArray()
        for ns, id in [('enemy', 0), ('enemy_line', 1), ('encircle_waypoints', 2), ('encircle_outline', 3)]:
            marker = Marker()
            marker.header.frame_id = self.marker_frame
            marker.header.stamp = self.get_clock().now().to_msg()
            marker.ns = ns
            marker.id = id
            marker.action = Marker.DELETE
            marker_array.markers.append(marker)
        self.marker_pub.publish(marker_array)

    def publish_enemy_position(self, x: float, y: float, z: float):
        pose = PoseStamped()
        pose.header.frame_id = self.marker_frame
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.pose.position.x = x
        pose.pose.position.y = y
        pose.pose.position.z = z
        pose.pose.orientation.w = 1.0
        self.enemy_pos_pub.publish(pose)

    def get_robot_position(self):
        try:
            transform = self.tf_buffer.lookup_transform(
                self.marker_frame,
                'chassis',
                rclpy.time.Time(),
                timeout=rclpy.duration.Duration(seconds=0.1)
            )
            self.robot_x = transform.transform.translation.x
            self.robot_y = transform.transform.translation.y
            return True
        except (LookupException, ConnectivityException, ExtrapolationException):
            return False

    def find_nearest_waypoint(self, waypoints):
        if not waypoints:
            return None
        self.get_robot_position()
        min_distance = float('inf')
        nearest_waypoint = waypoints[0]
        for wp in waypoints:
            dx = wp.pose.position.x - self.robot_x
            dy = wp.pose.position.y - self.robot_y
            distance = math.sqrt(dx * dx + dy * dy)
            if distance < min_distance:
                min_distance = distance
                nearest_waypoint = wp
        return nearest_waypoint

    def publish_encircle_path(self, center_x: float, center_y: float, center_z: float):
        waypoints = self.generate_circle_waypoints(center_x, center_y, center_z)
        path = Path()
        path.header.frame_id = self.marker_frame
        path.header.stamp = self.get_clock().now().to_msg()
        path.poses = waypoints
        self.encircle_path_pub.publish(path)
        if waypoints and self.FSM_state == 4:
            nearest_wp = self.find_nearest_waypoint(waypoints)
            if nearest_wp is not None:
                self.send_nav_goal(nearest_wp)

    # def enemy_position_callback(self, msg: PoseStamped):
    #     self.enemy_x = msg.pose.position.x
    #     self.enemy_y = msg.pose.position.y
    #     self.enemy_last_time = time.time()

    def should_chase_enemy(self) -> bool:
        """检查是否应该追击敌方，返回详细的诊断信息"""
        # 检查各个条件
        condition_1 = self.chase_enabled
        condition_2 = self.enemy_last_time is not None
        condition_3 = True
        condition_4 = True
        condition_5 = True
        distance = None
        
        if condition_2:
            condition_3 = time.time() - self.enemy_last_time <= 1.0
        
        if self.msg_callback.current_robot_hp is not None:
            condition_4 = self.msg_callback.current_robot_hp > self.set_unhealth_robot_hp
        else:
            condition_4 = False
        
        condition_5 = distance <= self.chase_distance
        
        result = condition_1  and condition_2 and condition_3 and condition_4 and condition_5
        
        # 当有部分条件不满足时输出诊断信息
        if condition_2 and (not result):  # 只有检测到敌方时才输出诊断
            self.get_logger().debug(
                f'[敌方检测诊断] 追击启用: {condition_1} | '
                f' 时间戳: {condition_2} | '
                f'数据实时性: {condition_3} | 血量({self.msg_callback.current_robot_hp}HP): {condition_4} | '
                f'距离({distance:.2f}m<=5.0m): {condition_5} | 综合: {result}'
            )
        
        return result

    def mission_chase(self):
        self.get_logger().info("开始追击敌方")
        self.set_spin_mode(False)
        while self.FSM_state == 4 and rclpy.ok():
            if self.enemy_x is None or self.enemy_y is None:
                self.rate.sleep()
                continue
            self.get_logger().info("正在追击状态中...")
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            goal_pose.pose.position.x = float(self.enemy_x)
            goal_pose.pose.position.y = float(self.enemy_y)
            goal_pose.pose.orientation.w = 0.0
            self.send_nav_goal(goal_pose)
            self.rate.sleep()
        self.set_spin_mode(False)
        self.get_logger().info("退出追击")

    def set_speed_limit(self, limit: float):
        """发布速度限制到 /cmd_speed_limit, 供 fake_vel_transform 钳制速度"""
        msg = Float32()
        msg.data = float(limit)
        self.speed_limit_pub.publish(msg)
        self.get_logger().info(f'速度限制已设置: {limit} m/s')

    def set_tunnel_mode(self, enable: bool):
        """发布过洞模式标志到 /cmd_tunnel, 供串口驱动置 CmdVelPacket.tunnel_mode 位下发给下位机"""
        msg = Float32()
        msg.data = 1.0 if enable else 0.0
        self.tunnel_cmd_pub.publish(msg)
        self.get_logger().info(f'过洞模式: {"开启" if enable else "关闭"} (cmd_tunnel={msg.data})')

    def set_gimbal_pitch_diff(self, pitch_diff: float):
        """通过 /solver/cmd_gimbal 设置云台 pitch_diff (负值=收云台/炮管下压)"""
        cmd = GimbalCmd()
        cmd.pitch_diff = float(pitch_diff)
        cmd.yaw_diff = 0.0
        cmd.fire_advice = False
        self.gimbal_cmd_pub.publish(cmd)
        self.get_logger().info(f'云台 pitch_diff 已设置: {pitch_diff:.2f}')

    def _check_tunnel_trigger(self) -> bool:
        """机器人距隧道入口 <= trigger_range 即触发穿越; TF 每 ~1s 采样一次"""
        self._tunnel_check_tick += 1
        if self._tunnel_check_tick % 100 != 0:  # state_update 100Hz, 每 1s 检查一次
            return False
        if not self.get_robot_position():
            return False
        dist = math.hypot(self.robot_x - self.tunnel_entrance[0],
                          self.robot_y - self.tunnel_entrance[1])
        if dist <= self.tunnel_trigger_range:
            self.get_logger().info(
                f'[隧道触发] 距隧道入口 {dist:.2f}m <= {self.tunnel_trigger_range}m')
            return True
        return False

    def _reached_tunnel_exit(self) -> bool:
        """是否已到达隧道出口点"""
        if not self.get_robot_position():
            return False
        exit_pt = self.goal_dict.get(self.tunnel_goal_key, [0.0, 0.0])
        dist = math.hypot(self.robot_x - float(exit_pt[0]),
                          self.robot_y - float(exit_pt[1]))
        return dist <= self.tunnel_exit_tolerance

    def mission_tunnel(self):
        """通过隧道: 降速+收云台, 导航到隧道出口点, 到达后恢复"""
        self.get_logger().info("开始穿越隧道")
        self.set_spin_mode(False)
        self.set_tunnel_mode(True)                                       # 下位机进入过洞模式
        self.set_speed_limit(self.tunnel_speed_limit)                    # 降速
        self.set_gimbal_pitch_diff(self.tunnel_gimbal_pitch_diff)        # 收云台
        while self.FSM_state == 5 and rclpy.ok():
            if self._reached_tunnel_exit():
                self.get_logger().info("已到达隧道出口, 穿越完成")
                break
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            exit_pt = self.goal_dict.get(self.tunnel_goal_key, [0.0, 0.0])
            goal_pose.pose.position.x = float(exit_pt[0])
            goal_pose.pose.position.y = float(exit_pt[1])
            goal_pose.pose.orientation.w = 0.0
            self.get_logger().info(
                f'📍 穿越隧道目标: ({goal_pose.pose.position.x:.2f}, {goal_pose.pose.position.y:.2f})')
            self.send_nav_goal(goal_pose)
            self.rate.sleep()
        # 恢复速度与云台, 退出过洞模式
        self.set_tunnel_mode(False)
        self.set_speed_limit(self.normal_speed_limit)
        self.set_gimbal_pitch_diff(0.0)
        self.FSM_state = 1  # 回到进攻, 交由 state_update 重新裁决
        self.get_logger().info("退出穿越隧道")

    def send_nav_goal(self, goal_pose: PoseStamped):
        """发送导航目标，带重试机制"""
        max_retries = 3
        retry_count = 0
        
        while retry_count < max_retries:
            if self.nav_client.wait_for_server(timeout_sec=1.0):
                try:
                    goal_msg = NavigateToPose.Goal()
                    goal_msg.pose = goal_pose
                    self.get_logger().info(f'发送导航目标: ({goal_pose.pose.position.x:.2f}, {goal_pose.pose.position.y:.2f})')
                    self.nav_client.send_goal_async(goal_msg)
                    return  # 成功发送，退出
                except Exception as e:
                    self.get_logger().error(f'发送导航目标失败: {str(e)}')
                    retry_count += 1
                    if retry_count < max_retries:
                        self.get_logger().info(f'尝试重新发送目标 ({retry_count}/{max_retries-1})')
                        time.sleep(0.5)
            else:
                retry_count += 1
                if retry_count < max_retries:
                    self.get_logger().warn(f'导航服务不可用，尝试重连 ({retry_count}/{max_retries-1})')
                    time.sleep(0.5)
        
        self.get_logger().warn(f'导航服务不可用，已跳过目标 ({goal_pose.pose.position.x:.2f}, {goal_pose.pose.position.y:.2f})')

    @staticmethod
    def euler_to_quaternion(roll: float, pitch: float, yaw: float) -> Quaternion:
        cy = math.cos(yaw * 0.5)
        sy = math.sin(yaw * 0.5)
        cp = math.cos(pitch * 0.5)
        sp = math.sin(pitch * 0.5)
        cr = math.cos(roll * 0.5)
        sr = math.sin(roll * 0.5)
        q = Quaternion()
        q.w = cr * cp * cy + sr * sp * sy
        q.x = sr * cp * cy - cr * sp * sy
        q.y = cr * sp * cy + sr * cp * sy
        q.z = cr * cp * sy - sr * sp * cy
        return q

def main():
    rclpy.init()
    auto_fsm = AutoFSM()
    executor = MultiThreadedExecutor()
    executor.add_node(auto_fsm)

    try:
        executor.spin()
    finally:
        executor.shutdown()
        auto_fsm.destroy_node()
        rclpy.shutdown()

if __name__ == '__main__':
    main()
    
        
        

        
    