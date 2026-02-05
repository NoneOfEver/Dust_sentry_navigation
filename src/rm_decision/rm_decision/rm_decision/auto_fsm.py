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
from rm_decision_interfaces.msg import Refree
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
from ament_index_python.packages import get_package_share_directory
from nav2_msgs.action import NavigateToPose


class AutoFSM(Node):
    def __init__(self):
        super().__init__('auto_fsm_node')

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
        self.refree_sub = self.create_subscription(Refree, "/refree_data", self.msg_callback.callback_refree, QoSProfile(depth=1))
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
        while not self.nav_client.wait_for_server(timeout_sec=1.0):
            self.get_logger().info('导航服务不可用，继续等待...')
        self.get_logger().info('成功连接导航服务')

        time.sleep(3) # 停滞三秒，让所有 msg 都被正常接收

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



    def init_wait_for_messages(self):
        message_topics = [
            (Refree, "/refree_data"),
        ]
        for message_type, topic in message_topics:
            self.get_logger().info(f'等待 {topic} 消息')
            nav_to_pose.wait_for_message(self, message_type, topic)

    def thread_FSM_state(self):
        while rclpy.ok():
            self.state_update()
            self.rate_nav.sleep()

    def state_update(self):
        # 仅根据机器人血量与标志位切换：
        # - 血量高且允许进攻(flag=True) -> 进攻
        # - 血量低或未允许进攻 -> 回血
        if self.should_chase_enemy():
            self.FSM_state = 4  # 追击敌方
        elif self.msg_callback.current_robot_hp > self.set_unhealth_robot_hp and self.flag and self.msg_callback.current_robot_hp>0 and self.msg_callback.current_robot_hp<=400:
            self.FSM_state = 1  # 进攻
        elif self.msg_callback.current_robot_hp <= self.set_unhealth_robot_hp and self.msg_callback.current_robot_hp>0 and self.msg_callback.current_robot_hp<=400:
            self.FSM_state = 2  # 回血
        else:
            # 默认保持进攻（例如 flag True 但血量边界情况）
            self.FSM_state = 1

    def thread_FSM(self):
        self.get_logger().info('准备完成, 等待比赛开始')
        while rclpy.ok():
            if self.FSM_state == 1:
                self.mission_attack()
            elif self.FSM_state == 2:
                self.mission_restore()
            elif self.FSM_state == 3:
                self.mission_resist()
            elif self.FSM_state == 4:
                self.mission_chase()

    def mission_attack(self):
        self.get_logger().info("开始进攻")
        self.switch_path('path')  # 血量高时使用路径1（进攻路线）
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

    def enemy_position_callback(self, msg: PoseStamped):
        self.enemy_x = msg.pose.position.x
        self.enemy_y = msg.pose.position.y
        self.enemy_last_time = time.time()

    def should_chase_enemy(self) -> bool:
        if not self.chase_enabled:
            return False
        if self.enemy_x is None or self.enemy_y is None:
            return False
        if self.enemy_last_time is None:
            return False
        if time.time() - self.enemy_last_time > 1.0:
            return False
        if self.msg_callback.current_robot_hp <= self.set_unhealth_robot_hp:
            return False
        self.get_robot_position()
        dx = self.enemy_x - self.robot_x
        dy = self.enemy_y - self.robot_y
        distance = (dx * dx + dy * dy) ** 0.5
        return distance <= self.chase_distance

    def mission_chase(self):
        self.get_logger().info("开始追击敌方")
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
        if not self.nav_client.wait_for_server(timeout_sec=0.1):
            self.get_logger().warn('导航服务不可用，跳过本次目标')
            return
        goal_msg = NavigateToPose.Goal()
        goal_msg.pose = goal_pose
        self.nav_client.send_goal_async(goal_msg)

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
    
        
        

        
    