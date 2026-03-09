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

    def switch_path(self, path_name='path'):
        """动态切换使用的路径"""
        if path_name == 'path':
            self.goal_path = self.goal_path
            self.current_path = 'path'
            self.get_logger().info('已切换到路径1')
        elif path_name == 'path2':
            self.goal_path = self.goal_path_2
            self.current_path = 'path2'
            self.get_logger().info('已切换到路径2')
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
        if stage in [0, 1, 2]:
            self.FSM_state = 0
            return

        # 5s 倒计时 -> 回防就位
        if stage == 3:
            self.FSM_state = 3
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

        # 优先级最高，确保追击状态中区域变化能立即响应
        if self.FSM_state == 4 and buff != 1:
            self.FSM_state = 1  # 立即切换到进攻争夺
            self.get_logger().info('追击中增益区被对方占领，切换到进攻争夺')
            return

        # 中央增益区被对方占领 -> 优先争夺（进攻）
        if buff != 1:
            if hp > self.set_unhealth_robot_hp:
                self.FSM_state = 1  # 血量充足：正常进攻争夺
                return
            elif hp > 100:
                self.FSM_state = 1
                self.get_logger().info(f'敌方占领增益区，血量低({hp}HP)但仍执行争夺')
                return
            
        # 敌方追击：当检测到敌方位置,占领区域已经被我方占领且自身血量充裕时，优先追击敌方
        # 加入30秒冷却，防止频繁触发追击决策
        should_chase = self.should_chase_enemy()
        cooldown_ok = self._check_chase_cooldown()
        can_chase = should_chase and buff == 1 and hp > self.set_unhealth_robot_hp
        
        # 诊断信息：显示追击条件检查结果
        if self.enemy_x is not None or self.enemy_y is not None:
            distance = None
            if self.enemy_x is not None and self.enemy_y is not None:
                distance = ((self.enemy_x - self.robot_x) ** 2 + (self.enemy_y - self.robot_y) ** 2) ** 0.5
            distance_str = f'{distance:.2f}m' if distance is not None else '未知'
            chase_status = (f'[追击诊断] 敌方检测: {should_chase or "未知"} | 区域占领(buff={buff or "未知"}): {buff==1} | '
                          f'血量({hp}HP>100): {hp>100} | 冷却: {cooldown_ok} | '
                          f'距离: {distance_str} | 最终决策: {can_chase}')
            if can_chase:
                self.get_logger().info(chase_status)
            elif should_chase or buff == 2 or hp > 100:  # 只要有任何条件部分满足就输出警告
                self.get_logger().warn(chase_status)
        
        if can_chase and self._check_chase_cooldown():
            self.FSM_state = 4
            self.last_chase_time = time.time()  # 记录追击时间
            return

        # 血量管理
        # 时间充裕(>120s)时采用保守阈值，否则用默认阈值（目前未采用）
        hp_threshold = 150 # if remain_time > 120 else self.set_unhealth_robot_hp

        if hp > hp_threshold and self.flag and 0 < hp <= 400:
            self.FSM_state = 1  # 进攻
        elif hp <= hp_threshold and 0 < hp <= 400:
            self.FSM_state = 2  # 回血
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

    def mission_standby(self):
        """待命状态: 比赛未开始或已结束, 原地等待"""
        self.get_logger().info('待命中, 等待比赛开始...')
        # 发送小陀螺关闭信号
        spin_msg = Float32()
        spin_msg.data = 0.0
        self.cmd_spin_pub.publish(spin_msg)
        self.get_logger().info("小陀螺模式已关闭 (spin_mode = 0)")
        while self.FSM_state == 0 and rclpy.ok():
            self.rate.sleep()
        self.get_logger().info('退出待命')

    def mission_attack(self):
        self.get_logger().info("开始进攻")
        self.switch_path('path')  # 血量高时使用路径1（进攻路线）
        # 发送小陀螺激活信号（值为1表示激活小陀螺）
        spin_msg = Float32()
        spin_msg.data = 1.0
        self.cmd_spin_pub.publish(spin_msg)
        self.get_logger().info("小陀螺模式已激活 (spin_mode = 1)")
        while self.FSM_state == 1 and rclpy.ok():
            self.get_logger().info("正在进攻状态中...")
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            goal_pose.pose.position.x = self.goal_dict[self.goal_path[2]][0]
            goal_pose.pose.position.y = self.goal_dict[self.goal_path[2]][1]
            goal_pose.pose.orientation.w = 0.0

            self.send_nav_goal(goal_pose)
            self.rate.sleep()
        self.get_logger().info("退出进攻")

    
    def mission_restore(self):
        self.get_logger().info("开始回血")
        self.switch_path('path2')  # 血量低时使用路径2（回血路线）
        self.flag = False
        # 发送小陀螺关闭信号（值为0表示关闭小陀螺）
        spin_msg = Float32()
        spin_msg.data = 0.0
        self.cmd_spin_pub.publish(spin_msg)
        self.get_logger().info("小陀螺模式已关闭 (spin_mode = 0)")
        while self.FSM_state == 2 and rclpy.ok():
            self.get_logger().info("正在回血状态中...")
            goal_pose = PoseStamped()
            goal_pose.header.frame_id = 'map'
            goal_pose.header.stamp = self.get_clock().now().to_msg()
            goal_pose.pose.position.x = self.goal_dict[self.goal_path[1]][0]
            goal_pose.pose.position.y = self.goal_dict[self.goal_path[1]][1]
            goal_pose.pose.orientation.w = 0.0

            self.send_nav_goal(goal_pose)
            if(self.msg_callback.current_robot_hp>=self.set_unhealth_robot_hp+100):
                self.flag = True
            self.rate.sleep()
        self.get_logger().info("退出回血")
            

    def mission_resist(self):
        self.get_logger().info("开始回防")
        # 发送小陀螺关闭信号
        spin_msg = Float32()
        spin_msg.data = 0.0
        self.cmd_spin_pub.publish(spin_msg)
        self.get_logger().info("小陀螺模式已关闭 (spin_mode = 0)")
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
        condition_2 = self.enemy_x is not None and self.enemy_y is not None
        condition_3 = self.enemy_last_time is not None
        condition_4 = True
        condition_5 = True
        condition_6 = True
        distance = None
        
        if condition_3:
            condition_4 = time.time() - self.enemy_last_time <= 1.0
        
        if self.msg_callback.current_robot_hp is not None:
            condition_5 = self.msg_callback.current_robot_hp > self.set_unhealth_robot_hp
        else:
            condition_5 = False
        
        if condition_2:
            self.get_robot_position()
            dx = self.enemy_x - self.robot_x
            dy = self.enemy_y - self.robot_y
            distance = (dx * dx + dy * dy) ** 0.5
            condition_6 = distance <= self.chase_distance
        
        result = condition_1 and condition_2 and condition_3 and condition_4 and condition_5 and condition_6
        
        # 当有部分条件不满足时输出诊断信息
        if condition_2 and (not result):  # 只有检测到敌方时才输出诊断
            self.get_logger().debug(
                f'[敌方检测诊断] 追击启用: {condition_1} | '
                f'敌方位置: {condition_2} | 时间戳: {condition_3} | '
                f'数据实时性: {condition_4} | 血量({self.msg_callback.current_robot_hp}HP): {condition_5} | '
                f'距离({distance:.2f}m<=6.0m): {condition_6} | 综合: {result}'
            )
        
        return result

    def mission_chase(self):
        self.get_logger().info("开始追击敌方")
        # 发送小陀螺激活信号（值为1表示激活小陀螺）
        spin_msg = Float32()
        spin_msg.data = 1.0
        self.cmd_spin_pub.publish(spin_msg)
        self.get_logger().info("小陀螺模式已激活 (spin_mode = 1)")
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
        self.get_logger().info("退出追击")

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
    
        
        

        
    