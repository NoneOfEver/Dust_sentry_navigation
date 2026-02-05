#!/usr/bin/env python3
# Copyright 2025 SMBU-PolarBear-Robotics-Team
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
敌方位置标记节点

订阅:
  - /armor_distance (std_msgs/Float64): 装甲板距离（米）
  - /serial/gimbal_joint_state (sensor_msgs/JointState): 云台关节状态（弧度）

发布:
  - /enemy_marker (visualization_msgs/Marker): RViz 可视化标记
  - /enemy_position (geometry_msgs/PoseStamped): 敌方位置
  - /encircle_path (nav_msgs/Path): 围绕敌方的圆形路径
  - /encircle_waypoints (visualization_msgs/Marker): 围绕敌方的圆形路径点

根据云台 yaw/pitch 角度和装甲板距离，计算敌方相对于云台的位置
并围绕敌方生成圆形导航轨迹
"""

import math

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy

from std_msgs.msg import Float64
from sensor_msgs.msg import JointState
from visualization_msgs.msg import Marker, MarkerArray
from geometry_msgs.msg import Point, PoseStamped, Quaternion, Twist, Vector3
from nav_msgs.msg import Path
from tf2_ros import Buffer, TransformListener
from tf2_ros import LookupException, ConnectivityException, ExtrapolationException

try:
    from nav2_simple_commander.robot_navigator import BasicNavigator, TaskResult
    NAV2_AVAILABLE = True
except ImportError:
    NAV2_AVAILABLE = False


class EnemyMarkerPublisher(Node):
    def __init__(self):
        super().__init__('enemy_marker_publisher')

        # 参数
        self.declare_parameter('marker_frame', 'map')  # 全局地图坐标系
        self.declare_parameter('gimbal_height', 0.2)  # gimbal_pitch 相对于 gimbal_yaw 的高度
        self.declare_parameter('marker_scale', 0.3)
        self.declare_parameter('marker_lifetime', 0.5)
        self.declare_parameter('timeout', 0.5)  # 数据超时时间（秒）
        self.declare_parameter('encircle_radius', 2.0)  # 围绕敌方的圆形半径（米）
        self.declare_parameter('encircle_points', 16)  # 圆周上的点数
        self.declare_parameter('base_frame', 'map')  # 导航目标的基准坐标系

        self.marker_frame = self.get_parameter('marker_frame').value
        self.gimbal_height = self.get_parameter('gimbal_height').value
        self.marker_scale = self.get_parameter('marker_scale').value
        self.marker_lifetime = self.get_parameter('marker_lifetime').value
        self.timeout = self.get_parameter('timeout').value
        self.encircle_radius = self.get_parameter('encircle_radius').value
        self.encircle_points = self.get_parameter('encircle_points').value
        self.base_frame = self.get_parameter('base_frame').value

        # 状态变量
        self.armor_distance = 0.0
        self.gimbal_yaw = 0.0
        self.gimbal_pitch = 0.0
        self.enemy_pos = Point()  # 敌方位置
        self.last_armor_time = None  # 上次收到 armor_distance 的时间
        self.marker_visible = False  # 标记是否可见

        # NAV2 导航器初始化
        self.navigator = None
        if NAV2_AVAILABLE:
            self.navigator = BasicNavigator()
            self.get_logger().info('NAV2 BasicNavigator initialized')
        else:
            self.get_logger().warn('NAV2 BasicNavigator not available, will use topic publishing fallback')

        # TF 监听器用于获取机器人位置
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        
        # 机器人当前位置
        self.robot_x = 0.0
        self.robot_y = 0.0

        # QoS
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)

        # 订阅
        self.armor_distance_sub = self.create_subscription(
            Float64,
            'armor_distance',
            self.armor_distance_callback,
            qos
        )

        self.gimbal_joint_sub = self.create_subscription(
            JointState,
            'serial/gimbal_joint_state',
            self.gimbal_joint_callback,
            qos
        )

        # 发布
        self.marker_pub = self.create_publisher(MarkerArray, 'enemy_marker', 10)
        self.enemy_pos_pub = self.create_publisher(PoseStamped, 'enemy_position', 10)
        self.encircle_waypoints_pub = self.create_publisher(Marker, 'encircle_waypoints', 10)
        self.encircle_path_pub = self.create_publisher(Path, 'encircle_path', 10)  # 完整路径

        # 定时器 - 20Hz 发布 marker
        self.timer = self.create_timer(0.05, self.publish_marker)

        self.get_logger().info('Enemy Marker Publisher started!')
        self.get_logger().info(f'  Marker frame: {self.marker_frame}')
        self.get_logger().info(f'  Gimbal height: {self.gimbal_height}m')
        self.get_logger().info(f'  Encircle radius: {self.encircle_radius}m')
        self.get_logger().info(f'  Encircle points: {self.encircle_points}')
        self.get_logger().info(f'  Timeout: {self.timeout}s')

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
        # 检查数据是否超时
        if self.last_armor_time is None:
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        time_since_last = (self.get_clock().now() - self.last_armor_time).nanoseconds / 1e9
        if time_since_last > self.timeout:
            # 数据超时，删除标记
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        if self.armor_distance <= 0.1:
            # 距离太近或无效，发布删除标记
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        # 计算敌方位置（相对于 gimbal_yaw 坐标系）
        # gimbal_yaw 坐标系: X 前, Y 左, Z 上
        # 敌方位置 = 云台指向方向延伸 armor_distance
        
        # pitch 角度影响垂直方向
        # 水平距离
        horizontal_dist = self.armor_distance * math.cos(self.gimbal_pitch)
        vertical_dist = self.armor_distance * math.sin(self.gimbal_pitch)
        
        # 在 gimbal_yaw 坐标系中（已经考虑了 yaw 旋转，所以 X 就是前方）
        enemy_x = horizontal_dist
        enemy_y = 0.0
        enemy_z = self.gimbal_height + vertical_dist
        
        # 保存敌方位置
        self.enemy_pos.x = enemy_x
        self.enemy_pos.y = enemy_y
        self.enemy_pos.z = enemy_z

        # 发布 marker
        self.publish_all_markers(enemy_x, enemy_y, enemy_z)
        self.publish_enemy_position(enemy_x, enemy_y, enemy_z)
        self.publish_encircle_path(enemy_x, enemy_y, enemy_z)
        self.marker_visible = True

    def publish_all_markers(self, enemy_x: float, enemy_y: float, enemy_z: float):
        """\u7edf一\u53d1\u5e03\u6240\u6709 marker \u5230 MarkerArray"""
        marker_array = MarkerArray()
        
        # 1. \u654c\u65b9\u4f4d\u7f6e - \u7ea2\u8272\u7403\u4f53
        enemy_sphere = Marker()
        enemy_sphere.header.frame_id = 'map'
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
        
        # 2. \u8fde\u7ebf - \u4ece\u4e91\u53f0\u5230\u654c\u65b9 - \u9ec4\u8272
        line_marker = Marker()
        line_marker.header.frame_id = 'map'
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
        
        # 3. \u56f4\u7ed5\u8def\u5f84 - \u7eff\u8272\u7403\u4f53
        waypoints = self.generate_circle_waypoints(enemy_x, enemy_y, enemy_z)
        
        waypoint_spheres = Marker()
        waypoint_spheres.header.frame_id = 'map'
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
        
        # 4. \u5706\u5f62\u8f6e\u5ed3 - \u9752\u8272\u7ebf
        circle_outline = Marker()
        circle_outline.header.frame_id = 'map'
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
        
        # \u53d1\u5e03\u6574\u4e2a MarkerArray
        self.marker_pub.publish(marker_array)

    def generate_circle_waypoints(self, center_x: float, center_y: float, center_z: float):
        """\u751f\u6210\u5706\u5f62\u8def\u5f84\u70b9"""
        waypoints = []
        angle_step = 2 * math.pi / self.encircle_points
        for i in range(self.encircle_points):
            angle = i * angle_step
            x = center_x + self.encircle_radius * math.cos(angle)
            y = center_y + self.encircle_radius * math.sin(angle)
            z = center_z
            
            pose = PoseStamped()
            pose.header.frame_id = 'map'
            pose.header.stamp = self.get_clock().now().to_msg()
            pose.pose.position.x = x
            pose.pose.position.y = y
            pose.pose.position.z = z
            yaw = math.atan2(center_y - y, center_x - x)
            pose.pose.orientation = self.euler_to_quaternion(0, 0, yaw)
            
            waypoints.append(pose)
        
        return waypoints
        marker = Marker()
        marker.header.frame_id = 'map'
        marker.header.stamp = self.get_clock().now().to_msg()
        marker.ns = 'enemy'
        marker.id = 0
        marker.type = Marker.SPHERE
        marker.action = Marker.ADD

        # 位置
        marker.pose.position.x = x
        marker.pose.position.y = y
        marker.pose.position.z = z
        marker.pose.orientation.w = 1.0

        # 尺寸
        marker.scale.x = self.marker_scale
        marker.scale.y = self.marker_scale
        marker.scale.z = self.marker_scale

        # 颜色 - 红色
        marker.color.r = 1.0
        marker.color.g = 0.0
        marker.color.b = 0.0
        marker.color.a = 0.8

        # 生命周期
        marker.lifetime.sec = 0
        marker.lifetime.nanosec = int(self.marker_lifetime * 1e9)

        self.marker_pub.publish(marker)

        # 同时发布一条线从云台到敌方位置
        self.publish_line_marker(x, y, z)

    def publish_line_marker(self, enemy_x: float, enemy_y: float, enemy_z: float):
        """发布从云台到敌方的连线"""
        marker = Marker()
        marker.header.frame_id = 'map'
        marker.header.stamp = self.get_clock().now().to_msg()
        marker.ns = 'enemy_line'
        marker.id = 1
        marker.type = Marker.LINE_STRIP
        marker.action = Marker.ADD

        # 起点（云台）和终点（敌方）
        p1 = Point()
        p1.x, p1.y, p1.z = 0.0, 0.0, self.gimbal_height
        p2 = Point()
        p2.x, p2.y, p2.z = enemy_x, enemy_y, enemy_z
        marker.points = [p1, p2]

        # 线宽
        marker.scale.x = 0.02

        # 颜色 - 黄色
        marker.color.r = 1.0
        marker.color.g = 1.0
        marker.color.b = 0.0
        marker.color.a = 0.6

        marker.lifetime.sec = 0
        marker.lifetime.nanosec = int(self.marker_lifetime * 1e9)

        self.marker_pub.publish(marker)

    def publish_delete_marker(self):
        """删除标记"""
        marker_array = MarkerArray()
        for ns, id in [('enemy', 0), ('enemy_line', 1)]:
            marker = Marker()
            marker.header.frame_id = 'map'
            marker.header.stamp = self.get_clock().now().to_msg()
            marker.ns = ns
            marker.id = id
            marker.action = Marker.DELETE
            marker_array.markers.append(marker)
        
        self.marker_pub.publish(marker_array)

    def publish_enemy_position(self, x: float, y: float, z: float):
        """发布敌方位置"""
        pose = PoseStamped()
        pose.header.frame_id = 'map'
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.pose.position.x = x
        pose.pose.position.y = y
        pose.pose.position.z = z
        pose.pose.orientation.w = 1.0
        
        self.enemy_pos_pub.publish(pose)

    def get_robot_position(self):
        """获取机器人在 map 坐标系中的位置"""
        try:
            # 从 map 到 base_link 的变换
            transform = self.tf_buffer.lookup_transform(
                'map',
                'chassis',  # 或 'base_link'，根据实际情况调整
                rclpy.time.Time(),
                timeout=rclpy.duration.Duration(seconds=0.1)
            )
            self.robot_x = transform.transform.translation.x
            self.robot_y = transform.transform.translation.y
            return True
        except (LookupException, ConnectivityException, ExtrapolationException) as e:
            # TF 查询失败，使用上次保存的位置
            self.get_logger().debug(f'TF lookup failed: {e}')
            return False

    def find_nearest_waypoint(self, waypoints):
        """找到距离机器人最近的路径点"""
        if not waypoints:
            return None
        
        # 更新机器人位置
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
        
        self.get_logger().info(
            f'Nearest waypoint: ({nearest_waypoint.pose.position.x:.2f}, '
            f'{nearest_waypoint.pose.position.y:.2f}), distance: {min_distance:.2f}m'
        )
        
        return nearest_waypoint

    def publish_encircle_path(self, center_x: float, center_y: float, center_z: float):
        """发布围绕敌方的圆形路径"""
        # 生成圆周上的点
        waypoints = self.generate_circle_waypoints(center_x, center_y, center_z)
        
        # 构建 Path 消息（包含所有路径点）
        path = Path()
        path.header.frame_id = 'map'
        path.header.stamp = self.get_clock().now().to_msg()
        path.poses = waypoints
        
        # 发布完整路径（供规划器使用）
        self.encircle_path_pub.publish(path)
        self.get_logger().info(f'Published Path with {len(waypoints)} waypoints')
        
        # 选择距离机器人最近的路径点作为导航目标
        if waypoints:
            nearest_wp = self.find_nearest_waypoint(waypoints)
            self.send_nav_goal(nearest_wp)

    def send_nav_goal(self, goal_pose: PoseStamped):
        """发送 NAV2 导航目标点"""
        if self.navigator is not None and NAV2_AVAILABLE:
            try:
                # 使用 NAV2 BasicNavigator 的 goToPose 方法
                self.navigator.goToPose(goal_pose)
                self.get_logger().info(
                    f'NAV2 Goal sent: ({goal_pose.pose.position.x:.2f}, '
                    f'{goal_pose.pose.position.y:.2f}, '
                    f'{goal_pose.pose.position.z:.2f})'
                )
            except Exception as e:
                self.get_logger().error(f'Failed to send NAV2 goal: {e}')
        else:
            self.get_logger().warn('NAV2 Navigator not available, cannot send goal')


    @staticmethod
    def euler_to_quaternion(roll: float, pitch: float, yaw: float) -> Quaternion:
        """将欧拉角转换为四元数"""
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


def main(args=None):
    rclpy.init(args=args)
    node = EnemyMarkerPublisher()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
